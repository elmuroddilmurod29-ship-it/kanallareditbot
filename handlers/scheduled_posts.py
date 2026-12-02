"""
HANDLERS/SCHEDULED_POSTS.PY - Postlarni rejalashtirish, Albom yig'uvchi,
Inline Kalendar, Soat/Daqiqa tanlash (Asia/Tashkent), Oldindan ko'rish va Rejalashtirilgan postlar boshqaruvi.
"""
import asyncio
import calendar
import html
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot, F, Router, types
from aiogram.enums import ParseMode
from aiogram.fsm.context import FSMContext

from config import TZ, fmt_dt, now_utc, parse_iso_utc
from database.repositories import (
    create_scheduled_user_post,
    get_scheduled_user_post,
    get_scheduled_user_posts,
    own_channel,
    update_scheduled_user_post,
)
from handlers.common import MENU, SchedPost, ik
from services.scheduled_publisher import send_scheduled_post_to_channel

logger = logging.getLogger("automedia.sched_ui")

scheduled_router = Router()

# Telegram media_group (albom) xabarlarini bitta postga jamlash uchun bufer
_album_buffers: Dict[Tuple[int, str], Dict[str, Any]] = {}

UZ_MONTHS = [
    "", "Yanvar", "Fevral", "Mart", "Aprel", "May", "Iyun",
    "Iyul", "Avgust", "Sentabr", "Oktabr", "Noyabr", "Dekabr",
]
STATUS_LABELS = {
    "pending": "⏳ Kutilmoqda",
    "sent": "✅ Yuborildi",
    "failed": "⚠️ Xatolik",
    "cancelled": "❌ Bekor qilingan",
    "paused": "⏸ To'xtatilgan",
    "draft": "📝 Qoralama",
    "sending": "📤 Yuborilmoqda",
}
MEDIA_LABELS = {
    "text": "📝 Oddiy matn",
    "photo": "🖼 Rasm",
    "video": "🎬 Video",
    "document": "📎 Fayl / Hujjat",
    "audio": "🎵 Audio",
    "album": "🖼 Albom (Bir nechta media)",
}
REPEAT_LABELS = {
    "none": "1 marta",
    "daily": "Har kuni",
    "weekly:0,2,4": "Du / Cho / Ju",
    "weekly:1,3,5": "Se / Pa / Sha",
    "weekly:5,6": "Shanba / Yakshanba",
}


def _extract_message_payload(m: types.Message) -> Optional[Tuple[str, str, Optional[Dict[str, str]]]]:
    caption = (m.caption or m.text or "").strip()
    if m.photo:
        return "photo", caption, {"type": "photo", "file_id": m.photo[-1].file_id}
    if m.video:
        return "video", caption, {"type": "video", "file_id": m.video.file_id}
    if m.document:
        return "document", caption, {"type": "document", "file_id": m.document.file_id}
    if m.audio:
        return "audio", caption, {"type": "audio", "file_id": m.audio.file_id}
    if m.text:
        return "text", m.text.strip(), None
    return None


def _build_time_choice_kb(cid: int) -> types.InlineKeyboardMarkup:
    return ik(
        [("🚀 Hozir yuborish", "sp_now")],
        [("📅 Sana tanlash", "sp_cal_cur"), ("🕒 Soat tanlash", "sp_hour")],
        [("⏳ Keyinroq yuborish", "sp_later"), ("🔁 Takrorlash", "sp_rep_menu")],
        [("📝 Qoralama saqlash", "sp_draft"), ("❌ Bekor qilish", "sp_cancel")],
    )


def _build_calendar_kb(year: int, month: int) -> types.InlineKeyboardMarkup:
    today_tz = datetime.now(TZ).date()
    prev_m = month - 1 if month > 1 else 12
    prev_y = year if month > 1 else year - 1
    next_m = month + 1 if month < 12 else 1
    next_y = year if month < 12 else year + 1

    rows = [
        [
            ("◀️", f"sp_cal:{prev_y}:{prev_m}"),
            (f"📅 {UZ_MONTHS[month]} {year}", "sp_noop"),
            ("▶️", f"sp_cal:{next_y}:{next_m}"),
        ],
        [(d, "sp_noop") for d in ("Du", "Se", "Cho", "Pa", "Ju", "Sha", "Ya")],
    ]
    for week in calendar.monthcalendar(year, month):
        w_row = []
        for day_num in week:
            if day_num == 0:
                w_row.append((" ", "sp_noop"))
            else:
                d_obj = datetime(year, month, day_num, tzinfo=TZ).date()
                if d_obj < today_tz:
                    w_row.append((f"·{day_num}·", "sp_past_day"))
                else:
                    iso_d = d_obj.strftime("%Y-%m-%d")
                    mark = f"[{day_num}]" if d_obj == today_tz else str(day_num)
                    w_row.append((mark, f"sp_day:{iso_d}"))
        rows.append(w_row)
    rows.append([("🔙 Orqaga", "sp_time_menu")])
    return ik(*rows)


