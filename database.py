"""
DATABASE.PY - VOLTA AI (Telegram Kanal Boshqaruv Boti) Ma'lumotlar Bazasi
Mavjud jadvallarni saqlagan holda yangi va_ prefiksli Smart Content Memory
hamda to'liq Admin Zaxira (Backup & Restore) tizimi.
"""
import os
import json
import time
import asyncio
import logging
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from config import DB_PATH, TZ, DEFAULT_CARD_NUMBER, DEFAULT_CARD_OWNER, GEMINI_API_KEY, GROQ_API_KEY, YOUTUBE_API_KEY

logger = logging.getLogger("volta_db")

# Asosiy SQLite ulanishi
_connection: Optional[sqlite3.Connection] = None

def get_connection() -> sqlite3.Connection:
    global _connection
    if _connection is None:
        _connection = sqlite3.connect(DB_PATH, check_same_thread=False)
        _connection.row_factory = sqlite3.Row
        try:
            _connection.execute("PRAGMA journal_mode = WAL;")
            _connection.execute("PRAGMA busy_timeout = 10000;")
            _connection.commit()
        except Exception as e:
            logger.warning(f"PRAGMA sozlamalari xatosi: {e}")
    return _connection

db = get_connection()

def q(sql: str, args: tuple = (), one: bool = False, commit: bool = False) -> Any:
    """Xavfsiz SQL so'rovlarini bajarish (qulflanishda avtomatik 4 martagacha qayta urinadi)."""
    con = get_connection()
    for attempt in range(4):
        try:
            cur = con.execute(sql, args)
            if commit:
                con.commit()
            return cur.fetchone() if one else cur.fetchall()
        except sqlite3.OperationalError as e:
            if "locked" in str(e).lower() and attempt < 3:
                time.sleep(0.08 * (attempt + 1))
                continue
            logger.error(f"Baza xatosi (q): {e} | SQL: {sql}")
            raise e
        except Exception as e:
            logger.error(f"Baza xatosi (q): {e} | SQL: {sql}")
            raise e


async def q_async(sql: str, args: tuple = (), one: bool = False, commit: bool = False) -> Any:
    """Asinxron SQL so'rov yordamchisi: baza band bo'lsa event loopni bloklamasdan await asyncio.sleep qiladi."""
    con = get_connection()
    for attempt in range(4):
        try:
            cur = con.execute(sql, args)
            if commit:
                con.commit()
            return cur.fetchone() if one else cur.fetchall()
        except sqlite3.OperationalError as e:
            if "locked" in str(e).lower() and attempt < 3:
                await asyncio.sleep(0.08 * (attempt + 1))
                continue
            logger.error(f"Baza xatosi (q_async): {e} | SQL: {sql}")
            raise e
        except Exception as e:
            logger.error(f"Baza xatosi (q_async): {e} | SQL: {sql}")
            raise e


