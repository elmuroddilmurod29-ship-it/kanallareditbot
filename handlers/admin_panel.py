"""
HANDLERS/ADMIN_PANEL.PY - To'liq Admin Panel, Backup/Restore, AI Kalitlar, To'lovlar, Statistika va Broadcast.
"""
import asyncio
import html
import logging
import os
import time
from datetime import datetime

from aiogram import Bot, F, Router, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from config import (
    GEMINI_MODEL,
    PLANS,
    PRIMARY_PLAN_KEYS,
    TZ,
    fmt_dt,
    get_bot_uptime,
    now_utc,
)
from database.connection import q, q_async
from database.repositories import (
    apply_plan,
    get_card_info,
    get_gemini_api_key,
    get_groq_api_key,
    get_user_plan,
    get_youtube_api_key,
    set_setting,
)
from handlers.common import (
    AdminCard,
    AdminGemini,
    AdminGroq,
    AdminMsg,
    AdminRestore,
    AdminUser,
    AdminYouTube,
    Bcast,
    ik,
)
from services.backup_service import create_backup_file, restore_database_from_file
from services.llm_client import test_gemini_key, test_groq_key
from services.media_service import test_youtube_key

logger = logging.getLogger("automedia.admin")

admin_router = Router()


def get_admin_panel_text() -> str:
    u_row = q("SELECT COUNT(*) as c FROM users", one=True)
    users_count = u_row["c"] if u_row else 0

    ch_row = q("SELECT COUNT(*) as c FROM channels WHERE active=1 AND COALESCE(unlinked, 0)=0", one=True)
    channels_count = ch_row["c"] if ch_row else 0

    gr_row = q("SELECT COUNT(DISTINCT group_id) as c FROM channels WHERE COALESCE(unlinked, 0)=0 AND group_id IS NOT NULL AND group_id != 0", one=True)
    groups_count = gr_row["c"] if gr_row else 0

    today_s = datetime.now(TZ).strftime("%Y-%m-%d")
    rp_row = q("SELECT COUNT(*) as c FROM recent_posts WHERE created_at LIKE ?", (f"{today_s}%",), one=True)
    sub_posts_row = q("SELECT SUM(daily_posts_count) as c FROM subscriptions WHERE last_post_date = ?", (today_s,), one=True)
    today_posts_count = max(
        rp_row["c"] if rp_row else 0,
        sub_posts_row["c"] if (sub_posts_row and sub_posts_row["c"]) else 0,
    )

    start_users = (q("SELECT COUNT(*) as c FROM subscriptions WHERE plan_name='start'", one=True) or {"c": 0})["c"]
    pro_users = (q("SELECT COUNT(*) as c FROM subscriptions WHERE plan_name='pro'", one=True) or {"c": 0})["c"]
    max_users = (q("SELECT COUNT(*) as c FROM subscriptions WHERE plan_name='max'", one=True) or {"c": 0})["c"]

    q_approved = (q("SELECT COUNT(*) as c FROM ai_content_queue WHERE status='approved'", one=True) or {"c": 0})["c"]
    pending_pay = (q("SELECT COUNT(*) as c FROM payments WHERE status='pending'", one=True) or {"c": 0})["c"]

    return (
        f"📊 <b>AUTOMEDIA ADMIN PANELI:</b>\n"
        f"👥 <b>Jami foydalanuvchilar:</b> {users_count} ta\n"
        f"📢 <b>Ulangan kanallar:</b> {channels_count} ta\n"
        f"💬 <b>Ulangan guruhlar:</b> {groups_count} ta\n"
        f"📝 <b>Bugun chiqarilgan postlar:</b> {today_posts_count} ta\n"
        f"🤖 <b>AI navbatda (approved):</b> {q_approved} ta\n"
        f"💳 <b>Kutilayotgan to'lovlar:</b> {pending_pay} ta\n"
        f"💎 <b>Tariflar bo'yicha obunachilar:</b>\n"
        f"   ├ <b>Start (Bepul):</b> {start_users} ta\n"
        f"   ├ <b>Pro:</b> {pro_users} ta\n"
        f"   └ <b>Max Media:</b> {max_users} ta\n"
        f"⏳ <b>Bot uptime:</b> {get_bot_uptime()}"
    )


