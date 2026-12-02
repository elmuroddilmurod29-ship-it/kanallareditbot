"""
HANDLERS/USER_MENU.PY - Foydalanuvchi menyusi, Profil, Shaxsiy zaxira va To'lovlar.
"""
import html
import json
import logging
import os
import time
from datetime import datetime

from aiogram import Bot, F, Router, types
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext

from config import ADMIN_IDS, PLANS, TZ, fmt_dt, is_admin, now_utc, parse_iso_utc
from database.connection import execute_insert_async, q_async
from database.repositories import (
    apply_plan,
    get_card_info,
    get_user_channels,
    get_user_subscription,
    register_user,
)
from handlers.common import AdminMsg, MENU, Pay, UserRestore, ik, plans_keyboard, plans_text
from services.backup_service import create_user_backup, restore_user_backup
from services.payment_service import check_tolovapi_status, create_tolovapi_invoice, is_tolovapi_configured

logger = logging.getLogger("automedia.user")

user_router = Router()


@user_router.message(CommandStart(), F.chat.type == "private")
async def cmd_start(m: types.Message, state: FSMContext):
    await state.clear()
    register_user(m.from_user)
    admin_hint = "\n\n👑 <b>Siz bot adminisiz!</b> Boshqaruv paneli: /admin" if is_admin(m.from_user.id) else ""
    await m.answer(
        f"👋 <b>Assalomu alaykum, {html.escape(m.from_user.full_name)}!</b>\n\n"
        "🚀 <b>AutoMedia — Professional AI Kanal & Guruh Menejeri</b>ga xush kelibsiz!\n\n"
        "⚡️ <b>Imkoniyatlarimiz:</b>\n"
        "• <b>2-Bosqichli AI Kontent</b> — Content Creator post yozadi, Quality Controller sifatni tekshiradi!\n"
        "• 🖼 <b>Xilma-xil Rasmlar</b> — Flux AI, Pexels va sifatli fotolar.\n"
        "• 📊 <b>Kafolatlangan So'rovnomalar</b> — Auditoriyani uyg'otuvchi ovoz berishlar.\n"
        "• 🛡 <b>2-Qavatli AI Moderator</b> — Haqorat, firibgarlik va yashirin spamni zudlik bilan tozalaydi.\n"
        "• 📈 <b>AI Analitika</b> — Kanal o'sishi va auditoriya qiziqishlari tahlili."
        f"{admin_hint}\n\n"
        "Pastdagi menyudan boshlang 👇",
        reply_markup=MENU,
    )

    user_chs = await get_user_channels(m.from_user.id)
    if user_chs:
        btns = [
            [(f"{'🟢' if ch['active'] else '⏸'} {ch['title']}{' 🖼' if ch.get('photo_file_id') else ''}", f"ch:{ch['channel_id']}")]
            for ch in user_chs
        ]
        await m.answer(
            f"📺 <b>Mening kanallarim ({len(user_chs)} ta):</b>\n"
            "<i>Boshqarish uchun kerakli kanalingizni tanlang 👇</i>",
            reply_markup=ik(*btns),
        )


@user_router.message(F.chat.type == "private", F.text.in_({"💎 Tariflar & To'lov", "💰 Hisobim"}))
async def my_account(m: types.Message, state: FSMContext):
    await state.clear()
    sub = get_user_subscription(m.from_user.id)
    plan = sub["plan_name"]
    exp = sub["expires_at"]
    card_num, card_own = get_card_info()
    if plan != "start" and exp:
        status = f"🟢 <b>Faol tarif:</b> <code>{PLANS[plan]['name']}</code>\n⏳ <b>Tugash vaqti:</b> <code>{fmt_dt(exp)}</code> gacha"
    else:
        status = f"🎁 <b>Faol tarif:</b> <code>{PLANS['start']['name']} (Bepul)</code>\n⏳ <b>Muddati:</b> Cheksiz (Muddatsiz)"

    await m.answer(
        f"💎 <b>TARIFLAR VA TO'LOV TIZIMI</b>\n\n"
        f"📊 <b>Sizning holatingiz:</b>\n{status}\n\n"
        f"💳 <b>To'lov kartasi:</b> <code>{card_num}</code> ({html.escape(card_own)})\n\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"<b>Mavjud Tariflar:</b>\n\n{plans_text()}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"👇 <i>Tarifni faollashtirish uchun pastdagi tugmani bosing:</i>",
        reply_markup=plans_keyboard(),
    )


