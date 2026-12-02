"""
BOT.PY - AutoMedia (VOLTA AI) Asosiy Ishga Tushirish Moduli.
Telegram Dispatcher, SubGate Middleware, Shared aiohttp Session, Scheduler va Render Health Server.
"""
import asyncio
import logging
import os

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

import database  # Baza va migratsiyalarni avtomatik ishga tushiradi
from agents.moderator_agent import get_cached_bot_info
from config import ADMIN_IDS, BOT_TOKEN, GEMINI_MODEL
from handlers import (
    SubGate,
    admin_router,
    channel_router,
    common_router,
    group_router,
    scheduled_router,
    user_router,
)
from scheduler import setup_scheduler
from services.backup_service import auto_restore_channels
from services.llm_client import close_http_session, get_http_session

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("automedia.main")


def create_bot_and_dispatcher() -> tuple[Bot, Dispatcher]:
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())

    dp.message.outer_middleware(SubGate())
    dp.callback_query.outer_middleware(SubGate())

    # Tartib muhim: admin buyruqlari (/backup, hujjat tiklash) oddiy user routerdan oldin turadi
    dp.include_router(common_router)
    dp.include_router(admin_router)
    dp.include_router(user_router)
    dp.include_router(channel_router)
    dp.include_router(scheduled_router)
    dp.include_router(group_router)
    return bot, dp


async def run_render_web_server() -> web.AppRunner | None:
    port_str = os.getenv("PORT")
    if not port_str:
        return None
    try:
        port = int(port_str)

        async def handle_ping(request):
            return web.Response(text="AutoMedia Bot is running smoothly!")

        app = web.Application()
        app.router.add_get("/", handle_ping)
        app.router.add_get("/health", handle_ping)

        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", port)
        await site.start()
        logger.info(f"Render Health Check server {port}-portda ishga tushdi.")
        return runner
    except Exception as e:
        logger.warning(f"Health server xatosi: {e}")
        return None


bot, dp = create_bot_and_dispatcher()


async def main() -> None:
    auto_restore_channels()
    await get_http_session()
    try:
        await get_cached_bot_info(bot)
    except Exception as e_me:
        logger.warning(f"Bot ma'lumotlarini keshlashda ogohlantirish: {e_me}")

    web_runner = await run_render_web_server()
    scheduler = setup_scheduler(bot)
    scheduler.start()
    logger.info(f"AutoMedia to'liq ishga tushdi! Model: {GEMINI_MODEL}, Admin: {ADMIN_IDS}")

    try:
        while True:
            try:
                await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
                break
            except Exception as e:
                if "Unauthorized" in str(e):
                    logger.critical(
                        "❌ XATOLIK: Bot Tokeni noto'g'ri yoki Telegram (@BotFather) tomonidan bekor qilingan!\n"
                        "Iltimos, @BotFather orqali tokeningizni yangilang va BOT_TOKEN o'zgaruvchisiga kiriting."
                    )
                    break
                logger.error(f"⚠️ Telegram ulanishida uzilish: {e}. 5 soniyadan so'ng qayta ulanmoqda...")
                await asyncio.sleep(5)
    finally:
        try:
            scheduler.shutdown(wait=False)
        except Exception:
            pass
        if web_runner is not None:
            try:
                await web_runner.cleanup()
            except Exception:
                pass
        await close_http_session()
        try:
            await bot.session.close()
        except Exception:
            pass


if __name__ == "__main__":
    asyncio.run(main())