def _build_hours_kb() -> types.InlineKeyboardMarkup:
    rows = []
    for base in range(0, 24, 6):
        rows.append([(f"{h:02d}:00", f"sp_pick_h:{h}") for h in range(base, base + 6)])
    rows.append([("⌨️ Qo'lda kiritish (HH:MM)", "sp_manual_time")])
    rows.append([("🔙 Kalendar", "sp_cal_cur"), ("❌ Bekor qilish", "sp_cancel")])
    return ik(*rows)


def _build_minutes_kb(hour: int) -> types.InlineKeyboardMarkup:
    mins = [0, 10, 15, 20, 30, 40, 45, 50]
    rows = [
        [(f"{hour:02d}:{m:02d}", f"sp_pick_m:{hour}:{m}") for m in mins[:4]],
        [(f"{hour:02d}:{m:02d}", f"sp_pick_m:{hour}:{m}") for m in mins[4:]],
        [("⌨️ Qo'lda kiritish (HH:MM)", "sp_manual_time")],
        [("🔙 Soat tanlash", "sp_hour")],
    ]
    return ik(*rows)


def _parse_local_dt(date_str: str, hour: int, minute: int) -> datetime:
    y, m, d = map(int, date_str.split("-"))
    return datetime(y, m, d, hour, minute, 0, tzinfo=TZ)


async def _send_preview(target: types.Message, state: FSMContext) -> None:
    d = await state.get_data()
    cid = d["cid"]
    c = own_channel(cid, d["owner_id"], allow_admin=False)
    ch_title = c["title"] if c else str(cid)
    m_type = d.get("media_type", "text")
    txt = d.get("text_content", "") or "<i>(Matnsiz media)</i>"
    media_items = d.get("media_items") or []
    sel_date = d.get("sel_date") or datetime.now(TZ).strftime("%Y-%m-%d")
    sel_h = int(d.get("sel_hour") if d.get("sel_hour") is not None else 12)
    sel_m = int(d.get("sel_min") if d.get("sel_min") is not None else 0)
    rep = d.get("repeat_rule") or "none"

    preview_body = txt[:500] + ("..." if len(txt) > 500 else "")
    extra_cnt = f" ({len(media_items)} ta fayl)" if m_type == "album" else ""
    summary_text = (
        "👁 <b>YUBORISHDAN OLDIN KO'RINISH (PREVIEW)</b>\n\n"
        f"📺 <b>Kanal:</b> <b>{html.escape(ch_title)}</b>\n"
        f"📦 <b>Turi:</b> {MEDIA_LABELS.get(m_type, m_type)}{extra_cnt}\n"
        f"📅 <b>Tanlangan sana:</b> <code>{sel_date}</code>\n"
        f"🕒 <b>Tanlangan soat:</b> <code>{sel_h:02d}:{sel_m:02d}</code> (Asia/Tashkent)\n"
        f"🔁 <b>Takrorlash:</b> {REPEAT_LABELS.get(rep, rep)}\n\n"
        f"📝 <b>Matn / Izoh:</b>\n{html.escape(re.sub(r'<[^>]+>', '', preview_body))}"
    )
    kb = ik(
        [("✅ Tasdiqlash", "sp_confirm"), ("✏️ Tahrirlash", "sp_edit_content")],
        [("🕒 Vaqtni o'zgartirish", "sp_cal_cur"), ("🔁 Takrorlash", "sp_rep_menu")],
        [("❌ Bekor qilish", "sp_cancel")],
    )
    if m_type in ("photo", "album") and media_items:
        try:
            await target.answer_photo(media_items[0]["file_id"], caption=summary_text[:1020], reply_markup=kb)
            return
        except Exception:
            pass
    elif m_type == "video" and media_items:
        try:
            await target.answer_video(media_items[0]["file_id"], caption=summary_text[:1020], reply_markup=kb)
            return
        except Exception:
            pass
    await target.answer(summary_text, reply_markup=kb)


# ============================ 1. POST TAYYORLASH ============================

@scheduled_router.callback_query(F.data.startswith("sched_new:"))
async def sched_new_start(cb: types.CallbackQuery, state: FSMContext):
    cid = int(cb.data.split(":")[1])
    c = own_channel(cid, cb.from_user.id, allow_admin=False)
    if not c:
        return await cb.answer("⛔ Bu kanal sizga tegishli emas!", show_alert=True)

    await state.clear()
    await state.set_state(SchedPost.content)
    await state.update_data(cid=cid, owner_id=cb.from_user.id, repeat_rule="none")
    await cb.message.answer(
        f"📤 <b>POST REJALASHTIRISH: {html.escape(c['title'])}</b>\n\n"
        "Quyidagi materiallardan istalganini yuboring:\n"
        "• Oddiy matn\n"
        "• Rasm (yoki rasm + izoh)\n"
        "• Video (yoki video + izoh)\n"
        "• Fayl / Hujjat (yoki audio)\n"
        "• Bir nechta rasm/videodan iborat <b>albom</b>\n\n"
        "❌ Bekor qilish: /cancel"
    )
    await cb.answer()


