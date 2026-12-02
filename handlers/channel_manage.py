"""
HANDLERS/CHANNEL_MANAGE.PY - Kanal ulash, Boshqarish, 2-Agent Post/Poll yuborish va AI Analitika.
"""
import asyncio
import html
import io
import logging
import re

from aiogram import Bot, F, Router, types
from aiogram.fsm.context import FSMContext

from agents.analytics_agent import analyze_channel_performance
from agents.content_creator import (
    create_post_draft,
    ensure_channel_viral_strategy,
    generate_niche_adaptive_post_and_poll,
)
from agents.moderator_agent import is_admin_of_cached
from agents.quality_controller import generate_and_verify_post
from config import PLANS, clean_channel_input, is_admin, now_utc
from database.connection import q_async
from database.repositories import (
    check_user_limits,
    get_user_channels,
    get_user_plan,
    own_channel,
    unlink_channel_from_bot,
    unlink_group_from_channel,
    update_queue_item,
)
from handlers.common import (
    AddCh,
    EditGroup,
    EditHours,
    EditPrompt,
    MENU,
    ik,
    plans_keyboard,
)
from services.backup_service import auto_backup_channels
from services.publisher import (
    acquire_channel_lock,
    publish_poll_to_channel,
    publish_post_payload,
    release_channel_lock,
)

logger = logging.getLogger("automedia.channels")

channel_router = Router()


# ============================ KANAL ULASH ============================

@channel_router.message(F.chat.type == "private", F.text == "➕ Kanal ulash")
async def add_channel(m: types.Message, state: FSMContext):
    await state.clear()
    allowed, limit_msg = check_user_limits(m.from_user.id, "add_channel")
    if not allowed:
        return await m.answer(limit_msg, reply_markup=plans_keyboard())
    await state.set_state(AddCh.channel)
    await m.answer(
        "1️⃣ <b>Kanalni tayyorlash:</b>\n\n"
        "1. Botni kanalingizga <b>Admin</b> qiling (Post yuborish va tahrirlash huquqi bilan).\n"
        "2. So'ng kanalingizning <b>to'liq havolasi</b> (<code>https://t.me/kanalingiz</code>), "
        "<b>@username</b> manzilini yoki kanal ID raqamini shu yerga yuboring.\n\n"
        "❌ Bekor qilish: /cancel"
    )


@channel_router.message(AddCh.channel)
async def add_ch_channel(m: types.Message, state: FSMContext, bot: Bot):
    target = None
    if m.forward_from_chat and m.forward_from_chat.type == "channel":
        target = m.forward_from_chat.id
    elif m.text:
        target = clean_channel_input(m.text)
    else:
        return await m.answer("⚠️ Iltimos, kanal havolasini yuboring yoki kanaldan biror postni forward qiling.")

    try:
        chat = await bot.get_chat(target)
    except Exception:
        return await m.answer(
            "❌ <b>Kanal topilmadi!</b>\n\n"
            "Havolani to'g'ri yuborganingizni va bot u yerda admin qilinganligini tekshiring."
        )
    if chat.type != "channel":
        return await m.answer("❌ Bu kanal emas. Iltimos, Telegram kanal havolasini yuboring.")

    try:
        me = await bot.get_chat_member(chat.id, bot.id)
    except Exception:
        return await m.answer("❌ Bot bu kanalda topilmadi. Avval botni kanalingizga admin qiling.")

    if me.status != "administrator" or not getattr(me, "can_post_messages", True):
        return await m.answer("❌ Bot kanalda post yuborish huquqiga ega admin emas.")

    is_adm = is_admin(m.from_user.id)
    if not await is_admin_of_cached(bot, chat.id, m.from_user.id) and not is_adm:
        return await m.answer("❌ Siz bu kanalning admini emassiz.")

    existing = await q_async(
        "SELECT owner_id, COALESCE(unlinked, 0) as unlinked FROM channels WHERE channel_id=?",
        (chat.id,),
        one=True,
    )
    if existing and not existing["unlinked"] and existing["owner_id"] != m.from_user.id and not is_adm:
        return await m.answer("❌ Bu kanal boshqa foydalanuvchi tomonidan tizimga ulangan.")

    photo_fid = chat.photo.big_file_id if getattr(chat, "photo", None) else ""
    await state.update_data(
        channel_id=chat.id,
        title=chat.title or "Kanal",
        username=chat.username or "",
        photo_file_id=photo_fid,
    )
    await state.set_state(AddCh.niche)
    await m.answer(
        f"✅ <b>{html.escape(chat.title)}</b> muvaffaqiyatli tekshirildi!\n\n"
        "2️⃣ <b>Kanal yo'nalishi nima?</b> (Masalan: <i>Dasturlash va IT, Trading, PUBG Mobile, Ingliz tili, Biznes</i>):"
    )


