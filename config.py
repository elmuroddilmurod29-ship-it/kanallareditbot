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


# ==================== PROFESSIONAL CONTENT SYSTEM ====================

# Hook Templates - 8 ta tur, har biri maxsus psixologik trigger
HOOK_TEMPLATES = {
    "curiosity": "🤫 {niche} sohasida 99% odam bilmaydigan sir...",
    "shock": "😱 {muddat} da {natija} ga erishdim - yo'l haritasi:",
    "promise": "✅ {muddat} ichida {maqsad} ga erishish formulasi:",
    "authority": "🎓 {yil} yillik {niche} eksperti eng katta {xato} ni ochib beradi:",
    "contrarian": "🛑 Hammasi '{odatiy}' deb aytsa-da, haqiqat shu:",
    "listicle": "📋 {niche} da eng katta {son} ta xato (№{critical_num} eng xavfli):",
    "story": "📖 {yil} yilda men {muammo} ga duch keldim. Qanday yechdim:",
    "data": "📊 {yil} yil {platforma} ma'lumotlari: {niche} da nima o'zgardi?",
}

# Hook parametrlari (niche ga mos keladi)
HOOK_PARAMS = {
    "it": {
        "muddat": ["7 kun", "30 kun", "3 oy"],
        "natija": ["Senior darajaga", "$3000+ oylik", "Top kompaniyaga kirish"],
        "maqsad": ["Python o'rganish", "Portfolio yaratish", "Birinchi ishni topish"],
        "xato": ["Junior xatolari", "Kod sifati", "Interviewda tushish"],
        "odatiy": ["Kop kod yozish kerak", "Universitet zarur", "Qiyin"],
        "son": ["5", "7", "3"],
        "critical_num": ["3", "1", "5"],
        "muammo": ["Ishsizlik", "Burnout", "Loyiha bekorligi"],
        "platforma": ["GitHub", "StackOverflow", "LinkedIn"],
    },
    "crypto": {
        "muddat": ["3 oy", "6 oy", "1 yil"],
        "natija": ["Depozit 10x", "Barqaror foyda", "Riskni 0 ga yetkazish"],
        "maqsad": ["Treyding o'rganish", "Risk menejmenti", "Strategiya yaratish"],
        "xato": ["FOMO", "Stop-loss yo'qligi", "Levirajdan foydalanish"],
        "odatiy": ["Kundalik treyd kerak", "Katta depozit kerak", "Sloyka ishlaydi"],
        "son": ["5", "7", "3"],
        "critical_num": ["1", "3", "5"],
        "muammo": ["Depozit yo'qolishi", "Emotsional treyd", "Margin call"],
        "platforma": ["Binance", "Bybit", "TradingView"],
    },
    "business": {
        "muddat": ["30 kun", "90 kun", "6 oy"],
        "natija": ["$1000+ oylik", "Avtomatik biznes", "Mijoz oqimi"],
        "maqsad": ["Startap boshlash", "Mijoz topish", "Mahsulot yaratish"],
        "xato": ["Tayyor mahsulot kutish", "Marketingga pul sarflash", "Yana o'rganish"],
        "odatiy": ["Katta kapital kerak", "Talab borligini bilmasdan boshlash", "Yolg'iz ishlash"],
        "son": ["5", "7", "3"],
        "critical_num": ["1", "3", "5"],
        "muammo": ["Hech kim sotib olmadi", "Mahsulot kerak emas", "Pul tugadi"],
        "platforma": ["Telegram", "Instagram", "LinkedIn"],
    },
    "gaming": {
        "muddat": ["7 kun", "30 kun", "1 oy"],
        "natija": ["6+ K/D", "Conqueror rank", "Pro o'ynash"],
        "maqsad": ["Giroskop o'rganish", "Spray control", "Game sense"],
        "xato": ["Giroskop o'chirilgan", "Yuqori sens", "Cover yo'qligi"],
        "odatiy": ["Geymer tug'ilishi kerak", "Qimmat telefon kerak", "Kuniga 10 soat"],
        "son": ["5", "7", "3"],
        "critical_num": ["1", "2", "5"],
        "muammo": ["Tez o'lim", "Rank tushishi", "Tim topolmaslik"],
        "platforma": ["PUBG Mobile", "YouTube", "Discord"],
    },
    "education": {
        "muddat": ["21 kun", "3 oy", "6 oy"],
        "natija": ["C1 daraja", "IELTS 7.5+", "Yangi kasb"],
        "maqsad": ["Til o'rganish", "Effektiv o'qish", "Xotira kuchaytirish"],
        "xato": ["Faqat o'qib yuborish", "Tizimsiz o'rganish", "Motivatsiya yo'qligi"],
        "odatiy": ["Yoshda o'rganish kerak", "Qimmat kurs kerak", "Uzoq vaqt ketadi"],
        "son": ["5", "7", "3"],
        "critical_num": ["1", "3", "5"],
        "muammo": ["Unutish", "Kechikish", "Natija yo'qligi"],
        "platforma": ["Anki", "Notion", "YouTube"],
    },
    "universal": {
        "muddat": ["30 kun", "3 oy", "6 oy"],
        "natija": ["Natijaga erishish", "O'zgarish", "Muvaffaqiyat"],
        "maqsad": ["Maqsadga erishish", "O'zini yaxshilash", "Reja bajarish"],
        "xato": ["Tizimsizlik", "Kechikish", "Noto'g'ri yo'l"],
        "odatiy": ["Qiyin", "Uzoq", "Imkonsiz"],
        "son": ["5", "7", "3"],
        "critical_num": ["1", "3", "5"],
        "muammo": ["Muvaffaqiyatsizlik", "Motivatsiya yo'qligi", "Vaqt yetishmasligi"],
        "platforma": ["Telegram", "YouTube", "Kitoblar"],
    },
}