@user_router.message(F.chat.type == "private", F.text == "👤 Profilim")
async def profile(m: types.Message, state: FSMContext):
    await state.clear()
    u = await q_async("SELECT * FROM users WHERE user_id=?", (m.from_user.id,), one=True)
    ch_rows = await q_async(
        "SELECT COUNT(*) c, COALESCE(SUM(posts_sent),0) p, COALESCE(SUM(polls_sent),0) pl FROM channels WHERE owner_id=? AND COALESCE(unlinked, 0)=0",
        (m.from_user.id,),
        one=True,
    )
    sub = get_user_subscription(m.from_user.id)
    plan = sub["plan_name"]
    exp = sub["expires_at"]
    joined = parse_iso_utc(u["joined_at"]) if u and u["joined_at"] else now_utc()
    await m.answer(
        "👤 <b>FOYDALANUVCHI PROFILI</b>\n\n"
        f"🆔 <b>Sizning ID:</b> <code>{m.from_user.id}</code>\n"
        f"👤 <b>Ismingiz:</b> <b>{html.escape(m.from_user.full_name)}</b>\n"
        f"📅 <b>Ro'yxatdan o'tgan:</b> <code>{fmt_dt(joined)}</code>\n"
        f"💎 <b>Joriy tarif:</b> <b>{PLANS[plan]['name']}</b>"
        f"{(' (tugaydi: ' + fmt_dt(exp) + ')') if exp else ' (Muddatsiz / Bepul)'}\n"
        f"📺 <b>Ulangan kanallar:</b> <b>{ch_rows['c']} ta</b>\n"
        f"📝 <b>Yuborilgan AI postlar:</b> <b>{ch_rows['p']} ta</b>\n"
        f"📊 <b>Yuborilgan so'rovnomalar:</b> <b>{ch_rows['pl']} ta</b>"
    )


# ============================ SHAXSIY ZAXIRA ============================

@user_router.message(F.chat.type == "private", F.text.in_({"💾 Shaxsiy Zaxira", "💾 Mening Zaxira Faylim"}))
@user_router.message(~AdminMsg, F.chat.type == "private", F.text == "/backup")
async def user_backup_menu(m: types.Message, state: FSMContext):
    await state.clear()
    uid = m.from_user.id
    ch_rows = await q_async("SELECT COUNT(*) as c FROM channels WHERE owner_id=? AND COALESCE(unlinked, 0)=0", (uid,), one=True)
    ch_count = ch_rows["c"] if ch_rows else 0
    kb = ik(
        [("📤 Zaxira faylini olish (Export)", "user_bk:export")],
        [("📥 Zaxiradan tiklash (Import)", "user_bk:restore")],
    )
    await m.answer(
        "💾 <b>SHAXSIY MA'LUMOTLAR VA KANALLAR ZAXIRASI</b>\n\n"
        "Faqat o'zingiz ulagan kanallar, AI promptlar, post soatlari va seriya sozlamalarini "
        "xavfsiz JSON fayl sifatida yuklab olishingiz yoki qayta tiklashingiz mumkin.\n\n"
        f"📊 <b>Sizning kanallaringiz soni:</b> <b>{ch_count} ta</b>\n"
        "🔒 <i>Zaxira fayli faqat sizning ID raqamingizga bog'langan.</i>",
        reply_markup=kb,
    )


@user_router.callback_query(F.data == "user_bk:export")
async def user_bk_export_handler(cb: types.CallbackQuery):
    uid = cb.from_user.id
    ch_rows = await q_async("SELECT COUNT(*) as c FROM channels WHERE owner_id=? AND COALESCE(unlinked, 0)=0", (uid,), one=True)
    count = ch_rows["c"] if ch_rows else 0
    if count == 0:
        return await cb.answer("Sizda hali ulangan kanallar mavjud emas!", show_alert=True)
    filename, content_bytes = create_user_backup(uid)
    file_doc = types.BufferedInputFile(content_bytes, filename=filename)
    caption = (
        f"💾 <b>SIZNING SHAXSIY ZAXIRA FAYLINGIZ</b>\n\n"
        f"👤 <b>ID:</b> <code>{uid}</code> | 📢 <b>Kanallar:</b> <b>{count} ta</b>\n"
        f"📅 <b>Sana:</b> <code>{datetime.now(TZ).strftime('%d.%m.%Y %H:%M:%S')}</code>"
    )
    await cb.message.answer_document(file_doc, caption=caption)
    await cb.answer("Shaxsiy zaxira fayli yuborildi!")


@user_router.callback_query(F.data == "user_bk:restore")
async def user_bk_restore_handler(cb: types.CallbackQuery, state: FSMContext):
    await state.set_state(UserRestore.file)
    await cb.message.answer(
        "📥 <b>SHAXSIY ZAXIRANI QAYTA TIKLASH</b>\n\n"
        "Avval yuklab olingan shaxsiy <b>.json</b> faylini shu yerga yuboring...\n\n"
        "<i>Bekor qilish: /cancel</i>"
    )
    await cb.answer()