@channel_router.message(AddCh.niche, F.text)
async def add_ch_niche(m: types.Message, state: FSMContext):
    await state.update_data(niche=m.text.strip())
    await state.set_state(AddCh.detailed_prompt)
    await m.answer(
        "3️⃣ <b>AI UCHUN BATAFSIL PROMPT VA TALABLARINGIZ:</b>\n\n"
        "AI aynan nimalar haqida, qanday ohangda yozishi kerakligini tushuntiring.\n\n"
        "👇 <b>O'z yo'riqnomangizni yuboring:</b>"
    )


@channel_router.message(AddCh.detailed_prompt, F.text)
async def add_ch_prompt(m: types.Message, state: FSMContext):
    await state.update_data(detailed_prompt=m.text.strip())
    await state.set_state(AddCh.audience)
    await m.answer(
        "4️⃣ <b>Auditoriyangiz kimlar?</b>\n\n"
        "Yoshi, darajasi va qiziqishlari (Masalan: <i>16–30 yoshli talabalar, boshlovchi dasturchilar</i>):"
    )


@channel_router.message(AddCh.audience, F.text)
async def add_ch_audience(m: types.Message, state: FSMContext):
    await state.update_data(audience=m.text.strip())
    await state.set_state(AddCh.group)
    await m.answer(
        "5️⃣ <b>Kanalning muhokama guruhi (chat) bormi?</b>\n\n"
        "Guruh havolasi (<code>https://t.me/guruh</code>), <b>@username</b> yoki ID raqamini yuboring "
        "(bot u yerda ham admin bo'lishi kerak).\n\n"
        "<i>Agar guruhingiz bo'lmasa, «yo'q» deb yozing.</i>"
    )


@channel_router.message(AddCh.group, F.text)
async def add_ch_group(m: types.Message, state: FSMContext, bot: Bot):
    group_id = None
    group_title = ""
    txt = m.text.strip()
    if txt.lower() not in ("yo'q", "yoq", "yo‘q", "yo`q", "none", "no"):
        target_g = clean_channel_input(txt)
        try:
            g = await bot.get_chat(target_g)
            me = await bot.get_chat_member(g.id, bot.id)
        except Exception:
            return await m.answer("❌ Guruh topilmadi yoki bot unda yo'q. Qayta yuboring yoki «yo'q» deb yozing.")
        if g.type not in ("group", "supergroup") or me.status != "administrator":
            return await m.answer("❌ Bu guruh emas yoki bot unda admin emas.")
        if not await is_admin_of_cached(bot, g.id, m.from_user.id):
            return await m.answer("❌ Siz bu guruhning admini emassiz.")
        group_id = g.id
        group_title = g.title or ""
        allowed, limit_msg = check_user_limits(m.from_user.id, "add_group")
        if not allowed:
            return await m.answer(limit_msg, reply_markup=plans_keyboard())

    await state.update_data(group_id=group_id, group_title=group_title)
    await state.set_state(AddCh.hours)
    await m.answer(
        "6️⃣ <b>Postlar qaysi soatlarda chiqsin?</b>\n\n"
        "Soatlarni vergul bilan kiriting (0 dan 23 gacha, masalan: <code>9, 14, 20</code>).\n"
        "<i>Tarifingizdagi standart soatlar uchun «standart» deb yozing.</i>"
    )