async def _flush_album(key: Tuple[int, str], m: types.Message, state: FSMContext) -> None:
    await asyncio.sleep(0.7)
    buf = _album_buffers.pop(key, None)
    if not buf:
        return
    items = buf["items"]
    caption = buf["caption"]
    m_type = "album" if len(items) > 1 else items[0]["type"]
    cur_state = await state.get_state()
    if cur_state == SchedPost.edit_content.state:
        await state.update_data(media_type=m_type, text_content=caption, media_items=items)
        await state.set_state(SchedPost.content)
        await _send_preview(m, state)
        return

    await state.update_data(media_type=m_type, text_content=caption, media_items=items)
    d = await state.get_data()
    await m.answer(
        f"✅ <b>Albom qabul qilindi ({len(items)} ta media)!</b>\n\n"
        "Endi yuborish vaqtini tanlang 👇",
        reply_markup=_build_time_choice_kb(d["cid"]),
    )


@scheduled_router.message(SchedPost.content)
@scheduled_router.message(SchedPost.edit_content)
async def sched_receive_content(m: types.Message, state: FSMContext):
    parsed = _extract_message_payload(m)
    if not parsed:
        return await m.answer("⚠️ Iltimos, matn, rasm, video, hujjat, audio yoki albom yuboring (bekor qilish: /cancel).")

    m_type, caption, media_item = parsed
    if m.media_group_id and media_item:
        key = (m.from_user.id, str(m.media_group_id))
        if key not in _album_buffers:
            _album_buffers[key] = {"items": [media_item], "caption": caption}
            asyncio.create_task(_flush_album(key, m, state))
        else:
            _album_buffers[key]["items"].append(media_item)
            if caption and not _album_buffers[key]["caption"]:
                _album_buffers[key]["caption"] = caption
        return

    media_items = [media_item] if media_item else []
    cur_state = await state.get_state()

    # Agar mavjud rejalashtirilgan post tahrirlanayotgan bo'lsa (DB dagi item)
    d = await state.get_data()
    if cur_state == SchedPost.edit_content.state and d.get("editing_db_post_id"):
        pid = int(d["editing_db_post_id"])
        await update_scheduled_user_post(
            pid,
            owner_id=m.from_user.id,
            media_type=m_type,
            text_content=caption,
            media_items_json=json.dumps(media_items, ensure_ascii=False),
        )
        await state.clear()
        await m.answer(
            f"✅ <b>Post #{pid} mazmuni yangilandi!</b>",
            reply_markup=ik([("⏰ Rejalashtirilgan postlar", f"sched_list:{d['cid']}")]),
        )
        return

    await state.update_data(media_type=m_type, text_content=caption, media_items=media_items)
    if cur_state == SchedPost.edit_content.state:
        await state.set_state(SchedPost.content)
        await _send_preview(m, state)
        return

    await m.answer(
        f"✅ <b>Material qabul qilindi ({MEDIA_LABELS.get(m_type, m_type)})!</b>\n\n"
        "Endi yuborish vaqtini tanlang 👇",
        reply_markup=_build_time_choice_kb(d["cid"]),
    )


# ============================ 2. SANA VA VAQT TANLASH ============================

@scheduled_router.callback_query(F.data == "sp_noop")
async def sp_noop(cb: types.CallbackQuery):
    await cb.answer()


@scheduled_router.callback_query(F.data == "sp_past_day")
async def sp_past_day(cb: types.CallbackQuery):
    await cb.answer("⚠️ O'tib ketgan sanani tanlab bo'lmaydi!", show_alert=True)


@scheduled_router.callback_query(F.data == "sp_time_menu")
async def sp_time_menu(cb: types.CallbackQuery, state: FSMContext):
    d = await state.get_data()
    if "cid" not in d:
        return await cb.answer("Jarayon muddati tugagan. Qaytadan boshlang.", show_alert=True)
    await cb.message.answer("🕒 <b>Yuborish vaqtini tanlang:</b>", reply_markup=_build_time_choice_kb(d["cid"]))
    await cb.answer()