def get_admin_panel_keyboard() -> types.InlineKeyboardMarkup:
    return ik(
        [("💾 Bazani yuklab olish (Backup)", "adm:backup_export"), ("♻️ Bazani tiklash (Restore)", "adm:restore_backup")],
        [("📊 Batafsil Statistika", "adm:stats"), ("💳 Kutilayotgan To'lovlar", "adm:pay")],
        [("📢 Hammaga xabar yuborish (Broadcast)", "adm:bcast")],
        [("⚙️ Foydalanuvchini boshqarish / Tarif", "adm:user")],
        [("💳 Karta sozlamalari", "adm:card"), ("🔑 AI Kalitlar sozlamasi", "adm:keys_menu")],
        [("📺 Barcha Kanallar", "adm:channels"), ("🔄 Yangilash", "adm:refresh")],
    )


@admin_router.message(Command("admin"), F.chat.type == "private", AdminMsg)
async def admin_panel(m: types.Message, state: FSMContext):
    await state.clear()
    await m.answer(get_admin_panel_text(), reply_markup=get_admin_panel_keyboard())


@admin_router.message(Command("admin"), F.chat.type == "private")
async def admin_unauthorized(m: types.Message):
    await m.answer("⛔️ <b>Ruxsat berilmagan!</b> Ushbu buyruq faqat bot adminlari uchun.")


# --- KARTA SOZLAMALARI ---

@admin_router.callback_query(AdminMsg, F.data == "adm:card")
async def adm_card(cb: types.CallbackQuery):
    card_num, card_own = get_card_info()
    await cb.message.answer(
        "💳 <b>KARTA SOZLAMALARI:</b>\n\n"
        f"🔢 <b>Hozirgi karta:</b> <code>{card_num}</code>\n"
        f"👤 <b>Karta egasi:</b> <b>{html.escape(card_own)}</b>\n\n"
        "<i>O'zgartirish uchun tanlang 👇</i>",
        reply_markup=ik(
            [("✏️ Karta raqamini o'zgartirish", "adm:setcardnum")],
            [("✏️ Karta egasini o'zgartirish", "adm:setcardowner")],
            [("🔙 Orqaga", "adm:back")],
        ),
    )
    await cb.answer()


@admin_router.callback_query(AdminMsg, F.data == "adm:setcardnum")
async def adm_setcardnum(cb: types.CallbackQuery, state: FSMContext):
    await state.set_state(AdminCard.number)
    await cb.message.answer("💳 <b>Yangi karta raqamini kiriting:</b>\n\nBekor qilish: /cancel")
    await cb.answer()


@admin_router.message(AdminCard.number, AdminMsg, F.text)
async def adm_savecardnum(m: types.Message, state: FSMContext):
    set_setting("card_number", m.text.strip())
    await state.clear()
    await m.answer(f"✅ <b>Karta raqami yangilandi:</b> <code>{m.text.strip()}</code>", reply_markup=get_admin_panel_keyboard())


@admin_router.callback_query(AdminMsg, F.data == "adm:setcardowner")
async def adm_setcardowner(cb: types.CallbackQuery, state: FSMContext):
    await state.set_state(AdminCard.owner)
    await cb.message.answer("👤 <b>Karta egasining ism-familiyasini kiriting:</b>\n\nBekor qilish: /cancel")
    await cb.answer()


@admin_router.message(AdminCard.owner, AdminMsg, F.text)
async def adm_savecardowner(m: types.Message, state: FSMContext):
    set_setting("card_owner", m.text.strip())
    await state.clear()
    await m.answer(f"✅ <b>Karta egasi yangilandi:</b> <b>{html.escape(m.text.strip())}</b>", reply_markup=get_admin_panel_keyboard())


# --- AI KALITLAR SOZLAMALARI ---

@admin_router.callback_query(AdminMsg, F.data == "adm:gemini")
async def adm_gemini(cb: types.CallbackQuery):
    cur_k = get_gemini_api_key()
    masked = (cur_k[:6] + "..." + cur_k[-4:]) if len(cur_k) > 10 else (cur_k or "Kiritilmagan")
    await cb.message.answer(
        "🔑 <b>GEMINI AI API SOZLAMALARI:</b>\n\n"
        f"🔐 <b>Joriy kalit:</b> <code>{masked}</code>\n"
        f"🤖 <b>Asosiy model:</b> <code>{GEMINI_MODEL}</code>",
        reply_markup=ik(
            [("⚡ Ulanishni tekshirish (Test)", "adm:testgemini")],
            [("✏️ Yangi API kalit kiritish", "adm:setgemini")],
            [("🔙 Orqaga", "adm:back")],
        ),
    )
    await cb.answer()