# CTA Templates - har post oxirida majburiy
CTA_TEMPLATES = {
    "engagement": "👇 Siz qanday? {savol} — jaqsi javobga ❤️ bosaman!",
    "save": "💾 Ushbu postni saqlab qo'ying — kechroq {sabab} uchun kerak bo'ladi!",
    "poll": "📊 Pastdagi so'rovnomada ishtirok eting — ertaga natija + tahlil!",
    "series": "🔔 Keyingi postda {keyingi_mavzu} ni ko'rsatyam — obuna bo'lib kuting!",
    "channel": "📢 Kanalga obuna bo'ling — {keyingi_mavzu} haqida yozaman!",
    "action": "🚀 Hozir {harakat} qiling va natijani kommente yozing!",
}

# CTA parametrlari
CTA_PARAMS = {
    "it": {
        "savol": ["Qaysi til/texnologiya?", "Eng qiyin nima edi?", "Portfolio bormi?"],
        "sabab": ["Interviewga tayyorgarlik", "Loyiha boshlash", "Kod namunasi kerak bo'lganda"],
        "keyingi_mavzu": ["Django/FastAPI", "Docker/K8s", "System Design"],
        "harakat": ["GitHub repo oching", "Bir funksiya yozing", "Test yozing"],
    },
    "crypto": {
        "savol": ["Qaysi koin/strategiya?", "Stop-loss qo'yasizmi?", "Risk % necha?"],
        "sabab": ["Keyingi treyd uchun", "Journal yozish", "Tahlil qilish"],
        "keyingi_mavzu": ["Smart Money", "Funding rate", "Liquidation map"],
        "harakat": ["TradingView oching", "Stop-loss qo'ying", "Risk hisoblab ko'ring"],
    },
    "business": {
        "savol": ["Qaysi niche?", "Birinchi mijoz kim?", "MVP tayyormi?"],
        "sabab": ["Startap rejasini yozish", "Mijoz profilini tuzish", "Lansiring uchun"],
        "keyingi_mavzu": ["Sales funnel", "Email marketing", "Avtomatlashtirish"],
        "harakat": ["Landing page yarating", "10 ta mijozga yozing", "Offer tuzing"],
    },
    "gaming": {
        "savol": ["Qaysi senzitivlik?", "Solo mi squadmi?", "K/D necha?"],
        "sabab": ["Keyingi o'yin uchun", "Sozlamalarni saqlash", "Timga ulashish"],
        "keyingi_mavzu": ["Nade/Lineup", "Rotation", "Clutch psychology"],
        "harakat": ["Giroskop sozlang", "Training o'ynaying", "Demo ko'ring"],
    },
    "education": {
        "savol": ["Qaysi usul?", "Kuniga necha soat?", "Natija bormi?"],
        "sabab": ["Darslik tuzish", "Takrorlash uchun", "Imtihonga tayyorgarlik"],
        "keyingi_mavzu": ["Spaced Repetition", "Active Recall", "Feynman usuli"],
        "harakat": ["Anki kartochka yarating", "10 daqiqa o'qing", "Yozib ko'ring"],
    },
    "universal": {
        "savol": ["Qaysi yo'l?", "Natija qanday?", "Qiyinmi?"],
        "sabab": ["Kelajakda kerak bo'ladi", "Esda qolishi uchun", "Do'stlarga"],
        "keyingi_mavzu": ["Keyingi mavzu", "Davom etadi", "Yangi seriya"],
        "harakat": ["Boshlang", "Sinab ko'ring", "Qo'llab ko'ring"],
    },
}

