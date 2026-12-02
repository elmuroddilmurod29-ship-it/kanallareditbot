"""
CONFIG.PY - AutoMedia (VOLTA AI) Markaziy Konfiguratsiyasi.
Barcha API kalitlari, tokenlar va tizim parametrlari faqat .env muhit o'zgaruvchilaridan o'qiladi.
"""
import os
import re
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Set
from dotenv import load_dotenv

load_dotenv()

# Telegram Bot Token (@BotFather dan olinadi)
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

# Admin Telegram ID raqamlari
ADMIN_ID_STR = os.getenv("ADMIN_ID", "").strip()
ADMIN_ID = int(ADMIN_ID_STR) if ADMIN_ID_STR.isdigit() else 0

ADMIN_IDS_RAW = os.getenv("ADMIN_IDS", str(ADMIN_ID) if ADMIN_ID else "6125160021").strip()
ADMIN_IDS: List[int] = [
    int(x.strip()) for x in ADMIN_IDS_RAW.replace(";", ",").split(",") if x.strip().isdigit()
]
if ADMIN_ID and ADMIN_ID not in ADMIN_IDS:
    ADMIN_IDS.append(ADMIN_ID)
ADMIN_IDS_SET: Set[int] = set(ADMIN_IDS)

# Google Gemini AI Sozlamalari
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash").strip()
GEMINI_FALLBACK_MODELS = [
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.8-flash",
]

# YouTube Data API v3 Kaliti (.env yoki DB settings orqali olinadi)
YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "").strip()

# Pexels API Kaliti (Sifatli rasmlar uchun, ixtiyoriy)
PEXELS_API_KEY = os.getenv("PEXELS_API_KEY", "").strip()

# Groq AI Kaliti (Tezkor chat va zaxira generator uchun)
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()

# Render Web Service Port sozlamasi
PORT = int(os.getenv("PORT", "10000"))

# SQLite ma'lumotlar bazasi fayli va zaxira fayli
DB_PATH = os.getenv("DB_PATH", "bot.db")
BACKUP_FILE = "channels_backup.json"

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

BOT_START_TIME = datetime.now(TZ)
PLAN_DAYS = 30

# 3 ta optimal Freemium tarif modeli + AI Agent cheklovlari
PLANS: Dict[str, Dict[str, Any]] = {
    "start": {
        "name": "START (Bepul)",
        "price": 0,
        "channels": 1,
        "max_groups": 1,
        "daily_post_limit": 1,
        "hours": [12],
        "moderation": "standard",
        "ai_chat": False,
        "has_grounding": False,
        "has_youtube": False,
        "has_cliffhanger": False,
        "watermark": True,
        "polls": False,
        "max_ai_rewrites": 0,
        "quality_check_enabled": False,
        "ai_moderation_enabled": False,
        "analytics_enabled": False,
        "desc": "1 ta kanal/guruh, kuniga 1 ta post, standart moderatsiya (0.3s), bazaviy shablonlar",
    },
    "pro": {
        "name": "PRO KANAL",
        "price": 59000,
        "channels": 2,
        "max_groups": 2,
        "daily_post_limit": 3,
        "hours": [9, 14, 21],
        "moderation": "ai",
        "ai_chat": True,
        "has_grounding": True,
        "has_youtube": False,
        "has_cliffhanger": True,
        "watermark": False,
        "polls": True,
        "max_ai_rewrites": 1,
        "quality_check_enabled": True,
        "ai_moderation_enabled": True,
        "analytics_enabled": True,
        "desc": "2 ta kanal + 2 ta guruh, kuniga 3 ta post, Serial-Klifxenger, AI Sifat Nazorati, Google Search faktlari, reklamasiz",
    },
    "max": {
        "name": "MAX MEDIA / BIZNES",
        "price": 149000,
        "channels": 5,
        "max_groups": 999,
        "daily_post_limit": 8,
        "hours": [8, 10, 12, 14, 16, 18, 20, 22],
        "moderation": "vip",
        "ai_chat": True,
        "has_grounding": True,
        "has_youtube": True,
        "has_cliffhanger": True,
        "watermark": False,
        "polls": True,
        "max_ai_rewrites": 2,
        "quality_check_enabled": True,
        "ai_moderation_enabled": True,
        "analytics_enabled": True,
        "desc": "5 ta kanal + cheksiz guruh, kuniga 8 ta post, Google + YouTube Data API, 2x AI Sifat Nazorati, VIP AI moderatsiya, tahlil",
    },
}
# Qadimgi tarif nomlari uchun moslik (Backwards compatibility)
PLANS["basic"] = PLANS["start"]
PLANS["standard"] = PLANS["pro"]

PRIMARY_PLAN_KEYS = ("start", "pro", "max")


def is_admin(user_id: int) -> bool:
    """Foydalanuvchi admin ekanligini tekshiradi."""
    if not user_id:
        return False
    if user_id in ADMIN_IDS_SET:
        return True
    try:
        from database.repositories import get_setting
        custom = get_setting("extra_admins", "")
        if custom and str(user_id) in [x.strip() for x in custom.split(",")]:
            return True
    except Exception:
        pass
    return False


def get_bot_uptime() -> str:
    """Botning uzluksiz ishlash vaqtini chiroyli matnda qaytaradi."""
    diff = datetime.now(TZ) - BOT_START_TIME
    days = diff.days
    hours, remainder = divmod(diff.seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    parts = []
    if days > 0:
        parts.append(f"{days} kun")
    if hours > 0:
        parts.append(f"{hours} soat")
    if minutes > 0:
        parts.append(f"{minutes} daqiqa")
    if not parts:
        parts.append(f"{seconds} soniya")
    return ", ".join(parts)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso_utc(date_str: Any) -> Optional[datetime]:
    """Sanani xavfsiz UTC datetime formatiga o'tkazadi (offset-naive vs offset-aware xatolarini oldini oladi)."""
    if not date_str:
        return None
    try:
        dt = datetime.fromisoformat(str(date_str).strip())
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def fmt_dt(dt: datetime) -> str:
    """Datetime obyektini Toshkent vaqtida formatlaydi."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(TZ).strftime("%d.%m.%Y %H:%M")


def esc_html(text: Any) -> str:
    """HTML maxsus belgilarini xavfsiz formatlaydi."""
    if text is None:
        return ""
    s = str(text)
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def fmt(num: Any) -> str:
    """Raqamlarni mingliklar bilan ajratadi (masalan: 50 000)."""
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


def clean_channel_input(text: str):
    """Turli Telegram kanal/guruh havolalari yoki ID formatlarini tozalaydi."""
    text = text.strip()
    m_c = re.search(r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me)/c/(\d+)", text)
    if m_c:
        cid = int(m_c.group(1))
        return -int(f"100{cid}") if not str(cid).startswith("100") else -cid
    m = re.search(r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me)/+([a-zA-Z0-9_]+)", text)
    if m:
        u = m.group(1)
        if u not in ("joinchat", "c", "addstickers"):
            return "@" + u
    if text.startswith("@"):
        return text
    if text.lstrip("-").isdigit():
        val = int(text)
        if val > 0:
            s = str(val)
            return -int(s) if s.startswith("100") else -int(f"100{s}")
        return val
    clean = text.replace("https://", "").replace("http://", "").replace("t.me/", "").replace("/", "").strip()
    return "@" + clean if not clean.startswith("@") else clean
