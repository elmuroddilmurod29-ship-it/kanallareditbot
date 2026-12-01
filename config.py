"""
CONFIG.PY - VOLTA AI (Telegram Kanal Boshqaruv Boti) Konfiguratsiyasi
Barcha kalitlar, muhit o'zgaruvchilari va tizim parametrlari faqat .env orqali o'qiladi.
"""
import os
import re
from datetime import timezone, timedelta
from typing import Any, List, Set
from dotenv import load_dotenv

load_dotenv()

# Telegram Bot Token (@BotFather dan olingan)
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

# Admin Telegram ID raqamlari
ADMIN_ID_STR = os.getenv("ADMIN_ID", "").strip()
ADMIN_ID = int(ADMIN_ID_STR) if ADMIN_ID_STR.isdigit() else 0

ADMIN_IDS_RAW = os.getenv("ADMIN_IDS", str(ADMIN_ID) if ADMIN_ID else "").strip()
ADMIN_IDS: List[int] = [int(x.strip()) for x in ADMIN_IDS_RAW.replace(";", ",").split(",") if x.strip().isdigit()]
if ADMIN_ID and ADMIN_ID not in ADMIN_IDS:
    ADMIN_IDS.append(ADMIN_ID)
ADMIN_IDS_SET: Set[int] = set(ADMIN_IDS)

# Google Gemini AI Sozlamalari
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash").strip()
GEMINI_FALLBACK_MODELS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash"]

# YouTube Data API v3 Kaliti (Haqiqiy videolarni qidirish uchun)
YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "").strip()

# Pexels API Kaliti (Sifatli rasmlarni qidirish uchun)
PEXELS_API_KEY = os.getenv("PEXELS_API_KEY", "").strip()

# Groq AI Kaliti (Zaxira / Fallback generator uchun)
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()

# Render Web Service Port sozlamasi (Render avtomatik PORT beradi)
PORT = int(os.getenv("PORT", "10000"))

# SQLite ma'lumotlar bazasi fayli
DB_PATH = os.getenv("DB_PATH", "bot.db")

# To'lov va Karta rekvizitlari
DEFAULT_CARD_NUMBER = os.getenv("CARD_NUMBER", "").strip()
DEFAULT_CARD_OWNER = os.getenv("CARD_OWNER", "").strip()
TOLOV_API_URL = os.getenv("TOLOV_API", "https://tolovapi.uz/api/").rstrip("/") + "/"
SHOP_ID = os.getenv("SHOP_ID", "").strip()
SHOP_KEY = os.getenv("SHOP_KEY", "").strip()

# Toshkent vaqt mintaqasi (UTC+5)
try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("Asia/Tashkent")
except Exception:
    TZ = timezone(timedelta(hours=5))

# Yordamchi tekshiruv va formatlash funksiyalari
def is_admin(user_id: int) -> bool:
    """Foydalanuvchi admin ekanligini tekshiradi."""
    if not user_id:
        return False
    if user_id in ADMIN_IDS_SET:
        return True
    try:
        import database as db
        custom = db.get_setting("extra_admins", "")
        if custom and str(user_id) in [x.strip() for x in custom.split(",")]:
            return True
    except Exception:
        pass
    return False

def esc_html(text: Any) -> str:
    """HTML maxsus belgilarini xavfsiz formatlaydi."""
    if text is None:
        return ""
    s = str(text)
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

def fmt(num: Any) -> str:
    """Raqamlarni chiroyli formatda ajratadi (masalan: 50 000)."""
    try:
        val = int(num)
        return f"{val:,}".replace(",", " ")
    except Exception:
        return str(num)

def format_card(card: Any) -> str:
    """16 xonali karta raqamini chiroyli ajratib beradi."""
    if not card:
        return ""
    digits = re.sub(r"\D", "", str(card))
    if len(digits) == 16:
        return f"{digits[0:4]} {digits[4:8]} {digits[8:12]} {digits[12:16]}"
    return str(card)