# Content Pillars - 6 rubrika, professional taqsimot
CONTENT_PILLARS = {
    "educational": {
        "weight": 0.30,
        "name": "📚 O'rgatish",
        "description": "Qanday, nima, sabab - actionable bilim",
        "templates": ["Step-by-step guide", "Checklist", "Framework", "Cheat sheet", "Common mistakes"],
        "best_for": ["Monday", "Wednesday"],
    },
    "inspirational": {
        "weight": 0.20,
        "name": "💫 Ilhomlantirish",
        "description": "Real case, success story, transformation",
        "templates": ["Case study", "Before/After", "Journey", "Income report", "Failure lesson"],
        "best_for": ["Wednesday", "Saturday"],
    },
    "actionable": {
        "weight": 0.20,
        "name": "🛠 Amaliy",
        "description": "Darhol qo'llash mumkin vositalar/amallar",
        "templates": ["Tool review", "Template", "Script", "Workflow", "Automation"],
        "best_for": ["Tuesday", "Sunday"],
    },
    "entertainment": {
        "weight": 0.15,
        "name": "🎮 Ko'ngil ochar",
        "description": "Meme, story, poll, quiz - engagement uchun",
        "templates": ["Meme", "Story", "Poll/Quiz", "Challenge", "Prediction"],
        "best_for": ["Friday"],
    },
    "authority": {
        "weight": 0.10,
        "name": "🎓 Ekspertlik",
        "description": "Tahlil, prediction, professional opinion",
        "templates": ["Market analysis", "Trend prediction", "Deep dive", "Opinion", "Comparison"],
        "best_for": ["Saturday"],
    },
    "promotional": {
        "weight": 0.05,
        "name": "📦 Sotish",
        "description": "Kurs, xizmat, mahsulot - faqat PRO/MAX uchun",
        "templates": ["Course launch", "Service offer", "Product demo", "Testimonial", "Limited offer"],
        "best_for": ["Any (limited)"],
    },
}

# Pillar tanlash uchun haftalik jadval
PILLAR_WEEKLY_SCHEDULE = {
    0: "educational",    # Dushanba
    1: "actionable",     # Seshanba
    2: "educational",    # Chorshanba
    3: "inspirational",  # Payshanba
    4: "entertainment",  # Juma
    5: "authority",      # Shanba
    6: "actionable",     # Yakshanba
}

