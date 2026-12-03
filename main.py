"""
MAIN.PY - AutoMedia (VOLTA AI) Asosiy Kirish Nuqtasi (Compatibility Entrypoint).
Render (Procfile: web: python main.py) va lokal ishga tushirish uchun modulli bot.py ni chaqiradi.
"""
import asyncio
import os
import sys

_ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

from bot import bot, dp, main
from database import db, get_connection, q, q_async
from database.repositories import (
    get_gemini_api_key,
    get_groq_api_key,
    get_pexels_api_key,
    get_youtube_api_key,
)
from services.backup_service import (
    auto_backup_channels,
    auto_restore_channels,
    create_backup_file,
    create_user_backup,
    generate_full_backup_data,
    restore_database_from_file,
    restore_user_backup,
)
from services.llm_client import test_gemini_key, test_groq_key
from services.media_service import test_youtube_key

__all__ = [
    "bot",
    "dp",
    "main",
    "db",
    "get_connection",
    "q",
    "q_async",
    "get_gemini_api_key",
    "get_groq_api_key",
    "get_youtube_api_key",
    "get_pexels_api_key",
    "test_gemini_key",
    "test_groq_key",
    "test_youtube_key",
    "generate_full_backup_data",
    "create_backup_file",
    "restore_database_from_file",
    "auto_backup_channels",
    "auto_restore_channels",
    "create_user_backup",
    "restore_user_backup",
]

if __name__ == "__main__":
    asyncio.run(main())
