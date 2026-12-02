"""
SERVICES/SCHEDULED_PUBLISHER.PY - Rejalashtirilgan foydalanuvchi postlarini
(matn, rasm, video, hujjat, audio, albom) xavfsiz yuborish, FloodWait/retry va takrorlash xizmati.
"""
import html
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot, types
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramRetryAfter

from config import TZ, fmt_dt, now_utc, parse_iso_utc
from database.connection import q_async
from database.repositories import (
    claim_scheduled_user_post,
    create_scheduled_user_post,
    own_channel,
    update_scheduled_user_post,
)

logger = logging.getLogger("automedia.sched_pub")


async def check_bot_channel_admin(bot: Bot, channel_id: int) -> Tuple[bool, str]:
    """Bot kanalda post yuborish huquqiga ega administrator ekanini tekshiradi."""
    try:
        me = await bot.get_chat_member(channel_id, bot.id)
        if me.status != "administrator":
            return False, "Bot kanalda administrator emas."
        if not getattr(me, "can_post_messages", True):
            return False, "Botda kanalga post yuborish huquqi (can_post_messages) yo'q."
        return True, "OK"
    except Exception as e:
        return False, f"Kanalga kirish imkoni yo'q: {e}"


def compute_next_repeat_utc(cur_scheduled_iso: str, repeat_rule: str) -> Optional[str]:
    """Takrorlanuvchi jadval (daily / weekly:0,2,4) uchun keyingi yuborish vaqtini hisoblaydi."""
    if not repeat_rule or repeat_rule == "none":
        return None
    cur_dt = parse_iso_utc(cur_scheduled_iso) or now_utc()
    local_dt = cur_dt.astimezone(TZ)

    if repeat_rule == "daily":
        next_local = local_dt + timedelta(days=1)
        return next_local.astimezone(timezone.utc).isoformat()

    if repeat_rule.startswith("weekly:"):
        try:
            days = sorted({int(x) for x in repeat_rule.split(":", 1)[1].split(",") if x.strip().isdigit()})
        except Exception:
            days = []
        if not days:
            return None
        for offset in range(1, 8):
            cand = local_dt + timedelta(days=offset)
            if cand.weekday() in days:
                return cand.astimezone(timezone.utc).isoformat()
    return None


async def _send_single_media_or_text(
    bot: Bot,
    cid: int,
    media_type: str,
    text_content: str,
    media_items: List[Dict[str, str]],
) -> None:
    caption_or_text = (text_content or "").strip()

    async def _send_text_safe(txt: str) -> None:
        try:
            await bot.send_message(cid, txt[:4090], parse_mode=ParseMode.HTML)
        except Exception:
            await bot.send_message(cid, re.sub(r"<[^>]+>", "", txt)[:4090], parse_mode=None)

    if media_type == "text" or not media_items:
        await _send_text_safe(caption_or_text or " ")
        return

    if media_type == "album" and len(media_items) >= 2:
        group_media = []
        long_caption = len(caption_or_text) > 1020
        for idx, item in enumerate(media_items[:10]):
            cap = caption_or_text if (idx == 0 and caption_or_text and not long_caption) else None
            m_type = item.get("type", "photo")
            fid = item["file_id"]
            if m_type == "video":
                group_media.append(types.InputMediaVideo(media=fid, caption=cap, parse_mode=ParseMode.HTML if cap else None))
            elif m_type == "document":
                group_media.append(types.InputMediaDocument(media=fid, caption=cap, parse_mode=ParseMode.HTML if cap else None))
            else:
                group_media.append(types.InputMediaPhoto(media=fid, caption=cap, parse_mode=ParseMode.HTML if cap else None))

        try:
            await bot.send_media_group(cid, media=group_media)
        except Exception:
            # Agar HTML caption bilan xato bersa, parse_mode=None bilan qayta urinish
            plain_group = []
            plain_cap = re.sub(r"<[^>]+>", "", caption_or_text)[:1020] if (caption_or_text and not long_caption) else None
            for idx, item in enumerate(media_items[:10]):
                cap = plain_cap if idx == 0 else None
                fid = item["file_id"]
                if item.get("type") == "video":
                    plain_group.append(types.InputMediaVideo(media=fid, caption=cap, parse_mode=None))
                elif item.get("type") == "document":
                    plain_group.append(types.InputMediaDocument(media=fid, caption=cap, parse_mode=None))
                else:
                    plain_group.append(types.InputMediaPhoto(media=fid, caption=cap, parse_mode=None))
            await bot.send_media_group(cid, media=plain_group)

        if long_caption and caption_or_text:
            await _send_text_safe(caption_or_text)
        return

    # Bitta media (photo / video / document / audio)
    item = media_items[0]
    fid = item["file_id"]
    m_type = item.get("type", media_type)
    long_caption = len(caption_or_text) > 1020
    cap_to_use = None if long_caption else (caption_or_text or None)

    sender_map = {
        "photo": lambda pmode: bot.send_photo(cid, photo=fid, caption=cap_to_use if pmode else (re.sub(r"<[^>]+>", "", cap_to_use or "") or None), parse_mode=pmode),
        "video": lambda pmode: bot.send_video(cid, video=fid, caption=cap_to_use if pmode else (re.sub(r"<[^>]+>", "", cap_to_use or "") or None), parse_mode=pmode),
        "document": lambda pmode: bot.send_document(cid, document=fid, caption=cap_to_use if pmode else (re.sub(r"<[^>]+>", "", cap_to_use or "") or None), parse_mode=pmode),
        "audio": lambda pmode: bot.send_audio(cid, audio=fid, caption=cap_to_use if pmode else (re.sub(r"<[^>]+>", "", cap_to_use or "") or None), parse_mode=pmode),
    }
    send_fn = sender_map.get(m_type, sender_map["photo"])
    try:
        await send_fn(ParseMode.HTML if cap_to_use else None)
    except Exception:
        await send_fn(None)

    if long_caption and caption_or_text:
        await _send_text_safe(caption_or_text)