# Viral Mechanics - 5 ta viral mexanizm
VIRAL_MECHANICS = {
    "challenge": {
        "name": "🏆 Challenge",
        "description": "7-30 kunlik call-to-action zanjiri",
        "duration_days": [7, 14, 21, 30],
        "config_schema": {
            "title": "string",
            "daily_task_template": "string",
            "completion_criteria": "string",
            "reward": "string",
            "hashtag": "string",
        },
    },
    "poll_chain": {
        "name": "📊 Poll Chain",
        "description": "5-7 kunlik so'rovnoma zanjiri + yakuniy tahlil",
        "duration_days": [5, 7],
        "config_schema": {
            "topic": "string",
            "daily_questions": "array",
            "final_analysis_prompt": "string",
        },
    },
    "user_content": {
        "name": "👥 User Content",
        "description": "Foydalanuvchi materiallari konkursi",
        "duration_days": [7, 14],
        "config_schema": {
            "topic": "string",
            "submission_format": "string",
            "winner_count": "int",
            "prize": "string",
            "selection_criteria": "string",
        },
    },
    "giveaway": {
        "name": "🎁 Giveaway",
        "description": "Obuna + engagement = sovrin",
        "duration_days": [3, 7],
        "config_schema": {
            "prize": "string",
            "entry_requirements": "array",
            "winner_count": "int",
            "selection_method": "string",
        },
    },
    "series": {
        "name": "📖 Series",
        "description": "Mavzuni 5-10 postga bo'lib ketkazish",
        "duration_days": [5, 7, 10, 14, 30],
        "config_schema": {
            "topic": "string",
            "parts_count": "int",
            "part_titles": "array",
            "cliffhanger_template": "string",
        },
    },
}


def format_card(card: Any) -> str:
    """16 xonali karta raqamini chiroyli ajratib beradi."""
    if not card:
        return ""
    digits = re.sub(r"\D", "", str(card))
    if len(digits) == 16:
        return f"{digits[0:4]} {digits[4:8]} {digits[8:12]} {digits[12:16]}"
    return str(card)


def get_hook_template(niche: str, template_type: str = None) -> str:
    """Niche ga mos hook template qaytaradi."""
    import random
    if template_type and template_type in HOOK_TEMPLATES:
        template = HOOK_TEMPLATES[template_type]
    else:
        template = random.choice(list(HOOK_TEMPLATES.values()))

    params = HOOK_PARAMS.get(niche.lower(), HOOK_PARAMS["universal"])
    # Parametrlarni to'ldirish
    for key, values in params.items():
        placeholder = "{" + key + "}"
        if placeholder in template:
            template = template.replace(placeholder, random.choice(values))
    return template


def get_cta_template(niche: str, template_type: str = None) -> str:
    """Niche ga mos CTA template qaytaradi."""
    import random
    if template_type and template_type in CTA_TEMPLATES:
        template = CTA_TEMPLATES[template_type]
    else:
        template = random.choice(list(CTA_TEMPLATES.values()))

    params = CTA_PARAMS.get(niche.lower(), CTA_PARAMS["universal"])
    for key, values in params.items():
        placeholder = "{" + key + "}"
        if placeholder in template:
            template = template.replace(placeholder, random.choice(values))
    return template


def get_pillar_for_today() -> str:
    """Bugungi kun uchun pillar tanlaydi."""
    from datetime import datetime
    from config import TZ
    day = datetime.now(TZ).weekday()
    return PILLAR_WEEKLY_SCHEDULE.get(day, "educational")


def get_pillar_config(pillar_key: str) -> dict:
    """Pillar konfiguratsiyasini qaytaradi."""
    return CONTENT_PILLARS.get(pillar_key, CONTENT_PILLARS["educational"])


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