@channel_router.message(AddCh.hours, F.text)
async def add_ch_hours(m: types.Message, state: FSMContext):
    txt = m.text.strip().lower()
    custom_hours = ""
    if txt not in ("standart", "standart rejim", "default"):
        raw_nums = re.findall(r"\b([0-1]?[0-9]|2[0-3])\b", txt)
        hrs = [int(x) for x in raw_nums if 0 <= int(x) <= 23]
        if hrs:
            custom_hours = ",".join(map(str, sorted(set(hrs))))
        else:
            return await m.answer("⚠️ Soatlarni to'g'ri kiriting (masalan: <code>9, 14, 20</code>) yoki «standart» deb yozing:")

    d = await state.get_data()
    await q_async(
        """INSERT INTO channels (
               channel_id, owner_id, title, niche, detailed_prompt, audience,
               group_id, group_title, custom_hours, username, photo_file_id,
               active, unlinked, unlinked_at, created_at
           )
           VALUES (?,?,?,?,?,?,?,?,?,?,?,1,0,'',?)
           ON CONFLICT(channel_id) DO UPDATE SET
              owner_id=excluded.owner_id,
              title=excluded.title,
              niche=excluded.niche,
              detailed_prompt=excluded.detailed_prompt,
              audience=excluded.audience,
              group_id=excluded.group_id,
              group_title=excluded.group_title,
              custom_hours=excluded.custom_hours,
              username=excluded.username,
              photo_file_id=excluded.photo_file_id,
              active=1,
              unlinked=0,
              unlinked_at=''""",
        (
            d["channel_id"], m.from_user.id, d["title"], d["niche"], d["detailed_prompt"],
            d["audience"], d["group_id"], d.get("group_title", ""), custom_hours,
            d.get("username", ""), d.get("photo_file_id", ""), now_utc().isoformat(),
        ),
        commit=True,
    )
    await state.clear()
    auto_backup_channels()

    # Noldan ulangan kanal uchun viral strategiyani fonda yaratib qo'yish
    asyncio.create_task(
        ensure_channel_viral_strategy({
            "channel_id": d["channel_id"],
            "title": d["title"],
            "niche": d["niche"],
            "detailed_prompt": d["detailed_prompt"],
            "audience": d["audience"],
        })
    )

    await m.answer(
        f"🎉 <b>Kanal muvaffaqiyatli ulandi!</b>\n\n"
        f"📺 <b>Nomi:</b> <b>{html.escape(d['title'])}</b>\n"
        f"🎯 <b>Yo'nalish:</b> {html.escape(d['niche'])}\n"
        f"⏰ <b>Soatlar:</b> <code>{custom_hours or 'Tarif bo`yicha standart'}</code>\n"
        f"🛡 <b>Guruh nazorati:</b> {'Ulangan va faol' if d['group_id'] else 'Ulanmagan'}\n\n"
        "🚀 <i>«📺 Kanallarim» bo'limidan darhol post, so'rovnoma yoki AI Analitika olishingiz mumkin!</i>",
        reply_markup=MENU,
    )


# ============================ MENING KANALLARIM BO'LIMI ============================

async def _build_my_channels_payload(uid: int):
    rows = await get_user_channels(uid)
    if not rows:
        return None, None
    btns = []
    for r in rows:
        status_icon = "🟢" if r["active"] else "⏸"
        photo_badge = " 🖼" if r.get("photo_file_id") else ""
        uname_hint = f" (@{r['username']})" if r.get("username") else ""
        label = f"{status_icon} {r['title']}{uname_hint}{photo_badge}"
        btns.append([(label[:60], f"ch:{r['channel_id']}")])
    text = (
        f"📺 <b>MENING KANALLARIM ({len(rows)} ta):</b>\n\n"
        "<i>Boshqarish, sozlamalarni ko'rish yoki botdan uzish uchun kerakli kanalingizni tanlang 👇</i>"
    )
    return text, ik(*btns)


@channel_router.message(F.chat.type == "private", F.text.in_({"📺 Mening kanallarim", "Mening kanallarim", "📺 Kanallarim"}))
async def my_channels(m: types.Message, state: FSMContext):
    await state.clear()
    text, kb = await _build_my_channels_payload(m.from_user.id)
    if not text:
        return await m.answer("📺 Sizda hali botga ulangan kanallar yo'q. «➕ Kanal ulash» tugmasi orqali kanal ulang.")
    await m.answer(text, reply_markup=kb)


@channel_router.callback_query(F.data == "my_channels_back")
async def my_channels_back(cb: types.CallbackQuery):
    text, kb = await _build_my_channels_payload(cb.from_user.id)
    if not text:
        await cb.message.answer("📺 Sizda hali botga ulangan kanallar yo'q. «➕ Kanal ulash» tugmasini bosing.")
        return await cb.answer()
    await cb.message.answer(text, reply_markup=kb)
    await cb.answer()


async def _fetch_channel_avatar_bytes(bot: Bot, chat) -> bytes | None:
    photo_obj = getattr(chat, "photo", None)
    if not photo_obj or not getattr(photo_obj, "big_file_id", None):
        return None
    try:
        file_info = await bot.get_file(photo_obj.big_file_id)
        buf = io.BytesIO()
        await bot.download_file(file_info.file_path, destination=buf)
        data = buf.getvalue()
        return data if len(data) > 0 else None
    except Exception as e:
        logger.debug(f"Kanal rasmini yuklab olishda xato: {e}")
        return None