@admin_router.callback_query(AdminMsg, F.data == "adm:testgemini")
async def adm_testgemini(cb: types.CallbackQuery):
    await cb.answer("⏳ Gemini AI tekshirilmoqda...")
    ok, msg = await test_gemini_key()
    await cb.message.answer(
        f"{'🟢' if ok else '🔴'} <b>GEMINI TEKSHIRUVI:</b>\n\n{html.escape(msg)}",
        reply_markup=get_admin_panel_keyboard(),
    )


@admin_router.callback_query(AdminMsg, F.data == "adm:setgemini")
async def adm_setgemini(cb: types.CallbackQuery, state: FSMContext):
    await state.set_state(AdminGemini.key)
    await cb.message.answer("🔑 <b>Yangi Gemini API kalitini yuboring:</b>\n\nBekor qilish: /cancel")
    await cb.answer()


@admin_router.message(AdminGemini.key, AdminMsg, F.text)
async def adm_savegemini(m: types.Message, state: FSMContext):
    new_k = m.text.strip()
    if len(new_k) < 15:
        return await m.answer("❌ Kalit juda qisqa!")
    status_m = await m.answer("⏳ <b>Kalit tekshirilmoqda...</b>")
    ok, msg = await test_gemini_key(new_k)
    if ok:
        set_setting("gemini_api_key", new_k)
        await state.clear()
        await status_m.edit_text(f"✅ <b>Yangi Gemini API kaliti saqlandi!</b>\n\n{html.escape(msg)}", reply_markup=get_admin_panel_keyboard())
    else:
        await status_m.edit_text(f"❌ <b>Kalit yaroqsiz:</b>\n<code>{html.escape(msg)}</code>")


@admin_router.callback_query(AdminMsg, F.data == "adm:groq")
async def adm_groq(cb: types.CallbackQuery):
    cur_k = get_groq_api_key()
    masked = (cur_k[:6] + "..." + cur_k[-4:]) if len(cur_k) > 10 else (cur_k or "Kiritilmagan")
    await cb.message.answer(
        f"⚡️ <b>GROQ AI API SOZLAMALARI:</b>\n\n🔐 <b>Joriy kalit:</b> <code>{masked}</code>",
        reply_markup=ik(
            [("⚡ Ulanishni tekshirish (Test)", "adm:testgroq")],
            [("✏️ Yangi Groq kalit kiritish", "adm:setgroq")],
            [("🔙 Orqaga", "adm:back")],
        ),
    )
    await cb.answer()


@admin_router.callback_query(AdminMsg, F.data == "adm:testgroq")
async def adm_testgroq(cb: types.CallbackQuery):
    await cb.answer("⏳ Groq tekshirilmoqda...")
    ok, msg = await test_groq_key()
    await cb.message.answer(f"{'🟢' if ok else '🔴'} <b>GROQ TEKSHIRUVI:</b>\n\n{html.escape(msg)}", reply_markup=get_admin_panel_keyboard())


@admin_router.callback_query(AdminMsg, F.data == "adm:setgroq")
async def adm_setgroq(cb: types.CallbackQuery, state: FSMContext):
    await state.set_state(AdminGroq.key)
    await cb.message.answer("⚡️ <b>Yangi Groq API kalitini yuboring:</b>\n\nBekor qilish: /cancel")
    await cb.answer()


@admin_router.message(AdminGroq.key, AdminMsg, F.text)
async def adm_savegroq(m: types.Message, state: FSMContext):
    new_k = m.text.strip()
    if len(new_k) < 15:
        return await m.answer("❌ Groq kaliti juda qisqa!")
    status_m = await m.answer("⏳ <b>Groq tekshirilmoqda...</b>")
    ok, msg = await test_groq_key(new_k)
    if ok:
        set_setting("groq_api_key", new_k)
        await state.clear()
        await status_m.edit_text(f"✅ <b>Yangi Groq kaliti saqlandi!</b>\n\n{html.escape(msg)}", reply_markup=get_admin_panel_keyboard())
    else:
        await status_m.edit_text(f"❌ <b>Groq kaliti yaroqsiz:</b>\n<code>{html.escape(msg)}</code>")