@scheduled_router.callback_query(F.data == "sp_cal_cur")
@scheduled_router.callback_query(F.data.startswith("sp_cal:"))
async def sp_calendar_view(cb: types.CallbackQuery, state: FSMContext):
    d = await state.get_data()
    if "cid" not in d:
        return await cb.answer("Avval post materialini yuboring.", show_alert=True)
    now_tz = datetime.now(TZ)
    if cb.data.startswith("sp_cal:"):
        _, y_s, m_s = cb.data.split(":")
        year, month = int(y_s), int(m_s)
    else:
        year, month = now_tz.year, now_tz.month
    await cb.message.answer(
        f"📅 <b>SANA TANLASH ({UZ_MONTHS[month]} {year}):</b>\n<i>Vaqt zonasi: Asia/Tashkent</i>",
        reply_markup=_build_calendar_kb(year, month),
    )
    await cb.answer()


@scheduled_router.callback_query(F.data.startswith("sp_day:"))
async def sp_day_picked(cb: types.CallbackQuery, state: FSMContext):
    iso_d = cb.data.split(":")[1]
    await state.update_data(sel_date=iso_d)
    await cb.message.answer(
        f"📅 Sana tanlandi: <code>{iso_d}</code>\n\n🕒 <b>Endi soatni tanlang:</b>",
        reply_markup=_build_hours_kb(),
    )
    await cb.answer()


@scheduled_router.callback_query(F.data == "sp_hour")
async def sp_hour_menu(cb: types.CallbackQuery, state: FSMContext):
    d = await state.get_data()
    if not d.get("sel_date"):
        await state.update_data(sel_date=datetime.now(TZ).strftime("%Y-%m-%d"))
    await cb.message.answer("🕒 <b>Soatni tanlang (Asia/Tashkent):</b>", reply_markup=_build_hours_kb())
    await cb.answer()


@scheduled_router.callback_query(F.data.startswith("sp_pick_h:"))
async def sp_hour_picked(cb: types.CallbackQuery, state: FSMContext):
    h = int(cb.data.split(":")[1])
    await state.update_data(sel_hour=h)
    await cb.message.answer(f"🕒 Soat: <code>{h:02d}:__</code>\n\n<b>Daqiqani tanlang:</b>", reply_markup=_build_minutes_kb(h))
    await cb.answer()


@scheduled_router.callback_query(F.data.startswith("sp_pick_m:"))
async def sp_minute_picked(cb: types.CallbackQuery, state: FSMContext):
    _, h_s, m_s = cb.data.split(":")
    h, m_val = int(h_s), int(m_s)
    d = await state.get_data()
    sel_date = d.get("sel_date") or datetime.now(TZ).strftime("%Y-%m-%d")
    chosen_local = _parse_local_dt(sel_date, h, m_val)
    now_tz = datetime.now(TZ)

    if chosen_local <= now_tz:
        await cb.answer("⚠️ O'tmishdagi vaqtni tanlab bo'lmaydi!", show_alert=True)
        return await cb.message.answer(
            f"⚠️ <b>Tanlangan vaqt o'tmishda:</b> <code>{sel_date} {h:02d}:{m_val:02d}</code>\n"
            "Iltimos, kelajakdagi sana yoki soatni qayta tanlang 👇",
            reply_markup=_build_hours_kb(),
        )

    await state.update_data(sel_date=sel_date, sel_hour=h, sel_min=m_val)
    if d.get("resched_db_post_id"):
        pid = int(d["resched_db_post_id"])
        await update_scheduled_user_post(pid, owner_id=cb.from_user.id, scheduled_at=chosen_local.astimezone(timezone.utc).isoformat(), status="pending")
        await state.clear()
        await cb.message.answer(
            f"✅ <b>Post #{pid} yangi vaqtga ko'chirildi:</b> <code>{sel_date} {h:02d}:{m_val:02d}</code>",
            reply_markup=ik([("⏰ Rejalashtirilgan postlar", f"sched_list:{d['cid']}")]),
        )
        return await cb.answer()

    await _send_preview(cb.message, state)
    await cb.answer()


@scheduled_router.callback_query(F.data == "sp_manual_time")
async def sp_manual_time_prompt(cb: types.CallbackQuery, state: FSMContext):
    d = await state.get_data()
    next_state = SchedPost.resched_time if d.get("resched_db_post_id") else SchedPost.time_input
    await state.set_state(next_state)
    await cb.message.answer(
        "⌨️ <b>Vaqt yoki sana+vaqtni kiriting (Asia/Tashkent):</b>\n\n"
        "• Faqat soat (tanlangan sana uchun): <code>19:30</code>\n"
        "• To'liq sana va soat: <code>2026-12-15 19:30</code>\n\nBekor qilish: /cancel"
    )
    await cb.answer()


