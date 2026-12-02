"""
HANDLERS/GROUP_EVENTS.PY - Guruh AI Moderatori, Keshlangan Suhbat va Kanal Hodisalari.
"""
import asyncio
import html
import logging
import random
import re
from datetime import timedelta

from aiogram import Bot, F, Router, types

from agents.ai_manager import run_comment_pipeline
from agents.moderator_agent import (
    get_cached_bot_info,
    is_admin_of_cached,
)
from config import now_utc
from database.connection import q_async
from database.repositories import get_channels_by_group, get_user_subscription

logger = logging.getLogger("automedia.groups")

group_router = Router()


async def delete_later(msg: types.Message, sec: int = 20) -> None:
    await asyncio.sleep(sec)
    try:
        await msg.delete()
    except Exception:
        pass


async def handle_violation(
    bot: Bot,
    m: types.Message,
    chat_id: int,
    reason_text: str,
    is_vip: bool = False,
) -> None:
    sender_chat = m.sender_chat
    user = m.from_user

    try:
        await m.delete()
    except Exception as e_del:
        logger.warning(f"Xabarni o'chirish imkoni bo'lmadi ({chat_id}): {e_del}")

    if sender_chat and sender_chat.id != chat_id:
        try:
            await bot.ban_chat_sender_chat(chat_id, sender_chat.id)
            punish_msg = await bot.send_message(
                chat_id,
                f"🛡 <b>ANTISPAM:</b>\n"
                f"⛔ <b>{html.escape(sender_chat.title or 'Kanal')}</b> nomidan spam yuborilgani sababli kanal guruhda <b>bloklandi (BAN)!</b>",
            )
            asyncio.create_task(delete_later(punish_msg, 25))
            return
        except Exception as e_ch_ban:
            logger.error(f"Kanalni ban qilishda xato ({chat_id}): {e_ch_ban}")
            return

    if not user:
        return

    uid = user.id
    mention = user.mention_html()

    if is_vip:
        await q_async("UPDATE channels SET bans = bans + 1 WHERE group_id=?", (chat_id,), commit=True)
        try:
            await bot.ban_chat_member(chat_id, uid)
            await q_async("DELETE FROM violations WHERE chat_id=? AND user_id=?", (chat_id, uid), commit=True)
            punish_msg = await bot.send_message(
                chat_id,
                f"🛡 <b>VIP MODERATSIYA:</b>\n⛔ {mention} qoidabuzarlik sababli <b>darhol guruhdan chiqarildi (BAN)!</b>",
            )
            asyncio.create_task(delete_later(punish_msg, 25))
            return
        except Exception as e:
            logger.error(f"VIP ban xatosi ({chat_id}): {e}")

    r = await q_async("SELECT warnings, cycle FROM violations WHERE chat_id=? AND user_id=?", (chat_id, uid), one=True)
    warns, cycle = (r["warnings"], r["cycle"]) if r else (0, 0)
    warns += 1

    await q_async("UPDATE channels SET warnings = warnings + 1 WHERE group_id=?", (chat_id,), commit=True)

    if warns < 3:
        await q_async("INSERT OR REPLACE INTO violations VALUES (?,?,?,?)", (chat_id, uid, warns, cycle), commit=True)
        try:
            warn_msg = await bot.send_message(
                chat_id,
                f"⚠️ {mention}, <b>{html.escape(reason_text)}!</b>\n"
                f"📌 Sizga ogohlantirish berildi: <code>{warns}/3</code>\n"
                "<i>(Ushbu ogohlantirish 20 soniyada o'chiriladi)</i>",
            )
            asyncio.create_task(delete_later(warn_msg, 20))
        except Exception as e_warn:
            logger.warning(f"Ogohlantirish yuborishda xato ({chat_id}): {e_warn}")
        return

    await q_async("UPDATE channels SET bans = bans + 1 WHERE group_id=?", (chat_id,), commit=True)
    restrict_perms = types.ChatPermissions(
        can_send_messages=False,
        can_send_audios=False,
        can_send_documents=False,
        can_send_photos=False,
        can_send_videos=False,
        can_send_video_notes=False,
        can_send_voice_notes=False,
        can_send_polls=False,
        can_send_other_messages=False,
        can_add_web_page_previews=False,
    )
    try:
        if cycle == 0:
            await q_async("INSERT OR REPLACE INTO violations VALUES (?,?,?,?)", (chat_id, uid, 0, 1), commit=True)
            until_ts = int((now_utc() + timedelta(days=30)).timestamp())
            await bot.restrict_chat_member(
                chat_id,
                uid,
                permissions=restrict_perms,
                until_date=until_ts,
                use_independent_chat_permissions=True,
            )
            punish_msg = await bot.send_message(chat_id, f"⛔ {mention} <b>3 marta ogohlantirildi va 30 kunga cheklandi!</b>")
        else:
            await bot.ban_chat_member(chat_id, uid)
            await q_async("DELETE FROM violations WHERE chat_id=? AND user_id=?", (chat_id, uid), commit=True)
            punish_msg = await bot.send_message(chat_id, f"🚫 {mention} <b>qoidani surunkali buzgani sababli chiqarib yuborildi!</b>")
        asyncio.create_task(delete_later(punish_msg, 20))
    except Exception as e:
        logger.error(f"Foydalanuvchini cheklashda xato ({chat_id}): {e}")