@admin_router.callback_query(AdminMsg, F.data == "adm:youtube")
async def adm_youtube(cb: types.CallbackQuery):
    cur_k = get_youtube_api_key()
    masked = (cur_k[:6] + "..." + cur_k[-4:]) if len(cur_k) > 10 else (cur_k or "Kiritilmagan")
    await cb.message.answer(
        f"🎥 <b>YOUTUBE DATA API V3 SOZLAMALARI:</b>\n\n🔐 <b>Joriy kalit:</b> <code>{masked}</code>",
        reply_markup=ik(
            [("⚡ Ulanishni tekshirish (Test)", "adm:testyoutube")],
            [("✏️ Yangi YouTube API kalit kiritish", "adm:setyoutube")],
            [("🔙 Orqaga", "adm:back")],
        ),
    )
    await cb.answer()


@admin_router.callback_query(AdminMsg, F.data == "adm:testyoutube")
async def adm_testyoutube(cb: types.CallbackQuery):
    await cb.answer("⏳ YouTube tekshirilmoqda...")
    ok, msg = await test_youtube_key()
    await cb.message.answer(f"{'🟢' if ok else '🔴'} <b>YOUTUBE TEKSHIRUVI:</b>\n\n{html.escape(msg)}", reply_markup=get_admin_panel_keyboard())


@admin_router.callback_query(AdminMsg, F.data == "adm:setyoutube")
async def adm_setyoutube(cb: types.CallbackQuery, state: FSMContext):
    await state.set_state(AdminYouTube.key)
    await cb.message.answer("🎥 <b>Yangi YouTube Data API v3 kalitini yuboring:</b>\n\nBekor qilish: /cancel")
    await cb.answer()


@admin_router.message(AdminYouTube.key, AdminMsg, F.text)
async def adm_saveyoutube(m: types.Message, state: FSMContext):
    new_k = m.text.strip()
    if len(new_k) < 15:
        return await m.answer("❌ Kalit juda qisqa!")
    status_m = await m.answer("⏳ <b>YouTube tekshirilmoqda...</b>")
    ok, msg = await test_youtube_key(new_k)
    if ok:
        set_setting("youtube_api_key", new_k)
        await state.clear()
        await status_m.edit_text(f"✅ <b>YouTube kaliti saqlandi!</b>\n\n{html.escape(msg)}", reply_markup=get_admin_panel_keyboard())
    else:
        await status_m.edit_text(f"❌ <b>YouTube kaliti yaroqsiz:</b>\n<code>{html.escape(msg)}</code>")


# --- BACKUP & RESTORE ---

@admin_router.callback_query(AdminMsg, F.data.in_(["adm:backup", "adm:backup_export", "adm:download_backup"]))
async def adm_backup_export(cb: types.CallbackQuery):
    await cb.answer("⏳ Zaxira fayli yaratilmoqda...")
    try:
        filepath = create_backup_file()
        if not os.path.exists(filepath):
            return await cb.message.answer("❌ Zaxira fayli yaratib bo'lmadi.")
        filename = os.path.basename(filepath)
        doc = types.FSInputFile(filepath, filename=filename)
        caption = (
            f"💾 <b>AUTOMEDIA BAZA ZAXIRASI (BACKUP)</b>\n\n"
            f"📅 <b>Sana:</b> <code>{datetime.now(TZ).strftime('%d.%m.%Y %H:%M:%S')}</code>\n"
            f"📁 <b>Fayl:</b> <code>{filename}</code>"
        )
        await cb.message.answer_document(doc, caption=caption)
    except Exception as e:
        logger.error(f"Backup yuborish xatosi: {e}")
        await cb.message.answer(f"❌ <b>Xatolik:</b> <code>{html.escape(str(e))}</code>")


@admin_router.message(Command("backup"), F.chat.type == "private", AdminMsg)
async def cmd_admin_backup(m: types.Message):
    status_msg = await m.answer("⏳ <b>Baza zaxirasi tayyorlanmoqda...</b>")
    try:
        filepath = create_backup_file()
        if not os.path.exists(filepath):
            return await status_msg.edit_text("❌ Zaxira fayli yaratib bo'lmadi.")
        filename = os.path.basename(filepath)
        doc = types.FSInputFile(filepath, filename=filename)
        caption = (
            f"💾 <b>AUTOMEDIA - BAZA ZAXIRASI</b>\n\n"
            f"📅 <b>Sana:</b> <code>{datetime.now(TZ).strftime('%d.%m.%Y %H:%M:%S')}</code>\n"
            f"📁 <b>Fayl:</b> <code>{filename}</code>"
        )
        await m.answer_document(doc, caption=caption)
        await status_msg.delete()
    except Exception as e:
        logger.error(f"/backup xatosi: {e}")
        await status_msg.edit_text(f"❌ Xatolik: {e}")