async def channel_card(bot: Bot, cid: int, uid: int, include_avatar: bool = False):
    c = own_channel(cid, uid, allow_admin=False)
    if not c:
        return None, None, None

    avatar_bytes = None
    live_title = c["title"] or "Kanal"
    live_username = c.get("username") or ""
    live_photo_fid = c.get("photo_file_id") or ""

    try:
        chat = await bot.get_chat(cid)
        live_title = chat.title or live_title
        live_username = chat.username or ""
        live_photo_fid = chat.photo.big_file_id if getattr(chat, "photo", None) else ""
        if (
            live_title != c.get("title")
            or live_username != (c.get("username") or "")
            or live_photo_fid != (c.get("photo_file_id") or "")
        ):
            await q_async(
                "UPDATE channels SET title=?, username=?, photo_file_id=? WHERE channel_id=?",
                (live_title, live_username, live_photo_fid, cid),
                commit=True,
            )
        if include_avatar:
            avatar_bytes = await _fetch_channel_avatar_bytes(bot, chat)
    except Exception:
        pass

    try:
        subs = await bot.get_chat_member_count(cid)
    except Exception:
        subs = "Aniqlanmadi"

    group_id = c.get("group_id")
    group_title = c.get("group_title") or ""
    if group_id and not group_title:
        try:
            g_chat = await bot.get_chat(group_id)
            group_title = g_chat.title or ""
            if group_title:
                await q_async("UPDATE channels SET group_title=? WHERE channel_id=?", (group_title, cid), commit=True)
        except Exception:
            pass

    if group_id:
        grp_line = f"<b>{html.escape(group_title)}</b> (<code>{group_id}</code>)" if group_title else f"<code>{group_id}</code>"
    else:
        grp_line = "Ulanmagan"

    plan, _ = get_user_plan(c.get("owner_id") or uid)
    plan_info = PLANS.get(plan, PLANS["start"])
    hours_display = c["custom_hours"] if c["custom_hours"] else ", ".join(map(str, plan_info["hours"]))
    prompt_snippet = (
        (c["detailed_prompt"][:90] + "...")
        if c["detailed_prompt"] and len(c["detailed_prompt"]) > 90
        else (c["detailed_prompt"] or "Kiritilmagan")
    )
    arc_topic_disp = c.get("current_topic") or "Yangi seriya kutilmoqda"
    arc_day_disp = f"{c.get('arc_day', 1)}/{c.get('arc_total_days', 3)}-kun"
    uname_disp = f" (@{html.escape(live_username)})" if live_username else ""

    comment_ai_on = bool(int(c.get("comment_ai_enabled", 1) if c.get("comment_ai_enabled") is not None else 1))
    comment_lbl = "💬 Izoh AI: 🟢 Yoqilgan" if comment_ai_on else "💬 Izoh AI: ⏸ O'chirilgan"

    text = (
        f"📺 <b>KANAL: {html.escape(live_title)}</b>{uname_disp}\n"
        f"🆔 <b>Kanal ID:</b> <code>{cid}</code>\n\n"
        f"⚙️ <b>Holat:</b> {'🟢 Faol' if c['active'] else '⏸ To`xtatilgan'} | <b>Izoh AI:</b> {'🟢 Yoqilgan' if comment_ai_on else '⏸ O`chirilgan'}\n"
        f"🎯 <b>Yo'nalish:</b> <b>{html.escape(c['niche'] or '')}</b>\n"
        f"👥 <b>Auditoriya:</b> <i>{html.escape(c['audience'] or '')}</i>\n"
        f"🎬 <b>Serial:</b> <code>{arc_day_disp}</code> ({html.escape(arc_topic_disp[:35])})\n"
        f"💬 <b>Muhokama guruhi:</b> {grp_line}\n"
        f"⏰ <b>Post soatlari:</b> <code>{hours_display}</code>\n"
        f"📝 <b>AI Prompt:</b> <i>{html.escape(prompt_snippet)}</i>\n\n"
        f"📊 <b>STATISTIKA:</b> 👥 {subs} | 📝 {c['posts_sent']} post | 📊 {c['polls_sent']} so'rov | "
        f"💬 {c['group_messages']} xabar | ⚠️ {c['warnings']}/{c['bans']}"
    )
    rows_kb = [
        [("📤 Post rejalashtirish", f"sched_new:{cid}"), ("⏰ Rejalashtirilgan postlar", f"sched_list:{cid}")],
        [("🖼 Rasm + Post yuborish", f"imgpost:{cid}"), ("📊 So'rovnoma (Poll)", f"poll:{cid}")],
        [("📝 Faqat matnli post", f"post:{cid}"), ("📈 AI Analitika", f"analytics:{cid}")],
        [("⏰ Soatlarni sozlash", f"sethours:{cid}"), ("✏️ Promptni tahrirlash", f"setprompt:{cid}")],
        [("💬 Guruhni ulash/o'zgartirish", f"setgrp:{cid}"), (comment_lbl, f"toggle_comment_ai:{cid}")],
        [("⏸ / ▶️ Holat", f"toggle:{cid}")],
    ]
    if group_id:
        rows_kb.append([("🔌 Ulangan guruhni botdan uzish", f"unlink_grp_confirm:{cid}")])
    rows_kb.append([("🔌 Kanalni botdan uzish", f"unlink_ch_confirm:{cid}")])
    rows_kb.append([("⬅️ Mening kanallarim", "my_channels_back")])

    return text[:1020], ik(*rows_kb), avatar_bytes