@scheduled_router.message(SchedPost.time_input, F.text)
@scheduled_router.message(SchedPost.resched_time, F.text)
async def sp_manual_time_save(m: types.Message, state: FSMContext):
    txt = m.text.strip()
    d = await state.get_data()
    sel_date = d.get("sel_date") or datetime.now(TZ).strftime("%Y-%m-%d")

    m_full = re.match(r"^(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2})$", txt)
    m_hm = re.match(r"^(\d{1,2}):(\d{2})$", txt)
    if m_full:
        sel_date = m_full.group(1)
        h, minute = int(m_full.group(2)), int(m_full.group(3))
    elif m_hm:
        h, minute = int(m_hm.group(1)), int(m_hm.group(2))
    else:
        return await m.answer("⚠️ Format noto'g'ri! Namuna: <code>19:30</code> yoki <code>2026-12-15 19:30</code>")

    if not (0 <= h <= 23 and 0 <= minute <= 59):
        return await m.answer("⚠️ Soat 00–23, daqiqa 00–59 oralig'ida bo'lishi kerak.")

    try:
        chosen_local = _parse_local_dt(sel_date, h, minute)
    except ValueError:
        return await m.answer("⚠️ Sana mavjud emas (masalan, 31-fevral). Qayta kiriting.")

    if chosen_local <= datetime.now(TZ):
        return await m.answer("⚠️ Tanlangan sana va vaqt o'tmishda! Iltimos, kelajakdagi vaqtni kiriting:")

    if d.get("resched_db_post_id"):
        pid = int(d["resched_db_post_id"])
        await update_scheduled_user_post(pid, owner_id=m.from_user.id, scheduled_at=chosen_local.astimezone(timezone.utc).isoformat(), status="pending")
        await state.clear()
        return await m.answer(
            f"✅ <b>Post #{pid} yangi vaqtga ko'chirildi:</b> <code>{sel_date} {h:02d}:{minute:02d}</code>",
            reply_markup=ik([("⏰ Rejalashtirilgan postlar", f"sched_list:{d['cid']}")]),
        )

    await state.update_data(sel_date=sel_date, sel_hour=h, sel_min=minute)
    await state.set_state(SchedPost.content)
    await _send_preview(m, state)


@scheduled_router.callback_query(F.data == "sp_later")
async def sp_later_menu(cb: types.CallbackQuery):
    await cb.message.answer(
        "⏳ <b>Qachon yuborilsin?</b>",
        reply_markup=ik(
            [("⏱ 1 soatdan keyin", "sp_preset:1h"), ("⏱ 3 soatdan keyin", "sp_preset:3h")],
            [("🌅 Ertaga soat 09:00", "sp_preset:tom9"), ("🌆 Ertaga soat 19:00", "sp_preset:tom19")],
            [("🔙 Orqaga", "sp_time_menu")],
        ),
    )
    await cb.answer()