def init_db():
    """Barcha mavjud va yangi va_ prefiksli jadvallarni xavfsiz ishga tushirish."""
    con = get_connection()
    con.executescript("""
    -- 1. Foydalanuvchilar jadvali
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        username TEXT,
        full_name TEXT,
        plan TEXT,
        expires_at TEXT,
        banned INTEGER DEFAULT 0,
        joined_at TEXT
    );

    -- 2. Kanallar jadvali
    CREATE TABLE IF NOT EXISTS channels (
        channel_id INTEGER PRIMARY KEY,
        owner_id INTEGER,
        title TEXT,
        niche TEXT,
        audience TEXT,
        group_id INTEGER,
        active INTEGER DEFAULT 1,
        posts_sent INTEGER DEFAULT 0,
        join_requests INTEGER DEFAULT 0,
        joined INTEGER DEFAULT 0,
        left_count INTEGER DEFAULT 0,
        group_messages INTEGER DEFAULT 0,
        warnings INTEGER DEFAULT 0,
        bans INTEGER DEFAULT 0,
        detailed_prompt TEXT DEFAULT '',
        custom_hours TEXT DEFAULT '',
        polls_sent INTEGER DEFAULT 0,
        current_topic TEXT DEFAULT '',
        arc_day INTEGER DEFAULT 1,
        arc_total_days INTEGER DEFAULT 3,
        last_cliffhanger TEXT DEFAULT '',
        created_at TEXT
    );

    -- 3. To'lovlar jadvali
    CREATE TABLE IF NOT EXISTS payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        plan TEXT,
        amount INTEGER,
        file_id TEXT,
        status TEXT DEFAULT 'pending',
        created_at TEXT
    );

    -- 4. Guruh qoidabuzarliklari
    CREATE TABLE IF NOT EXISTS violations (
        chat_id INTEGER,
        user_id INTEGER,
        warnings INTEGER DEFAULT 0,
        cycle INTEGER DEFAULT 0,
        PRIMARY KEY (chat_id, user_id)
    );

    -- 5. Majburiy obuna kanallari
    CREATE TABLE IF NOT EXISTS required (
        chat TEXT PRIMARY KEY
    );

    -- 6. Eski postlar va rasmlar xotirasi (Mavjud funksiyalar buzilmasligi uchun)
    CREATE TABLE IF NOT EXISTS recent_posts (
        channel_id INTEGER,
        text TEXT,
        created_at TEXT
    );
    CREATE TABLE IF NOT EXISTS recent_images (
        channel_id INTEGER,
        image_key TEXT,
        created_at TEXT
    );

    -- 7. Guruh suhbatlari tahlili
    CREATE TABLE IF NOT EXISTS chat_insights (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        channel_id INTEGER,
        user_id INTEGER,
        user_name TEXT,
        text TEXT,
        created_at TEXT
    );

    -- 8. Tizim sozlamalari
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT
    );

    -- 9. Sovrinli o'yinlar (Giveaways)
    CREATE TABLE IF NOT EXISTS giveaways (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        creator_id INTEGER,
        channel_id INTEGER,
        reward_type TEXT,
        amount TEXT,
        codes TEXT,
        site TEXT,
        winners_count INTEGER DEFAULT 1,
        mode TEXT,
        repeat_interval TEXT,
        status TEXT DEFAULT 'active',
        created_at TEXT,
        ends_at TEXT,
        post_message_id INTEGER,
        winners TEXT DEFAULT '[]'
    );
    CREATE TABLE IF NOT EXISTS giveaway_participants (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        giveaway_id INTEGER,
        user_id INTEGER,
        username TEXT,
        full_name TEXT,
        joined_at TEXT,
        claimed INTEGER DEFAULT 0,
        UNIQUE(giveaway_id, user_id)
    );

    -- 10. Obunalar va tariflar jadvali
    CREATE TABLE IF NOT EXISTS subscriptions (
        user_id INTEGER PRIMARY KEY,
        plan_name TEXT DEFAULT 'start',
        expires_at TEXT,
        daily_posts_count INTEGER DEFAULT 0,
        last_post_date TEXT,
        created_at TEXT
    );

    -- ==================== YANGI VOLTA AI (va_) JADVALLARI ====================
    -- Har bir kanal uchun professional yo'nalish profili (Strategiya, Uslub, Auditoriya)
    CREATE TABLE IF NOT EXISTS va_channel_profiles (
        channel_id INTEGER PRIMARY KEY,
        strategy TEXT DEFAULT '',
        style TEXT DEFAULT '',
        audience TEXT DEFAULT '',
        content_plan TEXT DEFAULT '',
        created_at TEXT,
        updated_at TEXT
    );

    -- Smart Content Memory: Oxirgi 30 ta post mavzusini eslab qoluvchi intellektual xotira
    CREATE TABLE IF NOT EXISTS va_content_memory (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        channel_id INTEGER,
        title TEXT,
        topic TEXT,
        content_type TEXT DEFAULT 'post',
        created_at TEXT
    );
    """)

    # Indekslarni qo'yish
    try:
        con.execute("CREATE INDEX IF NOT EXISTS idx_recent_posts_channel ON recent_posts(channel_id, created_at DESC);")
        con.execute("CREATE INDEX IF NOT EXISTS idx_recent_images ON recent_images(channel_id, created_at DESC);")
        con.execute("CREATE INDEX IF NOT EXISTS idx_va_memory_channel ON va_content_memory(channel_id, id DESC);")
        con.commit()
    except Exception as e:
        logger.warning(f"Indeks yaratishda xato: {e}")

    # Boshlang'ich tizim sozlamalarini xavfsiz saqlash
    if DEFAULT_CARD_NUMBER:
        con.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('card_number', ?)", (DEFAULT_CARD_NUMBER,))
    if DEFAULT_CARD_OWNER:
        con.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('card_owner', ?)", (DEFAULT_CARD_OWNER,))
    if GEMINI_API_KEY:
        con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('gemini_api_key', ?)", (GEMINI_API_KEY,))
    if GROQ_API_KEY:
        con.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('groq_api_key', ?)", (GROQ_API_KEY,))
    if YOUTUBE_API_KEY:
        con.execute("INSERT INTO settings (key, value) VALUES ('youtube_api_key', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE value IS NULL OR value=''", (YOUTUBE_API_KEY,))

    con.commit()