@channel_router.callback_query(F.data.startswith("ch:"))
async def show_channel(cb: types.CallbackQuery, bot: Bot):
    cid = int(cb.data.split(":")[1])
    text, kb, avatar_bytes = await channel_card(bot, cid, cb.from_user.id, include_avatar=True)
    if not text:
        return await cb.answer("⛔ Bu kanal sizga tegishli emas yoki topilmadi!", show_alert=True)
    if avatar_bytes:
        try:
            photo_doc = types.BufferedInputFile(avatar_bytes, filename=f"channel_{cid}.jpg")
            await cb.message.answer_photo(photo_doc, caption=text, reply_markup=kb)
            return await cb.answer()
        except Exception as e_ph:
            logger.debug(f"Kanal avatarini yuborishda fallback ({cid}): {e_ph}")
    await cb.message.answer(text, reply_markup=kb)
    await cb.answer()


@channel_router.callback_query(F.data.startswith("toggle:"))
async def toggle_channel(cb: types.CallbackQuery, bot: Bot):
    cid = int(cb.data.split(":")[1])
    if not own_channel(cid, cb.from_user.id, allow_admin=False):
        return await cb.answer("⛔ Ruxsat yo'q!", show_alert=True)
    await q_async("UPDATE channels SET active = 1 - active WHERE channel_id=? AND owner_id=?", (cid, cb.from_user.id), commit=True)
    auto_backup_channels()
    text, kb, _ = await channel_card(bot, cid, cb.from_user.id, include_avatar=False)
    if cb.message.photo:
        await cb.message.edit_caption(caption=text, reply_markup=kb)
    else:
        await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer("Holat yangilandi!")


@channel_router.callback_query(F.data.startswith("toggle_comment_ai:"))
async def toggle_comment_ai_handler(cb: types.CallbackQuery, bot: Bot):
    cid = int(cb.data.split(":")[1])
    if not own_channel(cid, cb.from_user.id, allow_admin=False):
        return await cb.answer("⛔ Ruxsat yo'q!", show_alert=True)
    await q_async(
        "UPDATE channels SET comment_ai_enabled = 1 - COALESCE(comment_ai_enabled, 1) WHERE channel_id=? AND owner_id=?",
        (cid, cb.from_user.id),
        commit=True,
    )
    auto_backup_channels()
    text, kb, _ = await channel_card(bot, cid, cb.from_user.id, include_avatar=False)
    if cb.message.photo:
        await cb.message.edit_caption(caption=text, reply_markup=kb)
    else:
        await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer("Izohlar AI holati yangilandi!")


@channel_router.callback_query(F.data.startswith(("unlink_ch_confirm:", "del:")))
async def unlink_channel_confirm(cb: types.CallbackQuery):
    cid = int(cb.data.split(":")[1])
    c = own_channel(cid, cb.from_user.id, allow_admin=False)
    if not c:
        return await cb.answer("⛔ Bu kanal sizga tegishli emas!", show_alert=True)

    has_group = bool(c.get("group_id"))
    grp_note = (
        f"\n• Ulangan muhokama guruhi (<code>{c['group_id']}</code>) ham <b>o'chirilmaydi</b> — "
        "xohlasangiz faqat kanalni uzishingiz yoki guruhni ham botdan uzishingiz mumkin."
        if has_group
        else ""
    )
    confirm_text = (
        f"⚠️ <b>KANALNI BOTDAN UZISH TASDIG'I</b>\n\n"
        f"Siz rostdan ham <b>«{html.escape(c['title'])}»</b> (<code>{cid}</code>) kanalini botdan uzmoqchimisiz?\n\n"
        f"🛡 <b>Muhim kafolatlar:</b>\n"
        f"• Telegram'dagi kanalingizning o'zi <b>o'chirilmaydi</b>.\n"
        f"• Shu kanalning rejalashtirilgan postlari va avtomatik jarayonlari xavfsiz to'xtatiladi.\n"
        f"• Boshqa kanallaringiz va vazifalaringizga ta'sir qilmaydi.{grp_note}"
    )
    kb_rows = [[("✅ Ha, kanalni botdan uzish", f"unlink_ch_do:{cid}:keep")]]
    if has_group:
        kb_rows.append([("🔌 Kanal + Ulangan guruhni ham uzish", f"unlink_ch_do:{cid}:drop")])
    kb_rows.append([("❌ Bekor qilish", f"ch:{cid}")])

    await cb.message.answer(confirm_text, reply_markup=ik(*kb_rows))
    await cb.answer()