@scheduled_router.callback_query(F.data.startswith("sp_preset:"))
async def sp_preset_apply(cb: types.CallbackQuery, state: FSMContext):
    code = cb.data.split(":")[1]
    now_tz = datetime.now(TZ)
    if code == "1h":
        target = now_tz + timedelta(hours=1)
    elif code == "3h":
        target = now_tz + timedelta(hours=3)
    elif code == "tom9":
        target = (now_tz + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    else:
        target = (now_tz + timedelta(days=1)).replace(hour=19, minute=0, second=0, microsecond=0)
    await state.update_data(sel_date=target.strftime("%Y-%m-%d"), sel_hour=target.hour, sel_min=target.minute)
    await _send_preview(cb.message, state)
    await cb.answer()


@scheduled_router.callback_query(F.data == "sp_rep_menu")
async def sp_repeat_menu(cb: types.CallbackQuery):
    await cb.message.answer(
        "🔁 <b>TAKRORLANUVCHI JADVAL:</b>",
        reply_markup=ik(
            [("1️⃣ Faqat 1 marta", "sp_rep:none"), ("🔄 Har kuni", "sp_rep:daily")],
            [("📆 Du / Cho / Ju", "sp_rep:weekly:0,2,4"), ("📆 Se / Pa / Sha", "sp_rep:weekly:1,3,5")],
            [("📆 Shanba / Yakshanba", "sp_rep:weekly:5,6"), ("🔙 Orqaga", "sp_time_menu")],
        ),
    )
    await cb.answer()


@scheduled_router.callback_query(F.data.startswith("sp_rep:"))
async def sp_repeat_set(cb: types.CallbackQuery, state: FSMContext):
    rule = cb.data.split(":", 1)[1]
    await state.update_data(repeat_rule=rule)
    d = await state.get_data()
    if d.get("sel_date") and d.get("sel_hour") is not None:
        await _send_preview(cb.message, state)
    else:
        await cb.message.answer(
            f"🔁 Takrorlash tanlandi: <b>{REPEAT_LABELS.get(rule, rule)}</b>\nEndi sana/soatni tanlang:",
            reply_markup=_build_time_choice_kb(d["cid"]),
        )
    await cb.answer()


# ============================ 3. TASDIQLASH, HOZIR YUBORISH, QORALAMA ============================

@scheduled_router.callback_query(F.data == "sp_now")
async def sp_send_now(cb: types.CallbackQuery, state: FSMContext, bot: Bot):
    d = await state.get_data()
    cid = d.get("cid")
    if not cid or not own_channel(cid, cb.from_user.id, allow_admin=False):
        return await cb.answer("⛔ Ruxsat yo'q yoki jarayon eskirgan!", show_alert=True)

    pid = await create_scheduled_user_post(
        owner_id=cb.from_user.id,
        channel_id=cid,
        media_type=d.get("media_type", "text"),
        text_content=d.get("text_content", ""),
        media_items=d.get("media_items") or [],
        scheduled_at_iso=now_utc().isoformat(),
        repeat_rule=d.get("repeat_rule") or "none",
        status="pending",
    )
    await state.clear()
    await cb.answer("🚀 Kanalga yuborilmoqda...")
    row = await get_scheduled_user_post(pid, owner_id=cb.from_user.id)
    ok, msg = await send_scheduled_post_to_channel(bot, row)
    await cb.message.answer(msg, reply_markup=ik([("⏰ Rejalashtirilgan postlar", f"sched_list:{cid}")]))


@scheduled_router.callback_query(F.data == "sp_draft")
async def sp_save_draft(cb: types.CallbackQuery, state: FSMContext):
    d = await state.get_data()
    cid = d.get("cid")
    if not cid or not own_channel(cid, cb.from_user.id, allow_admin=False):
        return await cb.answer("⛔ Ruxsat yo'q!", show_alert=True)

    pid = await create_scheduled_user_post(
        owner_id=cb.from_user.id,
        channel_id=cid,
        media_type=d.get("media_type", "text"),
        text_content=d.get("text_content", ""),
        media_items=d.get("media_items") or [],
        scheduled_at_iso=now_utc().isoformat(),
        repeat_rule=d.get("repeat_rule") or "none",
        status="draft",
    )
    await state.clear()
    await cb.message.answer(
        f"📝 <b>Post #{pid} qoralama (Draft) sifatida saqlandi!</b>",
        reply_markup=ik([("⏰ Rejalashtirilgan postlar", f"sched_list:{cid}")]),
    )
    await cb.answer()


@scheduled_router.callback_query(F.data == "sp_confirm")
async def sp_confirm_enqueue(cb: types.CallbackQuery, state: FSMContext):
    d = await state.get_data()
    cid = d.get("cid")
    if not cid or not own_channel(cid, cb.from_user.id, allow_admin=False):
        return await cb.answer("⛔ Ruxsat yo'q!", show_alert=True)

    sel_date = d.get("sel_date") or datetime.now(TZ).strftime("%Y-%m-%d")
    sel_h = int(d.get("sel_hour") if d.get("sel_hour") is not None else 12)
    sel_m = int(d.get("sel_min") if d.get("sel_min") is not None else 0)
    chosen_local = _parse_local_dt(sel_date, sel_h, sel_m)
    if chosen_local <= datetime.now(TZ):
        return await cb.answer("⚠️ Vaqt o'tmishda! Vaqtni o'zgartiring.", show_alert=True)

    pid = await create_scheduled_user_post(
        owner_id=cb.from_user.id,
        channel_id=cid,
        media_type=d.get("media_type", "text"),
        text_content=d.get("text_content", ""),
        media_items=d.get("media_items") or [],
        scheduled_at_iso=chosen_local.astimezone(timezone.utc).isoformat(),
        repeat_rule=d.get("repeat_rule") or "none",
        status="pending",
    )
    await state.clear()
    await cb.message.answer(
        f"✅ <b>Post #{pid} muvaffaqiyatli navbatga qo'shildi!</b>\n\n"
        f"📅 <b>Yuborilish vaqti:</b> <code>{sel_date} {sel_h:02d}:{sel_m:02d}</code> (Asia/Tashkent)\n"
        f"🔁 <b>Takrorlash:</b> {REPEAT_LABELS.get(d.get('repeat_rule', 'none'), '1 marta')}",
        reply_markup=ik(
            [("⏰ Rejalashtirilgan postlar", f"sched_list:{cid}")],
            [("📤 Yana post rejalashtirish", f"sched_new:{cid}")],
        ),
    )
    await cb.answer("Tasdiqlandi!")


@scheduled_router.callback_query(F.data == "sp_edit_content")
async def sp_edit_draft_content(cb: types.CallbackQuery, state: FSMContext):
    await state.set_state(SchedPost.edit_content)
    await cb.message.answer("✏️ <b>Yangi matn, rasm, video, hujjat yoki albomni yuboring:</b>\n\nBekor qilish: /cancel")
    await cb.answer()


@scheduled_router.callback_query(F.data == "sp_cancel")
async def sp_cancel_flow(cb: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.message.answer("❌ <b>Post rejalashtirish bekor qilindi.</b>", reply_markup=MENU)
    await cb.answer()


# ============================ 4. REJALASHTIRILGAN POSTLAR BO'LIMI ============================

@scheduled_router.callback_query(F.data.startswith(("sched_list:", "sched_flt:")))
async def sched_list_view(cb: types.CallbackQuery):
    parts = cb.data.split(":")
    cid = int(parts[1])
    flt = parts[2] if len(parts) > 2 else "pending"

    c = own_channel(cid, cb.from_user.id, allow_admin=False)
    if not c:
        return await cb.answer("⛔ Bu kanal sizga tegishli emas!", show_alert=True)

    rows = await get_scheduled_user_posts(cb.from_user.id, cid, status_filter=flt, limit=15)
    flt_btns = [
        [("⏳ Kutilayotgan", f"sched_flt:{cid}:pending"), ("✅ Yuborilgan", f"sched_flt:{cid}:sent")],
        [("⚠️ Xatolik", f"sched_flt:{cid}:failed"), ("❌ Bekor qilingan", f"sched_flt:{cid}:cancelled")],
        [("⏸ To'xtatilgan", f"sched_flt:{cid}:paused"), ("📝 Qoralamalar", f"sched_flt:{cid}:draft")],
    ]
    post_btns = []
    for r in rows:
        dt_obj = parse_iso_utc(r.get("scheduled_at"))
        dt_str = fmt_dt(dt_obj) if dt_obj else "—"
        snippet = re.sub(r"<[^>]+>", "", (r.get("text_content") or "")).strip()[:22] or MEDIA_LABELS.get(r["media_type"], "Post")
        post_btns.append([(f"#{r['id']} | {dt_str} | {snippet}", f"sp_view:{r['id']}")])

    footer = [
        [("📤 Yangi post rejalashtirish", f"sched_new:{cid}")],
        [("🔙 Kanal sahifasi", f"ch:{cid}")],
    ]
    await cb.message.answer(
        f"⏰ <b>REJALASHTIRILGAN POSTLAR: {html.escape(c['title'])}</b>\n"
        f"📌 <b>Bo'lim:</b> {STATUS_LABELS.get(flt, flt)} ({len(rows)} ta)\n\n"
        + ("<i>Boshqarish uchun postni tanlang 👇</i>" if rows else "<i>Ushbu bo'limda hozircha postlar yo'q.</i>"),
        reply_markup=ik(*(flt_btns + post_btns + footer)),
    )
    await cb.answer()


@scheduled_router.callback_query(F.data.startswith("sp_view:"))
async def sp_item_view(cb: types.CallbackQuery):
    pid = int(cb.data.split(":")[1])
    r = await get_scheduled_user_post(pid, owner_id=cb.from_user.id)
    if not r:
        return await cb.answer("⛔ Post topilmadi yoki sizga tegishli emas!", show_alert=True)

    cid = r["channel_id"]
    c = own_channel(cid, cb.from_user.id, allow_admin=False)
    ch_title = c["title"] if c else str(cid)
    dt_obj = parse_iso_utc(r.get("scheduled_at"))
    dt_str = fmt_dt(dt_obj) if dt_obj else "Belgilanmagan"
    err_line = f"\n⚠️ <b>Xato:</b> <code>{html.escape(r['last_error'])}</code>" if r.get("last_error") else ""
    snippet = re.sub(r"<[^>]+>", "", (r.get("text_content") or "")).strip()[:400] or "(Matnsiz media)"

    text = (
        f"📌 <b>POST #{pid}</b>\n\n"
        f"📺 <b>Kanal:</b> <b>{html.escape(ch_title)}</b>\n"
        f"📦 <b>Turi:</b> {MEDIA_LABELS.get(r['media_type'], r['media_type'])}\n"
        f"📅 <b>Vaqt:</b> <code>{dt_str}</code> (Asia/Tashkent)\n"
        f"📊 <b>Holat:</b> {STATUS_LABELS.get(r['status'], r['status'])}\n"
        f"🔁 <b>Takrorlash:</b> {REPEAT_LABELS.get(r.get('repeat_rule', 'none'), r.get('repeat_rule'))}"
        f"{err_line}\n\n"
        f"📝 <b>Matn:</b>\n{html.escape(snippet)}"
    )
    kb_rows = []
    if r["status"] in ("pending", "paused", "draft", "failed"):
        kb_rows.append([("✏️ Tahrirlash", f"sp_item_edit:{pid}"), ("🕒 Vaqtini ko'chirish", f"sp_item_resched:{pid}")])
        toggle_lbl = "▶️ Davom ettirish" if r["status"] == "paused" else "⏸ To'xtatish"
        kb_rows.append([(toggle_lbl, f"sp_item_toggle:{pid}"), ("🚀 Hozir yuborish", f"sp_item_sendnow:{pid}")])
        kb_rows.append([("❌ Bekor qilish", f"sp_item_cancel:{pid}")])
    kb_rows.append([("🔙 Ro'yxatga qaytish", f"sched_flt:{cid}:{r['status']}")])

    await cb.message.answer(text, reply_markup=ik(*kb_rows))
    await cb.answer()


@scheduled_router.callback_query(F.data.startswith("sp_item_edit:"))
async def sp_item_edit(cb: types.CallbackQuery, state: FSMContext):
    pid = int(cb.data.split(":")[1])
    r = await get_scheduled_user_post(pid, owner_id=cb.from_user.id)
    if not r:
        return await cb.answer("⛔ Ruxsat yo'q!", show_alert=True)
    await state.set_state(SchedPost.edit_content)
    await state.update_data(cid=r["channel_id"], owner_id=cb.from_user.id, editing_db_post_id=pid)
    await cb.message.answer(f"✏️ <b>Post #{pid} uchun yangi matn yoki media yuboring:</b>\n\nBekor qilish: /cancel")
    await cb.answer()


@scheduled_router.callback_query(F.data.startswith("sp_item_resched:"))
async def sp_item_resched(cb: types.CallbackQuery, state: FSMContext):
    pid = int(cb.data.split(":")[1])
    r = await get_scheduled_user_post(pid, owner_id=cb.from_user.id)
    if not r:
        return await cb.answer("⛔ Ruxsat yo'q!", show_alert=True)
    now_tz = datetime.now(TZ)
    await state.set_state(SchedPost.content)
    await state.update_data(cid=r["channel_id"], owner_id=cb.from_user.id, resched_db_post_id=pid)
    await cb.message.answer(
        f"📅 <b>Post #{pid} uchun yangi sana tanlang:</b>",
        reply_markup=_build_calendar_kb(now_tz.year, now_tz.month),
    )
    await cb.answer()


@scheduled_router.callback_query(F.data.startswith("sp_item_toggle:"))
async def sp_item_toggle(cb: types.CallbackQuery):
    pid = int(cb.data.split(":")[1])
    r = await get_scheduled_user_post(pid, owner_id=cb.from_user.id)
    if not r:
        return await cb.answer("⛔ Ruxsat yo'q!", show_alert=True)
    new_st = "pending" if r["status"] in ("paused", "draft") else "paused"
    await update_scheduled_user_post(pid, owner_id=cb.from_user.id, status=new_st)
    await cb.answer(f"Holat: {STATUS_LABELS.get(new_st, new_st)}")
    await cb.message.answer(
        f"✅ Post #{pid} holati o'zgartirildi: <b>{STATUS_LABELS.get(new_st, new_st)}</b>",
        reply_markup=ik([("👁 Postni ko'rish", f"sp_view:{pid}")]),
    )


@scheduled_router.callback_query(F.data.startswith("sp_item_cancel:"))
async def sp_item_cancel(cb: types.CallbackQuery):
    pid = int(cb.data.split(":")[1])
    r = await get_scheduled_user_post(pid, owner_id=cb.from_user.id)
    if not r:
        return await cb.answer("⛔ Ruxsat yo'q!", show_alert=True)
    await update_scheduled_user_post(pid, owner_id=cb.from_user.id, status="cancelled")
    await cb.message.answer(
        f"❌ <b>Post #{pid} bekor qilindi.</b>",
        reply_markup=ik([("⏰ Rejalashtirilgan postlar", f"sched_list:{r['channel_id']}")]),
    )
    await cb.answer("Bekor qilindi!")


@scheduled_router.callback_query(F.data.startswith("sp_item_sendnow:"))
async def sp_item_send_now(cb: types.CallbackQuery, bot: Bot):
    pid = int(cb.data.split(":")[1])
    r = await get_scheduled_user_post(pid, owner_id=cb.from_user.id)
    if not r:
        return await cb.answer("⛔ Ruxsat yo'q!", show_alert=True)
    await update_scheduled_user_post(pid, owner_id=cb.from_user.id, status="pending", scheduled_at=now_utc().isoformat())
    r_fresh = await get_scheduled_user_post(pid, owner_id=cb.from_user.id)
    await cb.answer("🚀 Yuborilmoqda...")
    _, msg = await send_scheduled_post_to_channel(bot, r_fresh)
    await cb.message.answer(msg, reply_markup=ik([("⏰ Rejalashtirilgan postlar", f"sched_list:{r['channel_id']}")]))