@user_router.message(UserRestore.file, F.chat.type == "private", F.document)
async def user_bk_process_file(m: types.Message, state: FSMContext, bot: Bot):
    doc = m.document
    fname = (doc.file_name or "").lower()
    if not fname.endswith(".json"):
        return await m.answer("❌ Faqat <code>.json</code> formatidagi shaxsiy zaxira faylini yuboring.")

    await state.clear()
    status_msg = await m.answer("⏳ <b>Shaxsiy zaxira fayli tekshirilmoqda va tiklanmoqda...</b>")

    temp_dir = "temp_backups"
    os.makedirs(temp_dir, exist_ok=True)
    temp_path = os.path.join(temp_dir, f"user_restore_{m.from_user.id}_{int(time.time())}.json")

    try:
        file_info = await bot.get_file(doc.file_id)
        await bot.download_file(file_info.file_path, temp_path)
        with open(temp_path, "r", encoding="utf-8") as f:
            json_data = json.load(f)

        ok, res_text = restore_user_backup(m.from_user.id, json_data)
        if ok:
            await status_msg.edit_text(res_text, reply_markup=MENU)
        else:
            await status_msg.edit_text(f"❌ <b>Tiklash amalga oshmadi:</b>\n{res_text}", reply_markup=MENU)
    except json.JSONDecodeError:
        await status_msg.edit_text("❌ <b>Xatolik:</b> Fayl to'g'ri JSON formatida emas.", reply_markup=MENU)
    except Exception as e:
        logger.error(f"User restore xatosi: {e}")
        await status_msg.edit_text(f"❌ <b>Tiklash xatosi:</b> <code>{html.escape(str(e))}</code>", reply_markup=MENU)
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except Exception:
                pass


# ============================ TO'LOV JARAYONI ============================

@user_router.callback_query(F.data.startswith("buy:"))
async def buy(cb: types.CallbackQuery, state: FSMContext):
    key = cb.data.split(":")[1]
    p = PLANS.get(key)
    if not p:
        return await cb.answer("Tarif topilmadi")

    if key == "start":
        apply_plan(cb.from_user.id, "start")
        await cb.message.answer(
            "🎉 <b>START (Mutlaqo Bepul) tarifi muvaffaqiyatli faollashtirildi!</b>\n\n"
            "Marhamat, «➕ Kanal ulash» tugmasi orqali kanalingizni ulang!",
            reply_markup=MENU,
        )
        return await cb.answer("START tarifi faollashtirildi!")

    card_num, card_own = get_card_info()
    await state.set_state(Pay.receipt)
    await state.update_data(plan=key)

    kb_rows = []
    tolov_hint = ""
    if is_tolovapi_configured():
        inv = await create_tolovapi_invoice(cb.from_user.id, key, p["price"])
        if inv and inv.get("pay_url"):
            kb_rows.append([("💳 Onlayn to'lash (TolovAPI)", inv["pay_url"])])
            kb_rows.append([("🔄 To'lovni tekshirish", f"tolov_check:{inv['payment_id']}:{inv['external_id']}")])
            tolov_hint = "\n⚡️ <i>Yuqoridagi tugma orqali onlayn to'lov qilishingiz yoki kartaga o'tkazib chek yuborishingiz mumkin.</i>"

    price_str = f"{p['price']:,} so'm".replace(",", " ")
    await cb.message.answer(
        f"💳 <b>{p['name']}</b> tarifini xarid qilish\n\n"
        f"💵 <b>To'lov summasi:</b> <code>{price_str}</code>\n"
        f"💳 <b>Karta raqami:</b> <code>{card_num}</code>\n"
        f"👤 <b>Karta egasi:</b> <b>{html.escape(card_own)}</b>\n\n"
        f"📸 Kartaga o'tkazgach, <b>chek skrinshotini rasm sifatida</b> shu yerga yuboring.{tolov_hint}\n"
        "❌ Bekor qilish: /cancel",
        reply_markup=ik(*kb_rows) if kb_rows else None,
    )
    await cb.answer()