@channel_router.callback_query(F.data.startswith("unlink_ch_do:"))
async def unlink_channel_execute(cb: types.CallbackQuery):
    parts = cb.data.split(":")
    cid = int(parts[1])
    mode = parts[2] if len(parts) > 2 else "keep"
    drop_group = (mode == "drop")

    c = own_channel(cid, cb.from_user.id, allow_admin=False)
    if not c:
        return await cb.answer("⛔ Bu kanal sizga tegishli emas!", show_alert=True)

    ok, cancelled_jobs = await unlink_channel_from_bot(cid, cb.from_user.id, drop_group=drop_group)
    if not ok:
        return await cb.answer("❌ Kanalni uzib bo'lmadi!", show_alert=True)

    auto_backup_channels()
    grp_status = (
        "Ulangan guruh bog'lanishi ham botdan uzildi (Telegram guruh o'chirilmadi)."
        if drop_group
        else "Ulangan guruh sozlamasi saqlab qolindi (Telegram guruh o'chirilmadi)."
    )
    await cb.message.edit_text(
        f"✅ <b>«{html.escape(c['title'])}» kanali botdan xavfsiz uzildi!</b>\n\n"
        f"• Telegram'dagi kanalning o'zi saqlanib qoldi.\n"
        f"• To'xtatilgan navbat vazifalari: <b>{cancelled_jobs} ta</b>\n"
        f"• {grp_status}\n"
        f"• Boshqa kanallaringiz odatdagidek ishlashda davom etadi.",
        reply_markup=ik([("📺 Mening kanallarim", "my_channels_back")]),
    )
    await cb.answer("Kanal botdan uzildi!")


@channel_router.callback_query(F.data.startswith("unlink_grp_confirm:"))
async def unlink_group_confirm(cb: types.CallbackQuery):
    cid = int(cb.data.split(":")[1])
    c = own_channel(cid, cb.from_user.id, allow_admin=False)
    if not c:
        return await cb.answer("⛔ Bu kanal sizga tegishli emas!", show_alert=True)
    if not c.get("group_id"):
        return await cb.answer("Bu kanalga muhokama guruhi ulanmagan.", show_alert=True)

    grp_name = html.escape(c.get("group_title") or "Muhokama guruhi")
    await cb.message.answer(
        f"⚠️ <b>MUHOKAMA GURUHINI BOTDAN UZISH</b>\n\n"
        f"Kanal: <b>{html.escape(c['title'])}</b>\n"
        f"Guruh: <b>{grp_name}</b> (<code>{c['group_id']}</code>)\n\n"
        "🛡 <i>Telegram'dagi guruhning o'zi o'chirilmaydi — faqat ushbu kanal bilan bot bog'lanishi uziladi.</i>",
        reply_markup=ik(
            [("✅ Ha, guruhni botdan uzish", f"unlink_grp_do:{cid}")],
            [("❌ Bekor qilish", f"ch:{cid}")],
        ),
    )
    await cb.answer()


@channel_router.callback_query(F.data.startswith("unlink_grp_do:"))
async def unlink_group_execute(cb: types.CallbackQuery):
    cid = int(cb.data.split(":")[1])
    c = own_channel(cid, cb.from_user.id, allow_admin=False)
    if not c:
        return await cb.answer("⛔ Bu kanal sizga tegishli emas!", show_alert=True)
    ok = await unlink_group_from_channel(cid, cb.from_user.id)
    if not ok:
        return await cb.answer("❌ Guruhni uzib bo'lmadi!", show_alert=True)
    auto_backup_channels()
    await cb.message.edit_text(
        f"✅ <b>Ulangan guruh «{html.escape(c['title'])}» kanalidan uzildi!</b>\n\n"
        "Telegram'dagi guruhning o'zi o'chirilmadi va kanal faoliyatiga ta'sir qilmadi.",
        reply_markup=ik([("🔙 Kanal sahifasiga qaytish", f"ch:{cid}")]),
    )
    await cb.answer("Guruh botdan uzildi!")