@admin_router.message(Command("restore"), F.chat.type == "private", AdminMsg)
async def cmd_admin_restore(m: types.Message, state: FSMContext):
    await state.set_state(AdminRestore.file)
    await m.answer("♻️ <b>BAZANI TIKLASH (RESTORE)</b>\n\nZaxira (<b>.json</b> yoki <b>.db</b>) faylini shu yerga yuboring...\n\n<i>Bekor qilish: /cancel</i>")


@admin_router.callback_query(AdminMsg, F.data.in_(["adm:restore", "adm:restore_backup", "adm:restore_import"]))
async def adm_restore_backup(cb: types.CallbackQuery, state: FSMContext):
    await state.set_state(AdminRestore.file)
    await cb.message.answer("📥 <b>BAZANI QAYTA TIKLASH</b>\n\nZaxira (<b>.json</b> yoki <b>.db</b>) faylini yuboring...\n\n<i>Bekor qilish: /cancel</i>")
    await cb.answer()


@admin_router.message(AdminRestore.file, AdminMsg, F.document)
async def adm_process_restore_file(m: types.Message, state: FSMContext, bot: Bot):
    doc = m.document
    fname = (doc.file_name or "").lower()
    if not (fname.endswith(".json") or fname.endswith(".db") or fname.endswith(".sqlite")):
        return await m.answer("❌ Faqat <code>.json</code> yoki <code>.db</code> zaxira fayllarini yuboring.")

    await state.clear()
    status_msg = await m.answer("⏳ <b>Zaxira fayli tekshirilmoqda va tiklanmoqda...</b>")

    temp_dir = "temp_backups"
    os.makedirs(temp_dir, exist_ok=True)
    safe_name = os.path.basename(doc.file_name or "restore.json")
    temp_path = os.path.join(temp_dir, f"restore_{int(time.time())}_{safe_name}")

    try:
        file_info = await bot.get_file(doc.file_id)
        await bot.download_file(file_info.file_path, temp_path)
        ok, summary = restore_database_from_file(temp_path)
        if ok:
            await status_msg.edit_text(
                f"✅ <b>Barcha ma'lumotlar muvaffaqiyatli tiklandi!</b>\n\n📊 <b>Hisobot:</b>\n{summary}",
                reply_markup=get_admin_panel_keyboard(),
            )
        else:
            await status_msg.edit_text(f"❌ <b>Tiklash xatosi:</b>\n<code>{html.escape(summary)}</code>")
    except Exception as e:
        logger.error(f"Fayl tiklash xatosi: {e}")
        await status_msg.edit_text(f"❌ <b>Tiklash xatosi:</b>\n<code>{html.escape(str(e))}</code>")
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except Exception:
                pass


@admin_router.message(AdminMsg, F.chat.type == "private", F.document)
async def adm_direct_document_handler(m: types.Message, state: FSMContext, bot: Bot):
    fname = (m.document.file_name or "").lower()
    if fname.endswith(".json") or fname.endswith(".db") or fname.endswith(".sqlite"):
        await adm_process_restore_file(m, state, bot)


# --- STATISTIKA, TO'LOVLAR, KANALLAR VA FOYDALANUVCHILAR ---

@admin_router.callback_query(AdminMsg, F.data.in_(["adm:back", "adm:refresh"]))
async def adm_back_btn(cb: types.CallbackQuery, state: FSMContext):
    await state.clear()
    text = get_admin_panel_text()
    try:
        await cb.message.edit_text(text, reply_markup=get_admin_panel_keyboard())
    except Exception:
        await cb.message.answer(text, reply_markup=get_admin_panel_keyboard())
    await cb.answer()


@admin_router.callback_query(AdminMsg, F.data == "adm:keys_menu")
async def adm_keys_menu(cb: types.CallbackQuery):
    def _mask(k: str) -> str:
        return (k[:6] + "..." + k[-4:]) if len(k) > 10 else (k or "Kiritilmagan")

    await cb.message.answer(
        "🔑 <b>AI VA TIZIM KALITLARI:</b>\n\n"
        f"🌐 <b>Gemini AI:</b> <code>{_mask(get_gemini_api_key())}</code>\n"
        f"⚡️ <b>Groq AI:</b> <code>{_mask(get_groq_api_key())}</code>\n"
        f"🎥 <b>YouTube API:</b> <code>{_mask(get_youtube_api_key())}</code>",
        reply_markup=ik(
            [("🔑 Gemini AI", "adm:gemini"), ("⚡️ Groq AI", "adm:groq")],
            [("🎥 YouTube API", "adm:youtube"), ("🔒 Majburiy Kanallar", "adm:req")],
            [("🔙 Admin panelga qaytish", "adm:back")],
        ),
    )
    await cb.answer()