@group_router.message(F.chat.type.in_({"group", "supergroup"}))
async def group_handler(m: types.Message, bot: Bot):
    # Kanaldan muhokama guruhiga avtomatik forward bo'lib tushgan postning o'zini izoh deb hisoblamaymiz
    if getattr(m, "is_automatic_forward", False):
        return

    text_content = (m.text or m.caption or "").strip()
    if not text_content:
        return

    chat_id = m.chat.id
    sender_chat = m.sender_chat
    user = m.from_user

    if user and user.is_bot and not sender_chat:
        return

    await q_async("UPDATE channels SET group_messages = group_messages + 1 WHERE group_id=?", (chat_id,), commit=True)

    linked_channels = await get_channels_by_group(chat_id)
    is_vip = False
    ai_mod_enabled = False
    ai_chat_enabled = False
    for ch in linked_channels:
        oid = ch.get("owner_id")
        if oid:
            sub = get_user_subscription(oid)
            p_info = sub["plan_info"]
            if p_info.get("moderation") == "vip":
                is_vip = True
            if p_info.get("ai_moderation_enabled"):
                ai_mod_enabled = True
            if p_info.get("ai_chat"):
                ai_chat_enabled = True

    is_chat_admin = False
    if sender_chat:
        if sender_chat.id == chat_id:
            is_chat_admin = True
    elif user:
        is_chat_admin = await is_admin_of_cached(bot, chat_id, user.id)

    bot_id, bot_uname = await get_cached_bot_info(bot)
    replied_to_bot = bool(m.reply_to_message and m.reply_to_message.from_user and m.reply_to_message.from_user.id == bot_id)
    mentioned = bool(bot_uname and f"@{bot_uname}" in text_content.lower())
    clean_query = re.sub(f"@{bot_uname}", "", text_content, flags=re.I).strip() if (bot_uname and mentioned) else text_content

    post_context = ""
    if m.reply_to_message:
        post_context = (m.reply_to_message.text or m.reply_to_message.caption or "").strip()

    # Yagona AI Manager orqali Moderator AI -> Comment AI -> Quality Controller AI
    result = await run_comment_pipeline(
        chat_id=chat_id,
        message_id=m.message_id,
        user_id=user.id if user else 0,
        text_content=clean_query,
        linked_channels=linked_channels,
        is_vip=is_vip,
        ai_mod_enabled=ai_mod_enabled,
        is_chat_admin=is_chat_admin,
        ai_chat_enabled=ai_chat_enabled,
        force_mention=(replied_to_bot or mentioned),
        post_context=post_context,
    )

    if result.get("status") == "violation":
        return await handle_violation(
            bot,
            m,
            chat_id,
            result.get("reason", "qoidabuzarlik"),
            is_vip=bool(result.get("immediate_ban")),
        )

    # Guruhdagi xavfsiz qiziqishlarni saqlash
    if user and len(text_content) > 5 and not text_content.startswith("/"):
        target_cids = [ch["channel_id"] for ch in linked_channels] or [0]
        now_s = now_utc().isoformat()
        for t_cid in target_cids:
            await q_async(
                "INSERT INTO chat_insights (channel_id, user_id, user_name, text, created_at) VALUES (?,?,?,?,?)",
                (t_cid, user.id, user.full_name, text_content[:300], now_s),
                commit=True,
            )

    if result.get("status") == "reply" and result.get("reply_text"):
        ans = result["reply_text"]
        try:
            await m.reply(ans)
        except Exception:
            await m.reply(re.sub(r"<[^>]+>", "", ans), parse_mode=None)
    elif (replied_to_bot or mentioned) and linked_channels and not ai_chat_enabled:
        await m.reply("Savolingiz uchun rahmat! 🤝 Batafsil AI suhbat funksiyasi PRO va MAX tariflarida faol.")


@group_router.chat_join_request()
async def on_join_request(r: types.ChatJoinRequest):
    c = await q_async("SELECT 1 FROM channels WHERE channel_id=? AND active=1 AND COALESCE(unlinked, 0)=0", (r.chat.id,), one=True)
    if not c:
        return
    await q_async("UPDATE channels SET join_requests = join_requests + 1 WHERE channel_id=?", (r.chat.id,), commit=True)
    try:
        await r.approve()
    except Exception as e:
        logger.warning(f"So'rovni tasdiqlab bo'lmadi: {e}")


@group_router.chat_member()
async def on_chat_member(e: types.ChatMemberUpdated):
    if not await q_async("SELECT 1 FROM channels WHERE channel_id=? AND COALESCE(unlinked, 0)=0", (e.chat.id,), one=True):
        return
    old, new = e.old_chat_member.status, e.new_chat_member.status
    if old in ("left", "kicked") and new in ("member", "restricted"):
        await q_async("UPDATE channels SET joined = joined + 1 WHERE channel_id=?", (e.chat.id,), commit=True)
    elif old in ("member", "restricted") and new in ("left", "kicked"):
        await q_async("UPDATE channels SET left_count = left_count + 1 WHERE channel_id=?", (e.chat.id,), commit=True)