# ============================ TAHRIRLASH HANDLERLARI ============================

@channel_router.callback_query(F.data.startswith("setprompt:"))
async def edit_prompt_start(cb: types.CallbackQuery, state: FSMContext):
    cid = int(cb.data.split(":")[1])
    if not own_channel(cid, cb.from_user.id):
        return await cb.answer("Kanal topilmadi")
    await state.set_state(EditPrompt.prompt)
    await state.update_data(cid=cid)
    await cb.message.answer(
        "✏️ <b>AI UCHUN YANGI PROMPT YOZING:</b>\n\n"
        "AI qanday mavzularda va qanday uslubda yozishi kerakligini batafsil yozing.\n\nBekor qilish: /cancel"
    )
    await cb.answer()


@channel_router.message(EditPrompt.prompt, F.text)
async def edit_prompt_finish(m: types.Message, state: FSMContext):
    cid = (await state.get_data())["cid"]
    await q_async("UPDATE channels SET detailed_prompt=? WHERE channel_id=?", (m.text.strip(), cid), commit=True)
    auto_backup_channels()
    await state.clear()
    await m.answer("✅ <b>AI Prompti muvaffaqiyatli yangilandi!</b>", reply_markup=MENU)


@channel_router.callback_query(F.data.startswith("sethours:"))
async def edit_hours_start(cb: types.CallbackQuery, state: FSMContext):
    cid = int(cb.data.split(":")[1])
    if not own_channel(cid, cb.from_user.id):
        return await cb.answer("Kanal topilmadi")
    await state.set_state(EditHours.hours)
    await state.update_data(cid=cid)
    await cb.message.answer(
        "⏰ <b>POST SOATLARINI SOZLASH:</b>\n\n"
        "Vergul bilan kiriting (masalan: <code>8, 12, 17, 21</code>) yoki «standart» deb yozing.\nBekor qilish: /cancel"
    )
    await cb.answer()


@channel_router.message(EditHours.hours, F.text)
async def edit_hours_finish(m: types.Message, state: FSMContext):
    cid = (await state.get_data())["cid"]
    txt = m.text.strip().lower()
    custom_hours = ""
    if txt not in ("standart", "standart rejim", "default"):
        raw_nums = re.findall(r"\b([0-1]?[0-9]|2[0-3])\b", txt)
        hrs = [int(x) for x in raw_nums if 0 <= int(x) <= 23]
        if hrs:
            custom_hours = ",".join(map(str, sorted(set(hrs))))
        else:
            return await m.answer("⚠️ Soatlarni to'g'ri kiriting (masalan: <code>9, 14, 21</code>) yoki «standart» deb yozing:")

    await q_async("UPDATE channels SET custom_hours=? WHERE channel_id=?", (custom_hours, cid), commit=True)
    auto_backup_channels()
    await state.clear()
    await m.answer(f"✅ <b>Soatlar sozlandi:</b> <code>{custom_hours or 'Standart'}</code>", reply_markup=MENU)


@channel_router.callback_query(F.data.startswith("setgrp:"))
async def edit_grp_start(cb: types.CallbackQuery, state: FSMContext):
    cid = int(cb.data.split(":")[1])
    if not own_channel(cid, cb.from_user.id):
        return await cb.answer("Kanal topilmadi")
    await state.set_state(EditGroup.group)
    await state.update_data(cid=cid)
    await cb.message.answer(
        "💬 <b>MUHOKAMA GURUHI HAVOLASINI YUBORING:</b>\n\n"
        "Havola, @username yoki ID yuboring (olib tashlash uchun «yo'q»).\nBekor qilish: /cancel"
    )
    await cb.answer()