async def send_scheduled_post_to_channel(
    bot: Bot,
    post_row: Dict[str, Any],
    bypass_claim: bool = False,
) -> Tuple[bool, str]:
    """
    Rejalashtirilgan postni kanalga yuboradi:
    - Idempotent atomik claim (2 marta yuborilmaydi)
    - Admin va post huquqi tekshiruvi
    - FloodWait va xatolarda avtomatik qayta urinish
    - Natija haqida foydalanuvchiga xabar
    """
    pid = int(post_row["id"])
    cid = int(post_row["channel_id"])
    owner_id = int(post_row["owner_id"])

    if not bypass_claim:
        claimed = await claim_scheduled_user_post(pid)
        if not claimed:
            return False, "Post allaqachon yuborilmoqda yoki holati o'zgargan."

    c = own_channel(cid, owner_id, allow_admin=False)
    if not c or not c.get("active"):
        await update_scheduled_user_post(pid, status="cancelled", last_error="Kanal faol emas yoki botdan uzilgan.")
        return False, "Kanal faol emas yoki botdan uzilgan."

    is_ok_adm, adm_msg = await check_bot_channel_admin(bot, cid)
    if not is_ok_adm:
        await update_scheduled_user_post(pid, status="failed", last_error=adm_msg[:300])
        try:
            await bot.send_message(
                owner_id,
                f"❌ <b>Post #{pid} yuborilmadi!</b>\n"
                f"📺 Kanal: <b>{html.escape(c['title'])}</b>\n"
                f"⚠️ Sabab: <code>{html.escape(adm_msg)}</code>",
            )
        except Exception:
            pass
        return False, adm_msg

    try:
        media_items = json.loads(post_row.get("media_items_json") or "[]")
    except Exception:
        media_items = []

    try:
        await _send_single_media_or_text(
            bot,
            cid,
            post_row.get("media_type", "text"),
            post_row.get("text_content", ""),
            media_items,
        )
    except TelegramRetryAfter as e_flood:
        next_try = (now_utc() + timedelta(seconds=int(e_flood.retry_after) + 2)).isoformat()
        await update_scheduled_user_post(
            pid,
            status="pending",
            scheduled_at=next_try,
            last_error=f"FloodWait: {e_flood.retry_after}s kutildi",
        )
        return False, f"FloodWait ({e_flood.retry_after}s) — avtomatik qayta rejalashtirildi."
    except Exception as e_send:
        retries = int(post_row.get("retry_count") or 0) + 1
        err_s = str(e_send)[:300]
        if retries < 3:
            next_try = (now_utc() + timedelta(minutes=2)).isoformat()
            await update_scheduled_user_post(
                pid,
                status="pending",
                retry_count=retries,
                scheduled_at=next_try,
                last_error=err_s,
            )
            return False, f"Xatolik ({retries}/3), 2 daqiqadan so'ng qayta uriniladi: {err_s}"
        await update_scheduled_user_post(pid, status="failed", retry_count=retries, last_error=err_s)
        try:
            await bot.send_message(
                owner_id,
                f"❌ <b>Rejalashtirilgan post #{pid} 3 urinishdan keyin ham yuborilmadi!</b>\n"
                f"📺 Kanal: <b>{html.escape(c['title'])}</b>\n"
                f"⚠️ Xato: <code>{html.escape(err_s)}</code>",
            )
        except Exception:
            pass
        return False, err_s

    sent_iso = now_utc().isoformat()
    await update_scheduled_user_post(pid, status="sent", sent_at=sent_iso, last_error="")
    await q_async("UPDATE channels SET posts_sent = posts_sent + 1 WHERE channel_id=?", (cid,), commit=True)

    # Takrorlanuvchi jadval bo'lsa keyingi postni yaratish
    repeat_rule = post_row.get("repeat_rule") or "none"
    next_msg = ""
    next_iso = compute_next_repeat_utc(post_row.get("scheduled_at") or sent_iso, repeat_rule)
    if next_iso:
        next_id = await create_scheduled_user_post(
            owner_id=owner_id,
            channel_id=cid,
            media_type=post_row.get("media_type", "text"),
            text_content=post_row.get("text_content", ""),
            media_items=media_items,
            scheduled_at_iso=next_iso,
            repeat_rule=repeat_rule,
            status="pending",
        )
        next_dt = parse_iso_utc(next_iso)
        if next_dt:
            next_msg = f"\n🔁 Keyingi takroriy post (#{next_id}): <code>{fmt_dt(next_dt)}</code>"

    try:
        await bot.send_message(
            owner_id,
            f"✅ <b>Rejalashtirilgan post #{pid} kanalga muvaffaqiyatli yuborildi!</b>\n"
            f"📺 Kanal: <b>{html.escape(c['title'])}</b>{next_msg}",
        )
    except Exception:
        pass
    return True, "✅ Post yuborildi!"