@admin_router.callback_query(AdminMsg, F.data == "adm:stats")
async def adm_stats(cb: types.CallbackQuery):
    users = (await q_async("SELECT COUNT(*) c FROM users", one=True))["c"]
    by_plan = {
        k: (await q_async("SELECT COUNT(*) c FROM subscriptions WHERE plan_name=?", (k,), one=True))["c"]
        for k in PRIMARY_PLAN_KEYS
    }
    income = (await q_async("SELECT COALESCE(SUM(amount),0) s FROM payments WHERE status='approved'", one=True))["s"]
    pending = (await q_async("SELECT COUNT(*) c FROM payments WHERE status='pending'", one=True))["c"]
    ch = await q_async("SELECT COUNT(*) c, COALESCE(SUM(posts_sent),0) p, COALESCE(SUM(polls_sent),0) pl FROM channels WHERE COALESCE(unlinked, 0)=0", one=True)
    agent_runs = (await q_async("SELECT COUNT(*) c FROM ai_agent_logs", one=True))["c"]
    avg_qc = (await q_async("SELECT COALESCE(ROUND(AVG(score),1), 0) s FROM ai_quality_reviews", one=True))["s"]

    income_str = f"{income:,} so'm".replace(",", " ")
    await cb.message.answer(
        "📊 <b>BOTNING BATAFSIL STATISTIKASI:</b>\n\n"
        f"👤 <b>Jami foydalanuvchilar:</b> <b>{users} ta</b>\n"
        + "\n".join(f"💎 {PLANS[k]['name']}: <b>{v} ta</b>" for k, v in by_plan.items())
        + f"\n\n💳 <b>Kutilayotgan to'lovlar:</b> <b>{pending} ta</b>\n"
        f"💰 <b>Jami tasdiqlangan tushum:</b> <code>{income_str}</code>\n"
        f"📺 <b>Ulangan kanallar:</b> <b>{ch['c']} ta</b>\n"
        f"📝 <b>Yuborilgan AI postlar:</b> <b>{ch['p']} ta</b>\n"
        f"📊 <b>Yuborilgan so'rovnomalar:</b> <b>{ch['pl']} ta</b>\n"
        f"🤖 <b>AI Agent operatsiyalari:</b> <b>{agent_runs} ta</b> (O'rtacha QC ball: <b>{avg_qc}/10</b>)",
        reply_markup=ik([("🔙 Admin panel", "adm:back")]),
    )
    await cb.answer()


@admin_router.callback_query(AdminMsg, F.data == "adm:pay")
async def adm_pay(cb: types.CallbackQuery, bot: Bot):
    rows = await q_async("SELECT * FROM payments WHERE status='pending' ORDER BY id LIMIT 10")
    if not rows:
        await cb.message.answer("✅ <b>Hozirda kutilayotgan to'lovlar mavjud emas.</b>")
        return await cb.answer()
    for p in rows:
        amt_str = f"{p['amount']:,} so'm".replace(",", " ")
        cap = f"💳 <b>To'lov #{p['id']}</b>\nFoydalanuvchi: <code>{p['user_id']}</code>\nTarif: <b>{PLANS[p['plan']]['name']}</b> — <code>{amt_str}</code>"
        kb = ik([("✅ Tasdiqlash", f"pay_ok:{p['id']}"), ("❌ Rad etish", f"pay_no:{p['id']}")])
        if p["file_id"] and p["file_id"] != "tolovapi":
            await bot.send_photo(cb.from_user.id, p["file_id"], caption=cap, reply_markup=kb)
        else:
            await cb.message.answer(cap, reply_markup=kb)
    await cb.answer()