@channel_router.message(EditGroup.group, F.text)
async def edit_grp_finish(m: types.Message, state: FSMContext, bot: Bot):
    cid = (await state.get_data())["cid"]
    if not own_channel(cid, m.from_user.id, allow_admin=False):
        await state.clear()
        return await m.answer("⛔ Bu kanal sizga tegishli emas!", reply_markup=MENU)
    txt = m.text.strip()
    group_id = None
    group_title = ""
    if txt.lower() not in ("yo'q", "yoq", "yo‘q", "none"):
        target_g = clean_channel_input(txt)
        try:
            g = await bot.get_chat(target_g)
            me = await bot.get_chat_member(g.id, bot.id)
            if me.status != "administrator":
                return await m.answer("❌ Bot bu guruhda admin emas.")
            if not await is_admin_of_cached(bot, g.id, m.from_user.id):
                return await m.answer("❌ Siz bu guruhning admini emassiz.")
            group_id = g.id
            group_title = g.title or ""
            allowed, limit_msg = check_user_limits(m.from_user.id, "add_group")
            if not allowed:
                return await m.answer(limit_msg, reply_markup=plans_keyboard())
        except Exception:
            return await m.answer("❌ Guruh topilmadi yoki bot unda yo'q.")

    await q_async(
        "UPDATE channels SET group_id=?, group_title=? WHERE channel_id=? AND owner_id=?",
        (group_id, group_title, cid, m.from_user.id),
        commit=True,
    )
    auto_backup_channels()
    await state.clear()
    await m.answer(f"✅ <b>Guruh yangilandi:</b> <code>{group_id or 'Olib tashlandi'}</code>", reply_markup=MENU)


# ============================ TEZKOR 2-AGENT POST, POLL VA ANALITIKA ============================

async def _run_immediate_post(cb: types.CallbackQuery, bot: Bot, cid: int, with_image: bool):
    c = own_channel(cid, cb.from_user.id)
    if not c:
        return await cb.answer("Kanal topilmadi", show_alert=True)
    action_type = "imgpost" if with_image else "post"
    allowed, limit_msg = check_user_limits(cb.from_user.id, action_type)
    if not allowed:
        await cb.message.answer(limit_msg, reply_markup=plans_keyboard())
        return await cb.answer("⚠️ Kunlik post limiti tugadi!", show_alert=True)

    await cb.answer("⏳ 1-Agent yozmoqda, 2-Agent tekshirmoqda...")
    queue_id, verified_payload = await generate_and_verify_post(c, action_type=action_type, with_image=with_image)
    ok, msg = await publish_post_payload(bot, c, verified_payload, with_image=with_image)
    await update_queue_item(queue_id, "published" if ok else "failed")
    await cb.message.answer(msg)


@channel_router.callback_query(F.data.startswith("imgpost:"))
async def on_click_imgpost(cb: types.CallbackQuery, bot: Bot):
    await _run_immediate_post(cb, bot, int(cb.data.split(":")[1]), with_image=True)


@channel_router.callback_query(F.data.startswith("post:"))
async def on_click_post(cb: types.CallbackQuery, bot: Bot):
    await _run_immediate_post(cb, bot, int(cb.data.split(":")[1]), with_image=False)


@channel_router.callback_query(F.data.startswith("poll:"))
async def on_click_poll(cb: types.CallbackQuery, bot: Bot):
    cid = int(cb.data.split(":")[1])
    c = own_channel(cid, cb.from_user.id)
    if not c:
        return await cb.answer("Kanal topilmadi", show_alert=True)
    allowed, limit_msg = check_user_limits(cb.from_user.id, "poll")
    if not allowed:
        await cb.message.answer(limit_msg, reply_markup=plans_keyboard())
        return await cb.answer("⚠️ Limit yoki funksiya cheklangan!", show_alert=True)

    await cb.answer("⏳ So'rovnoma tayyorlanmoqda...")
    if not await acquire_channel_lock(cid):
        return await cb.message.answer("⚠️ Ushbu kanalga ayni paytda xabar yuborilmoqda. Biroz kuting.")

    try:
        try:
            data = await create_post_draft(c)
        except Exception:
            data = generate_niche_adaptive_post_and_poll(c)

        raw_q = str(data.get("poll_question") or "").strip()
        raw_opts = [str(o).strip()[:95] for o in (data.get("poll_options") or []) if str(o).strip()]
        unique_opts = list(dict.fromkeys(raw_opts))
        if not raw_q or len(unique_opts) < 2:
            adaptive = generate_niche_adaptive_post_and_poll(c)
            raw_q = adaptive["poll_question"]
            unique_opts = adaptive["poll_options"]

        _, msg = await publish_poll_to_channel(bot, c, raw_q, unique_opts)
        await cb.message.answer(msg)
    finally:
        await release_channel_lock(cid)


@channel_router.callback_query(F.data.startswith("analytics:"))
async def on_click_analytics(cb: types.CallbackQuery, bot: Bot):
    from agents.ai_manager import run_analytics_pipeline

    cid = int(cb.data.split(":")[1])
    c = own_channel(cid, cb.from_user.id)
    if not c:
        return await cb.answer("Kanal topilmadi", show_alert=True)
    await cb.answer("📈 Kanal natijalari tahlil qilinmoqda...")
    report = await run_analytics_pipeline(bot, c)
    await cb.message.answer(report)
