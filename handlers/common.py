"""
HANDLERS/COMMON.PY - Klaviaturalar, FSM Holatlar, SubGate Middleware va Umumiy Buyruqlar.
"""
import logging
from typing import Any

from aiogram import BaseMiddleware, Bot, F, Router, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

from config import ADMIN_IDS, PLANS, PRIMARY_PLAN_KEYS, is_admin
from database.connection import q_async
from database.repositories import format_plans_summary, register_user

logger = logging.getLogger("automedia.common")

common_router = Router()

AdminMsg = F.from_user.id.in_(ADMIN_IDS)


def ik(*rows) -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(text=t, url=d)
                if str(d).startswith("http")
                else types.InlineKeyboardButton(text=t, callback_data=d)
                for t, d in row
            ]
            for row in rows
        ]
    )


MENU = types.ReplyKeyboardMarkup(
    keyboard=[
        [types.KeyboardButton(text="➕ Kanal ulash"), types.KeyboardButton(text="📺 Mening kanallarim")],
        [types.KeyboardButton(text="💎 Tariflar & To'lov"), types.KeyboardButton(text="👤 Profilim")],
        [types.KeyboardButton(text="💾 Shaxsiy Zaxira")],
    ],
    resize_keyboard=True,
)


def plans_keyboard() -> types.InlineKeyboardMarkup:
    buttons = []
    for k in PRIMARY_PLAN_KEYS:
        p = PLANS[k]
        if p["price"] == 0:
            label = f"🎁 {p['name']} — Bepul (0 so'm)"
        else:
            label = f"💳 {p['name']} — {p['price']:,} so'm/oy".replace(",", " ")
        buttons.append([(label, f"buy:{k}")])
    return ik(*buttons)


def plans_text() -> str:
    return format_plans_summary()


# ============================ FSM HOLATLAR ============================

class AddCh(StatesGroup):
    channel = State()
    niche = State()
    detailed_prompt = State()
    audience = State()
    group = State()
    hours = State()


class EditPrompt(StatesGroup):
    prompt = State()


class EditHours(StatesGroup):
    hours = State()


class EditGroup(StatesGroup):
    group = State()


class AdminCard(StatesGroup):
    number = State()
    owner = State()


class AdminRestore(StatesGroup):
    file = State()


class UserRestore(StatesGroup):
    file = State()


class AdminGemini(StatesGroup):
    key = State()


class AdminGroq(StatesGroup):
    key = State()


class AdminYouTube(StatesGroup):
    key = State()


class Pay(StatesGroup):
    receipt = State()


class AdminUser(StatesGroup):
    uid = State()


class Bcast(StatesGroup):
    content = State()


class SchedPost(StatesGroup):
    content = State()
    time_input = State()
    edit_content = State()
    resched_time = State()


# ============================ MAJBURIY OBUNA MIDDLEWARE ============================

async def missing_channels(bot: Bot, uid: int):
    missing = []
    rows = await q_async("SELECT chat FROM required")
    for r in rows:
        try:
            m = await bot.get_chat_member(r["chat"], uid)
            if m.status in ("left", "kicked"):
                missing.append(r["chat"])
        except Exception as e:
            logger.warning(f"Majburiy kanal tekshirib bo'lmadi ({r['chat']}): {e}")
    return missing


def sub_keyboard(missing) -> types.InlineKeyboardMarkup:
    rows = [[(f"📢 {c}", f"https://t.me/{c.lstrip('@')}")] for c in missing]
    rows.append([("✅ Obunani tekshirish", "check_sub")])
    return ik(*rows)


class SubGate(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        bot: Any = data.get("bot")
        if isinstance(event, types.Message):
            chat = event.chat
        elif isinstance(event, types.CallbackQuery) and event.message:
            chat = event.message.chat
        else:
            chat = None

        if user is None or chat is None or chat.type != "private" or is_admin(user.id):
            return await handler(event, data)
        if isinstance(event, types.CallbackQuery) and event.data == "check_sub":
            return await handler(event, data)

        register_user(user)
        row = await q_async("SELECT banned FROM users WHERE user_id=?", (user.id,), one=True)
        if row and row["banned"]:
            return
        missing = await missing_channels(bot, user.id)
        if not missing:
            return await handler(event, data)

        text = (
            "⚠️ <b>Diqqat!</b> Bot xizmatlaridan foydalanish uchun quyidagi homiy kanallarga obuna bo'ling "
            "va so'ng <b>«Obunani tekshirish»</b> tugmasini bosing:"
        )
        if isinstance(event, types.CallbackQuery):
            await event.answer("Avval homiy kanallarga obuna bo'ling!", show_alert=True)
            await event.message.answer(text, reply_markup=sub_keyboard(missing))
        else:
            await event.answer(text, reply_markup=sub_keyboard(missing))


@common_router.callback_query(F.data == "check_sub")
async def check_sub(cb: types.CallbackQuery, bot: Bot):
    register_user(cb.from_user)
    missing = await missing_channels(bot, cb.from_user.id)
    if missing:
        await cb.answer("❌ Hali hamma kanallarga a'zo bo'lmadingiz!", show_alert=True)
        return
    await cb.answer("✅ Obuna muvaffaqiyatli tasdiqlandi!")
    try:
        await cb.message.delete()
    except Exception:
        pass
    await cb.message.answer("🎉 <b>Xush kelibsiz!</b> Asosiy menyudan foydalanishingiz mumkin 👇", reply_markup=MENU)


@common_router.message(
    F.text.casefold().in_({"cancel", "/cancel", "bekor", "bekor qilish", "❌ bekor qilish", "отмена", "/bekor"})
)
@common_router.message(Command("cancel"))
async def cancel_cmd(m: types.Message, state: FSMContext):
    await state.clear()
    await m.answer("❌ <b>Amaliyot bekor qilindi.</b>", reply_markup=MENU if m.chat.type == "private" else None)