@admin_router.callback_query(AdminMsg, F.data == "adm:channels")
async def adm_channels(cb: types.CallbackQuery):
    rows = await q_async("SELECT * FROM channels WHERE COALESCE(unlinked, 0)=0 ORDER BY posts_sent DESC LIMIT 25")
    if not rows:
        await cb.message.answer("📺 <b>Baza bo'sh:</b> Hozircha ulangan faol kanallar mavjud emas.")
        return await cb.answer()
    text = "📺 <b>Barcha Ulangan Kanallar (Admin ko'rinishi):</b>\n\n" + "\n".join(
        f"{'🟢' if r['active'] else '⏸'} <b>{html.escape(r['title'])}</b> (ID: <code>{r['channel_id']}</code>)\n"
        f"Egasi: <code>{r['owner_id']}</code> | Guruh: <code>{r['group_id'] or 'Yo`q'}</code> | Post: {r['posts_sent']} | So'rov: {r['polls_sent']}\n"
        for r in rows
    )
    await cb.message.answer(text, reply_markup=ik([("🔙 Orqaga", "adm:back")]))
    await cb.answer()


@admin_router.callback_query(AdminMsg, F.data.in_(["adm:user", "adm:user_manage"]))
async def adm_user(cb: types.CallbackQuery, state: FSMContext):
    await state.set_state(AdminUser.uid)
    await cb.message.answer("⚙️ <b>FOYDALANUVCHINI BOSHQARISH:</b>\n\nTelegram ID raqamini yuboring:\n\n<i>Bekor qilish: /cancel</i>")
    await cb.answer()


def user_admin_card(uid: int):
    u = q("SELECT * FROM users WHERE user_id=?", (uid,), one=True)
    if not u:
        return None, None
    plan, exp = get_user_plan(uid)
    n = q("SELECT COUNT(*) c FROM channels WHERE owner_id=? AND COALESCE(unlinked, 0)=0", (uid,), one=True)["c"]
    p_info = PLANS.get(plan, PLANS["start"])
    text = (
        f"👤 <b>Foydalanuvchi:</b> {html.escape(u['full_name'] or '')} (<code>{uid}</code>)\n"
        f"🔗 @{u['username'] or 'Yo`q'}\n"
        f"💎 <b>Joriy tarif:</b> <b>{p_info['name']}</b>"
        + (f" ({fmt_dt(exp)} gacha)" if exp else " (Cheksiz / Bepul)")
        + f"\n📺 <b>Ulangan kanallar:</b> {n} ta\n"
        f"⚙️ <b>Holati:</b> {'🚫 Bloklangan' if u['banned'] else '✅ Faol'}"
    )
    kb = ik(
        [("🎁 START (Bepul)", f"ug:{uid}:start"), ("🎁 PRO KANAL (30 kun)", f"ug:{uid}:pro")],
        [("🎁 MAX MEDIA (30 kun)", f"ug:{uid}:max"), ("❌ Tarifni bekor qilish", f"urev:{uid}")],
        [("🚫 Bloklash / ✅ Ochish", f"uban:{uid}"), ("🔙 Admin panel", "adm:back")],
    )
    return text, kb


@admin_router.message(AdminUser.uid, AdminMsg, F.text)
async def adm_user_find(m: types.Message, state: FSMContext):
    if not m.text.strip().lstrip("-").isdigit():
        return await m.answer("Faqat raqam yuboring.")
    text, kb = user_admin_card(int(m.text.strip()))
    if not text:
        return await m.answer("❌ Foydalanuvchi topilmadi.")
    await state.clear()
    await m.answer(text, reply_markup=kb)


@admin_router.callback_query(AdminMsg, F.data.startswith(("ug:", "urev:", "uban:")))
async def adm_user_action(cb: types.CallbackQuery, bot: Bot):
    parts = cb.data.split(":")
    uid = int(parts[1])
    if parts[0] == "ug":
        apply_plan(uid, parts[2])
        try:
            await bot.send_message(uid, f"🎁 <b>Tabriklaymiz!</b> Sizga admin tomonidan <b>{PLANS[parts[2]]['name']}</b> tarifi 30 kunga faollashtirildi.")
        except Exception:
            pass
    elif parts[0] == "urev":
        await q_async("UPDATE users SET plan=NULL, expires_at=NULL WHERE user_id=?", (uid,), commit=True)
        await q_async("UPDATE subscriptions SET plan_name='start', expires_at=NULL WHERE user_id=?", (uid,), commit=True)
    else:
        await q_async("UPDATE users SET banned = 1 - banned WHERE user_id=?", (uid,), commit=True)
    text, kb = user_admin_card(uid)
    await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer("Bajarildi!")


@admin_router.callback_query(AdminMsg, F.data == "adm:req")
async def adm_req(cb: types.CallbackQuery):
    rows = [r["chat"] for r in await q_async("SELECT chat FROM required")]
    await cb.message.answer(
        "🔒 <b>Majburiy Obuna Kanallari:</b>\n\n"
        + ("\n".join(rows) or "Hozircha yo'q")
        + "\n\n➕ Qo'shish: <code>/addreq @kanal</code>\n➖ Olib tashlash: <code>/delreq @kanal</code>"
    )
    await cb.answer()


