"""
HANDLERS/__INIT__.PY - Barcha Telegram router va middlewarelarni eksport qiladi.
"""
from handlers.admin_panel import admin_router
from handlers.channel_manage import channel_router
from handlers.common import SubGate, common_router
from handlers.group_events import group_router
from handlers.scheduled_posts import scheduled_router
from handlers.user_menu import user_router

__all__ = [
    "SubGate",
    "common_router",
    "admin_router",
    "user_router",
    "channel_router",
    "scheduled_router",
    "group_router",
]