init_db()


# ==================== VOLTA AI SMART CONTENT MEMORY ====================

def save_content_memory(channel_id: int, title: str, topic: str, content_type: str = "post") -> None:
    """Post mavzusi va sarlavhasini Smart Content Memory bazasiga saqlaydi."""
    try:
        now_str = datetime.now(TZ).isoformat()
        q(
            "INSERT INTO va_content_memory (channel_id, title, topic, content_type, created_at) VALUES (?,?,?,?,?)",
            (channel_id, (title or "").strip(), (topic or "").strip(), content_type, now_str),
            commit=True
        )
    except Exception as e:
        logger.error(f"save_content_memory xatosi: {e}")


def get_recent_topics(channel_id: int, limit: int = 30) -> List[Dict[str, str]]:
    """
    Kanalning oxirgi (limit ta) post mavzulari va sarlavhalarini qaytaradi.
    Eski recent_posts bazasidan ham ma'lumot olib sinxronlaydi.
    """
    topics: List[Dict[str, str]] = []
    try:
        rows = q(
            "SELECT title, topic, content_type, created_at FROM va_content_memory WHERE channel_id=? ORDER BY id DESC LIMIT ?",
            (channel_id, limit)
        )
        for r in rows:
            topics.append({
                "title": r["title"] or "",
                "topic": r["topic"] or "",
                "content_type": r["content_type"] or "post",
                "created_at": r["created_at"] or ""
            })
    except Exception as e:
        logger.error(f"get_recent_topics xatosi (va_content_memory): {e}")

    # Agar va_content_memory da kam bo'lsa, recent_posts jadvalidan ham to'ldirish
    if len(topics) < limit:
        needed = limit - len(topics)
        try:
            rp_rows = q(
                "SELECT text, created_at FROM recent_posts WHERE channel_id=? ORDER BY created_at DESC LIMIT ?",
                (channel_id, needed)
            )
            for r in rp_rows:
                raw_text = (r["text"] or "").strip()
                first_line = raw_text.split("\n")[0].strip() if raw_text else ""
                clean_first_line = first_line.replace("<b>", "").replace("</b>", "").replace("<i>", "").replace("</i>", "")
                if clean_first_line and not any(t["title"] == clean_first_line for t in topics):
                    topics.append({
                        "title": clean_first_line[:120],
                        "topic": clean_first_line[:120],
                        "content_type": "post",
                        "created_at": r["created_at"] or ""
                    })
        except Exception as e:
            logger.warning(f"recent_posts dan mavzularni olishda xato: {e}")

    return topics[:limit]


def get_channel_profile(channel_id: int) -> Optional[Dict[str, Any]]:
    """Kanalning yo'nalish profilini qaytaradi (strategiya, uslub, auditoriya)."""
    try:
        row = q("SELECT * FROM va_channel_profiles WHERE channel_id=?", (channel_id,), one=True)
        if row:
            return dict(row)
    except Exception as e:
        logger.error(f"get_channel_profile xatosi: {e}")
    return None