@admin_router.message(Command("addreq"), AdminMsg)
async def add_req(m: types.Message):
    parts = m.text.split()
    if len(parts) < 2 or not parts[1].startswith("@"):
        return await m.answer("Format: <code>/addreq @kanal</code>")
    await q_async("INSERT OR IGNORE INTO required VALUES (?)", (parts[1],), commit=True)
    await m.answer(f"✅ <b>{parts[1]} majburiy obuna ro'yxatiga qo'shildi.</b>")


@admin_router.message(Command("delreq"), AdminMsg)
async def del_req(m: types.Message):
    parts = m.text.split()
    if len(parts) < 2:
        return await m.answer("Format: <code>/delreq @kanal</code>")
    await q_async("DELETE FROM required WHERE chat=?", (parts[1],), commit=True)
    await m.answer("🗑 <b>Majburiy kanallardan olib tashlandi.</b>")


# --- BROADCAST ---

@admin_router.callback_query(AdminMsg, F.data == "adm:bcast")
async def adm_bcast(cb: types.CallbackQuery):
    await cb.message.answer(
        "📣 <b>Reklama xabari kimlarga yuborilsin?</b>",
        reply_markup=ik(
            [("👥 Foydalanuvchilarga", "bc:users"), ("📺 Kanallarga", "bc:channels")],
            [("🌐 Barchasiga (User + Kanal)", "bc:both")],
        ),
    )
    await cb.answer()


@admin_router.callback_query(AdminMsg, F.data.startswith("bc:") & (F.data != "bc:go") & (F.data != "bc:cancel"))
async def bc_target(cb: types.CallbackQuery, state: FSMContext):
    await state.set_state(Bcast.content)
    await state.update_data(target=cb.data.split(":")[1])
    await cb.message.answer("📝 <b>Reklama xabaringizni yuboring</b> (Matn, rasm, video, havola):")
    await cb.answer()


@admin_router.message(Bcast.content, AdminMsg)
async def bc_content(m: types.Message, state: FSMContext):
    await state.update_data(chat_id=m.chat.id, msg_id=m.message_id)
    d = await state.get_data()
    t_names = {"users": "Foydalanuvchilar", "channels": "Kanallar", "both": "Barcha foydalanuvchilar va kanallar"}
    await m.answer(
        f"📣 <b>Tasdiqlang:</b>\n\n"
        f"🎯 <b>Nishon:</b> <b>{t_names.get(d['target'], d['target'])}</b>\n\n"
        "Xabarni yuborishni boshlaymizmi?",
        reply_markup=ik([("🚀 Yuborishni boshlash", "bc:go"), ("❌ Bekor qilish", "bc:cancel")]),
    )


@admin_router.callback_query(AdminMsg, F.data == "bc:go")
async def bc_go(cb: types.CallbackQuery, state: FSMContext, bot: Bot):
    d = await state.get_data()
    if "msg_id" not in d:
        return await cb.answer("Avval xabar yuboring!", show_alert=True)
    target, src_chat, src_msg = d["target"], d["chat_id"], d["msg_id"]
    await state.clear()

    ids = []
    if target in ("users", "both"):
        ids += [r["user_id"] for r in await q_async("SELECT user_id FROM users WHERE banned=0")]
    if target in ("channels", "both"):
        ids += [r["channel_id"] for r in await q_async("SELECT channel_id FROM channels WHERE active=1 AND COALESCE(unlinked, 0)=0")]

    await cb.message.edit_text(f"⏳ <b>Yuborilmoqda...</b> Jami qabul qiluvchilar: <b>{len(ids)} ta</b>")
    ok = fail = 0
    for tid in ids:
        try:
            await bot.copy_message(chat_id=tid, from_chat_id=src_chat, message_id=src_msg)
            ok += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.04)

    await cb.message.answer(
        f"✅ <b>Yuborish yakunlandi!</b>\n\nYetkazildi: <b>{ok} ta</b>\nYetkazilmadi: <b>{fail} ta</b>",
        reply_markup=get_admin_panel_keyboard(),
    )
    await cb.answer()


@admin_router.callback_query(AdminMsg, F.data == "bc:cancel")
async def bc_cancel(cb: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.message.answer("❌ Reklama bekor qilindi.")
    await cb.answer()