@user_router.callback_query(F.data.startswith("tolov_check:"))
async def check_tolov_cb(cb: types.CallbackQuery, state: FSMContext):
    parts = cb.data.split(":")
    if len(parts) < 3:
        return await cb.answer("Noto'g'ri ma'lumot")
    pid = int(parts[1])
    ext_id = parts[2]
    pay = await q_async("SELECT * FROM payments WHERE id=?", (pid,), one=True)
    if not pay:
        return await cb.answer("To'lov topilmadi", show_alert=True)
    if pay["status"] == "approved":
        return await cb.answer("✅ Bu to'lov allaqachon tasdiqlangan!", show_alert=True)

    st = await check_tolovapi_status(ext_id)
    if st == "paid":
        exp = apply_plan(pay["user_id"], pay["plan"])
        await q_async("UPDATE payments SET status='approved' WHERE id=?", (pid,), commit=True)
        await state.clear()
        await cb.message.answer(
            f"🎉 <b>Onlayn to'lov tasdiqlandi!</b>\n\n💎 <b>{PLANS[pay['plan']]['name']}</b> tarifi <b>{fmt_dt(exp)}</b> gacha faollashtirildi.",
            reply_markup=MENU,
        )
        return await cb.answer("✅ To'lov tasdiqlandi!")
    await cb.answer("⏳ To'lov hali tasdiqlanmadi. Birozdan so'ng qayta tekshiring.", show_alert=True)


@user_router.message(Pay.receipt, F.photo)
async def got_receipt(m: types.Message, state: FSMContext, bot: Bot):
    key = (await state.get_data())["plan"]
    p = PLANS[key]
    file_id = m.photo[-1].file_id
    pid = await execute_insert_async(
        "INSERT INTO payments (user_id, plan, amount, file_id, status, created_at) VALUES (?,?,?,?,?,?)",
        (m.from_user.id, key, p["price"], file_id, "pending", now_utc().isoformat()),
    )
    await state.clear()
    await m.answer("✅ <b>Chek qabul qilindi!</b> Admin tekshirib tasdiqlagach, tarifingiz avtomatik faollashadi.", reply_markup=MENU)

    price_str = f"{p['price']:,} so'm".replace(",", " ")
    caption = (
        f"💳 <b>Yangi To'lov #{pid}</b>\n\n"
        f"👤 <b>Foydalanuvchi:</b> {html.escape(m.from_user.full_name)} (<code>{m.from_user.id}</code>)\n"
        f"💎 <b>Tarif:</b> <b>{p['name']}</b> — <code>{price_str}</code>\n"
        f"📅 <b>Vaqti:</b> <code>{fmt_dt(now_utc())}</code>"
    )
    for aid in ADMIN_IDS:
        try:
            await bot.send_photo(
                aid,
                file_id,
                caption=caption,
                reply_markup=ik([("✅ Tasdiqlash", f"pay_ok:{pid}"), ("❌ Rad etish", f"pay_no:{pid}")]),
            )
        except Exception as e:
            logger.error(f"Adminga chek yuborilmadi ({aid}): {e}")


@user_router.message(Pay.receipt)
async def receipt_wrong(m: types.Message):
    await m.answer("⚠️ Iltimos, to'lov chekini <b>rasm (skrinshot)</b> sifatida yuboring yoki /cancel bosing.")


@user_router.callback_query(AdminMsg, F.data.startswith(("pay_ok:", "pay_no:")))
async def pay_decision(cb: types.CallbackQuery, bot: Bot):
    action, pid = cb.data.split(":")
    pay = await q_async("SELECT * FROM payments WHERE id=?", (int(pid),), one=True)
    if not pay or pay["status"] != "pending":
        return await cb.answer("Bu to'lov allaqachon ko'rib chiqilgan!", show_alert=True)
    if action == "pay_ok":
        await q_async("INSERT OR IGNORE INTO users (user_id, joined_at) VALUES (?,?)", (pay["user_id"], now_utc().isoformat()), commit=True)
        exp = apply_plan(pay["user_id"], pay["plan"])
        await q_async("UPDATE payments SET status='approved' WHERE id=?", (pay["id"],), commit=True)
        note = f"🎉 <b>To'lovingiz tasdiqlandi!</b>\n\n💎 <b>{PLANS[pay['plan']]['name']}</b> tarifi <b>{fmt_dt(exp)}</b> gacha faollashtirildi."
        status = "✅ Tasdiqlandi"
    else:
        await q_async("UPDATE payments SET status='rejected' WHERE id=?", (pay["id"],), commit=True)
        note = "❌ <b>To'lovingiz tasdiqlanmadi.</b> Qayta to'lov qiling yoki adminga murojaat qiling."
        status = "❌ Rad etildi"
    try:
        await bot.send_message(pay["user_id"], note)
    except Exception:
        pass
    await cb.message.edit_caption(caption=(cb.message.caption or "") + f"\n\n<b>{status}</b> ({html.escape(cb.from_user.full_name)})", reply_markup=None)
    await cb.answer("Bajarildi!")