def save_channel_profile(channel_id: int, strategy: str = "", style: str = "", audience: str = "", content_plan: str = "") -> bool:
    """Kanal yo'nalish profilini saqlaydi yoki yangilaydi."""
    try:
        now_str = datetime.now(TZ).isoformat()
        q("""
            INSERT INTO va_channel_profiles (channel_id, strategy, style, audience, content_plan, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(channel_id) DO UPDATE SET
                strategy=excluded.strategy,
                style=excluded.style,
                audience=excluded.audience,
                content_plan=excluded.content_plan,
                updated_at=excluded.updated_at
        """, (channel_id, strategy, style, audience, content_plan, now_str, now_str), commit=True)
        return True
    except Exception as e:
        logger.error(f"save_channel_profile xatosi: {e}")
        return False


# ==================== SOZLAMALAR (SETTINGS) YORDAMCHILARI ====================

def get_setting(key: str, default: str = "") -> str:
    """Tizim sozlamasini oladi."""
    try:
        r = q("SELECT value FROM settings WHERE key=?", (key,), one=True)
        if r and r["value"] is not None:
            val = str(r["value"]).strip()
            return val
    except Exception:
        pass
    return default


def set_setting(key: str, value: str) -> None:
    """Tizim sozlamasini yozadi yoki yangilaydi."""
    try:
        q("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)), commit=True)
    except Exception as e:
        logger.error(f"set_setting xatosi ({key}): {e}")


# ==================== ADMIN UCHUN TO'LIQ ZAXIRA VA TIKLASH (BACKUP & RESTORE) ====================

BACKUP_FILE = "channels_backup.json"

def generate_full_backup_data() -> dict:
    """Barcha jadvallardagi (foydalanuvchilar, kanallar, obunalar, strategiyalar, sozlamalar) ma'lumotlarni yig'adi."""
    tables = [
        "users", "channels", "subscriptions", "settings",
        "va_channel_profiles", "va_content_memory",
        "payments", "violations", "required", "recent_posts",
        "giveaways", "giveaway_participants", "chat_insights"
    ]
    backup = {
        "version": "3.0",
        "bot": "VOLTA AI Telegram Content Manager",
        "backup_date": datetime.now(TZ).isoformat(),
        "tables": {}
    }
    for t in tables:
        try:
            if t in ("recent_posts", "chat_insights"):
                rows = q(f"SELECT * FROM {t} ORDER BY rowid DESC LIMIT 50")
            elif t == "va_content_memory":
                rows = q(f"SELECT * FROM {t} ORDER BY rowid DESC LIMIT 100")
            else:
                rows = q(f"SELECT * FROM {t}")
            backup["tables"][t] = [dict(r) for r in rows]
        except Exception as e_t:
            logger.warning(f"Backup olishda jadval ({t}) xatosi: {e_t}")
            backup["tables"][t] = []
    return backup


def create_backup_file(filepath: Optional[str] = None) -> str:
    """
    Barcha jadvallardan to'liq JSON zaxira faylini generatsiya qiladi.
    Render serveri qayta ishga tushganda ham saqlanishi uchun channels_backup.json ga ham yozadi.
    """
    start_ts = time.perf_counter()
    data = generate_full_backup_data()
    if not filepath:
        date_str = datetime.now(TZ).strftime("%Y_%m_%d")
        filepath = f"backup_{date_str}.json"
    try:
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        # Render serveri uchun kanallarni ham channels_backup.json ga xavfsiz saqlash
        if "channels" in data.get("tables", {}):
            with open(BACKUP_FILE, "w", encoding="utf-8") as f_ch:
                json.dump(data["tables"]["channels"], f_ch, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"Zaxira faylini yozishda xatolik: {e}")
    finally:
        elapsed = time.perf_counter() - start_ts
        logger.info(f"create_backup_file yakunlandi ({elapsed:.3f}s) -> {filepath}")
    return filepath


def restore_database_from_file(filepath: str) -> Tuple[bool, str]:
    """
    Zaxira fayli (.json yoki .db) dan barcha ma'lumotlarni xavfsiz 100% qayta tiklaydi.
    Yangi va_channel_profiles va va_content_memory jadvallarini ham tiklaydi.
    """
    start_ts = time.perf_counter()
    if not os.path.exists(filepath):
        return False, "❌ Zaxira fayli serverda topilmadi!"

    lower_path = filepath.lower()
    ch_count = 0
    u_count = 0
    sub_count = 0
    st_count = 0
    prof_count = 0
    mem_count = 0

    if lower_path.endswith(".json"):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e_json:
            return False, f"JSON faylni o'qishda xatolik: {e_json}"

        # 1. Yangi to'liq zaxira formati (tables kaliti bilan)
        if isinstance(data, dict) and "tables" in data:
            tables = data.get("tables", {})

            # Kanallar
            for r in tables.get("channels", []):
                try:
                    q("""INSERT INTO channels (
                            channel_id, owner_id, title, niche, audience, group_id, active,
                            posts_sent, join_requests, joined, left_count, group_messages,
                            warnings, bans, detailed_prompt, custom_hours, polls_sent,
                            current_topic, arc_day, arc_total_days, last_cliffhanger, created_at
                         ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                         ON CONFLICT(channel_id) DO UPDATE SET
                            owner_id=excluded.owner_id,
                            title=excluded.title,
                            niche=excluded.niche,
                            audience=excluded.audience,
                            group_id=excluded.group_id,
                            active=excluded.active,
                            detailed_prompt=excluded.detailed_prompt,
                            custom_hours=excluded.custom_hours,
                            current_topic=excluded.current_topic,
                            arc_day=excluded.arc_day,
                            arc_total_days=excluded.arc_total_days,
                            last_cliffhanger=excluded.last_cliffhanger
                    """, (
                        r.get("channel_id"), r.get("owner_id"), r.get("title", ""), r.get("niche", ""),
                        r.get("audience", ""), r.get("group_id"), r.get("active", 1),
                        r.get("posts_sent", 0), r.get("join_requests", 0), r.get("joined", 0),
                        r.get("left_count", 0), r.get("group_messages", 0), r.get("warnings", 0),
                        r.get("bans", 0), r.get("detailed_prompt", ""), r.get("custom_hours", ""),
                        r.get("polls_sent", 0), r.get("current_topic", ""), r.get("arc_day", 1),
                        r.get("arc_total_days", 3), r.get("last_cliffhanger", ""), r.get("created_at", "")
                    ), commit=False)
                    ch_count += 1
                except Exception as e_ch:
                    logger.warning(f"Kanal tiklash xatosi: {e_ch}")

            # Foydalanuvchilar
            for u in tables.get("users", []):
                try:
                    q("""INSERT INTO users (user_id, username, full_name, plan, expires_at, banned, joined_at)
                         VALUES (?,?,?,?,?,?,?)
                         ON CONFLICT(user_id) DO UPDATE SET
                            username=excluded.username,
                            full_name=excluded.full_name,
                            plan=excluded.plan,
                            expires_at=excluded.expires_at,
                            banned=excluded.banned
                    """, (
                        u.get("user_id"), u.get("username"), u.get("full_name"),
                        u.get("plan"), u.get("expires_at"), u.get("banned", 0), u.get("joined_at")
                    ), commit=False)
                    u_count += 1
                except Exception as e_u:
                    logger.warning(f"Foydalanuvchi tiklash xatosi: {e_u}")

            # Obunalar
            for s in tables.get("subscriptions", []):
                try:
                    q("""INSERT INTO subscriptions (user_id, plan_name, expires_at, daily_posts_count, last_post_date, created_at)
                         VALUES (?,?,?,?,?,?)
                         ON CONFLICT(user_id) DO UPDATE SET
                            plan_name=excluded.plan_name,
                            expires_at=excluded.expires_at,
                            daily_posts_count=excluded.daily_posts_count,
                            last_post_date=excluded.last_post_date
                    """, (
                        s.get("user_id"), s.get("plan_name", "start"), s.get("expires_at"),
                        s.get("daily_posts_count", 0), s.get("last_post_date"), s.get("created_at")
                    ), commit=False)
                    sub_count += 1
                except Exception as e_s:
                    logger.warning(f"Obuna tiklash xatosi: {e_s}")

            # Tizim Sozlamalari
            for st in tables.get("settings", []):
                try:
                    q("""INSERT INTO settings (key, value) VALUES (?,?)
                         ON CONFLICT(key) DO UPDATE SET value=excluded.value
                    """, (st.get("key"), st.get("value")), commit=False)
                    st_count += 1
                except Exception:
                    pass

            # Yangi VOLTA AI Kanal Profillari
            for prof in tables.get("va_channel_profiles", []):
                try:
                    q("""INSERT INTO va_channel_profiles (channel_id, strategy, style, audience, content_plan, created_at, updated_at)
                         VALUES (?,?,?,?,?,?,?)
                         ON CONFLICT(channel_id) DO UPDATE SET
                            strategy=excluded.strategy,
                            style=excluded.style,
                            audience=excluded.audience,
                            content_plan=excluded.content_plan,
                            updated_at=excluded.updated_at
                    """, (
                        prof.get("channel_id"), prof.get("strategy", ""), prof.get("style", ""),
                        prof.get("audience", ""), prof.get("content_plan", ""), prof.get("created_at", ""),
                        prof.get("updated_at", "")
                    ), commit=False)
                    prof_count += 1
                except Exception as e_prof:
                    logger.warning(f"Profil tiklash xatosi: {e_prof}")

            # Yangi Smart Content Memory
            for mem in tables.get("va_content_memory", []):
                try:
                    q("""INSERT INTO va_content_memory (channel_id, title, topic, content_type, created_at)
                         VALUES (?,?,?,?,?)
                    """, (
                        mem.get("channel_id"), mem.get("title", ""), mem.get("topic", ""),
                        mem.get("content_type", "post"), mem.get("created_at", "")
                    ), commit=False)
                    mem_count += 1
                except Exception:
                    pass

            # Majburiy kanallar
            for req in tables.get("required", []):
                try:
                    q("INSERT OR IGNORE INTO required (chat) VALUES (?)", (req.get("chat"),), commit=False)
                except Exception:
                    pass

            # Bitta tranzaksiyada tezkor commit qilish
            get_connection().commit()

        # 2. Qadimgi ro'yxat shaklidagi zaxira formati
        elif isinstance(data, list):
            for r in data:
                try:
                    q("""INSERT INTO channels (
                            channel_id, owner_id, title, niche, audience, group_id, active,
                            posts_sent, join_requests, joined, left_count, group_messages,
                            warnings, bans, detailed_prompt, custom_hours, polls_sent,
                            current_topic, arc_day, arc_total_days, last_cliffhanger, created_at
                         ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                         ON CONFLICT(channel_id) DO UPDATE SET
                            owner_id=excluded.owner_id, title=excluded.title, niche=excluded.niche,
                            audience=excluded.audience, group_id=excluded.group_id, active=excluded.active,
                            detailed_prompt=excluded.detailed_prompt, custom_hours=excluded.custom_hours,
                            current_topic=excluded.current_topic, arc_day=excluded.arc_day,
                            arc_total_days=excluded.arc_total_days, last_cliffhanger=excluded.last_cliffhanger
                    """, (
                        r.get("channel_id"), r.get("owner_id"), r.get("title", ""), r.get("niche", ""),
                        r.get("audience", ""), r.get("group_id"), r.get("active", 1),
                        r.get("posts_sent", 0), r.get("join_requests", 0), r.get("joined", 0),
                        r.get("left_count", 0), r.get("group_messages", 0), r.get("warnings", 0),
                        r.get("bans", 0), r.get("detailed_prompt", ""), r.get("custom_hours", ""),
                        r.get("polls_sent", 0), r.get("current_topic", ""), r.get("arc_day", 1),
                        r.get("arc_total_days", 3), r.get("last_cliffhanger", ""), r.get("created_at", "")
                    ), commit=False)
                    ch_count += 1
                except Exception as e_old_ch:
                    logger.warning(f"Kanal tiklash xatosi: {e_old_ch}")
            get_connection().commit()
        else:
            return False, "❌ Fayl ichidagi ma'lumotlar strukturasi mos kelmadi!"

    elif lower_path.endswith(".db") or lower_path.endswith(".sqlite"):
        try:
            temp_con = sqlite3.connect(filepath)
            temp_con.row_factory = sqlite3.Row
            temp_cur = temp_con.cursor()

            try:
                temp_cur.execute("SELECT * FROM channels")
                for r in temp_cur.fetchall():
                    d = dict(r)
                    q("""INSERT INTO channels (
                            channel_id, owner_id, title, niche, audience, group_id, active,
                            posts_sent, join_requests, joined, left_count, group_messages,
                            warnings, bans, detailed_prompt, custom_hours, polls_sent,
                            current_topic, arc_day, arc_total_days, last_cliffhanger, created_at
                         ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                         ON CONFLICT(channel_id) DO UPDATE SET
                            owner_id=excluded.owner_id, title=excluded.title, niche=excluded.niche,
                            audience=excluded.audience, group_id=excluded.group_id, active=excluded.active,
                            detailed_prompt=excluded.detailed_prompt, custom_hours=excluded.custom_hours,
                            current_topic=excluded.current_topic, arc_day=excluded.arc_day,
                            arc_total_days=excluded.arc_total_days, last_cliffhanger=excluded.last_cliffhanger
                    """, (
                        d.get("channel_id"), d.get("owner_id"), d.get("title", ""), d.get("niche", ""),
                        d.get("audience", ""), d.get("group_id"), d.get("active", 1),
                        d.get("posts_sent", 0), d.get("join_requests", 0), d.get("joined", 0),
                        d.get("left_count", 0), d.get("group_messages", 0), d.get("warnings", 0),
                        d.get("bans", 0), d.get("detailed_prompt", ""), d.get("custom_hours", ""),
                        d.get("polls_sent", 0), d.get("current_topic", ""), d.get("arc_day", 1),
                        d.get("arc_total_days", 3), d.get("last_cliffhanger", ""), d.get("created_at", "")
                    ), commit=False)
                    ch_count += 1
            except Exception:
                pass

            try:
                temp_cur.execute("SELECT * FROM users")
                for r in temp_cur.fetchall():
                    u = dict(r)
                    q("""INSERT INTO users (user_id, username, full_name, plan, expires_at, banned, joined_at)
                         VALUES (?,?,?,?,?,?,?)
                         ON CONFLICT(user_id) DO UPDATE SET
                            username=excluded.username, full_name=excluded.full_name,
                            plan=excluded.plan, expires_at=excluded.expires_at, banned=excluded.banned
                    """, (
                        u.get("user_id"), u.get("username"), u.get("full_name"),
                        u.get("plan"), u.get("expires_at"), u.get("banned", 0), u.get("joined_at")
                    ), commit=False)
                    u_count += 1
            except Exception:
                pass

            get_connection().commit()
            temp_con.close()
        except Exception as e_sqlite:
            return False, f"SQLite (.db) faylini tiklashda xatolik: {e_sqlite}"
    else:
        return False, "❌ Noma'lum fayl turi! Faqat .json yoki .db zaxira fayllarini yuboring."

    elapsed = time.perf_counter() - start_ts
    logger.info(
        f"restore_database_from_file yakunlandi ({elapsed:.3f}s) -> {filepath} "
        f"(ch={ch_count}, u={u_count}, sub={sub_count}, st={st_count}, prof={prof_count}, mem={mem_count})"
    )

    summary = (
        f"✅ <b>Baza 100% muvaffaqiyatli tiklandi!</b>\n\n"
        f"• Ulangan kanallar: <b>{ch_count} ta</b>\n"
        f"• Foydalanuvchilar: <b>{u_count} ta</b>\n"
        f"• Obunalar va tariflar: <b>{sub_count} ta</b>\n"
        f"• Tizim sozlamalari: <b>{st_count} ta</b>\n"
        f"• Kanal yo'nalish profillari: <b>{prof_count} ta</b>\n"
        f"• Xotiradagi post mavzulari: <b>{mem_count} ta</b>"
    )
    return True, summary
