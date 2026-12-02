"""
DATABASE/MODELS.PY - Barcha mavjud jadvallar hamda AutoMedia AI agent tizimi jadvallari.
"""
import logging
from datetime import datetime

from config import (
    TZ,
    DEFAULT_CARD_NUMBER,
    DEFAULT_CARD_OWNER,
    GEMINI_API_KEY,
    GROQ_API_KEY,
    YOUTUBE_API_KEY,
    PEXELS_API_KEY,
)
from database.connection import get_connection

logger = logging.getLogger("automedia.models")


def init_db() -> None:
    """Barcha eski, VOLTA AI (va_) va AutoMedia AI agent jadvallarini xavfsiz ishga tushiradi."""
    con = get_connection()
    con.executescript("""
    -- 1. Foydalanuvchilar
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        username TEXT,
        full_name TEXT,
        plan TEXT,
        expires_at TEXT,
        banned INTEGER DEFAULT 0,
        joined_at TEXT
    );

    -- 2. Ulangan kanallar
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

    -- 3. To'lovlar (qo'lda chek va TolovAPI)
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

    -- 6. Oxirgi chiqarilgan postlar va rasmlar keshi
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

    -- 7. Guruhdagi xabarlar tahlili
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

    -- 9. Obunalar va tarif limitlari
    CREATE TABLE IF NOT EXISTS subscriptions (
        user_id INTEGER PRIMARY KEY,
        plan_name TEXT DEFAULT 'start',
        expires_at TEXT,
        daily_posts_count INTEGER DEFAULT 0,
        last_post_date TEXT,
        created_at TEXT
    );

    -- 10. Sovrinli o'yinlar (orqaga moslik uchun)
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

    -- 11. VOLTA AI Kanal Profillari va Kontent Xotirasi
    CREATE TABLE IF NOT EXISTS va_channel_profiles (
        channel_id INTEGER PRIMARY KEY,
        strategy TEXT DEFAULT '',
        style TEXT DEFAULT '',
        audience TEXT DEFAULT '',
        content_plan TEXT DEFAULT '',
        created_at TEXT,
        updated_at TEXT
    );
    CREATE TABLE IF NOT EXISTS va_content_memory (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        channel_id INTEGER,
        title TEXT,
        topic TEXT,
        content_type TEXT DEFAULT 'post',
        created_at TEXT
    );

    -- ==================== YANGI AUTOMEDIA AI AGENT JADVALLARI ====================
    -- 12. AI Kontent Navbati (Creator -> Quality Controller -> Scheduler -> Publisher)
    CREATE TABLE IF NOT EXISTS ai_content_queue (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        channel_id INTEGER NOT NULL,
        owner_id INTEGER DEFAULT 0,
        post_text TEXT DEFAULT '',
        image_prompt TEXT DEFAULT '',
        youtube_url TEXT DEFAULT '',
        poll_question TEXT DEFAULT '',
        poll_options_json TEXT DEFAULT '[]',
        current_topic TEXT DEFAULT '',
        arc_day INTEGER DEFAULT 1,
        arc_total_days INTEGER DEFAULT 3,
        next_cliffhanger TEXT DEFAULT '',
        action_type TEXT DEFAULT 'post',
        with_image INTEGER DEFAULT 1,
        status TEXT DEFAULT 'draft',
        quality_score INTEGER DEFAULT 0,
        quality_feedback TEXT DEFAULT '',
        publish_at TEXT,
        created_at TEXT,
        updated_at TEXT
    );

    -- 13. AI Quality Controller tekshiruv jurnali
    CREATE TABLE IF NOT EXISTS ai_quality_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        queue_id INTEGER,
        channel_id INTEGER,
        score INTEGER DEFAULT 0,
        passed INTEGER DEFAULT 1,
        feedback TEXT DEFAULT '',
        revised_text TEXT DEFAULT '',
        reviewer_model TEXT DEFAULT '',
        created_at TEXT
    );

    -- 14. AI Agentlar bajarilish loglari
    CREATE TABLE IF NOT EXISTS ai_agent_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        agent_name TEXT,
        channel_id INTEGER DEFAULT 0,
        action TEXT,
        status TEXT DEFAULT 'ok',
        details TEXT DEFAULT '',
        duration_ms INTEGER DEFAULT 0,
        created_at TEXT
    );

    -- 15. Kanal tahlil snapshotlari (AI Analytics)
    CREATE TABLE IF NOT EXISTS channel_analytics_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        channel_id INTEGER,
        subscribers_count INTEGER DEFAULT 0,
        posts_sent INTEGER DEFAULT 0,
        polls_sent INTEGER DEFAULT 0,
        joined INTEGER DEFAULT 0,
        left_count INTEGER DEFAULT 0,
        group_messages INTEGER DEFAULT 0,
        warnings INTEGER DEFAULT 0,
        bans INTEGER DEFAULT 0,
        ai_summary TEXT DEFAULT '',
        snapshot_date TEXT,
        created_at TEXT
    );

    -- 16. Guruh AI moderatsiya qoidalari
    CREATE TABLE IF NOT EXISTS group_moderation_rules (
        group_id INTEGER PRIMARY KEY,
        strictness TEXT DEFAULT 'standard',
        ai_moderation_enabled INTEGER DEFAULT 1,
        whitelist_words TEXT DEFAULT '',
        banned_topics TEXT DEFAULT '',
        custom_instruction TEXT DEFAULT '',
        updated_at TEXT
    );

    -- 17. Comment AI javoblari (takrorlanmaslik va audit uchun)
    CREATE TABLE IF NOT EXISTS ai_comment_replies (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER NOT NULL,
        channel_id INTEGER DEFAULT 0,
        message_id INTEGER NOT NULL,
        user_id INTEGER DEFAULT 0,
        comment_hash TEXT NOT NULL,
        comment_text TEXT DEFAULT '',
        reply_text TEXT DEFAULT '',
        qc_score INTEGER DEFAULT 0,
        status TEXT DEFAULT 'sent',
        created_at TEXT,
        UNIQUE(chat_id, message_id)
    );

    -- 18. Image Creator AI & Quality Controller rasm tekshiruvlari
    CREATE TABLE IF NOT EXISTS ai_image_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        channel_id INTEGER DEFAULT 0,
        image_source TEXT DEFAULT '',
        image_hash TEXT DEFAULT '',
        image_prompt TEXT DEFAULT '',
        byte_size INTEGER DEFAULT 0,
        score INTEGER DEFAULT 0,
        passed INTEGER DEFAULT 0,
        feedback TEXT DEFAULT '',
        created_at TEXT
    );

    -- 19. Foydalanuvchining rejalashtirilgan postlari (Matn, Rasm, Video, Fayl, Audio, Albom)
    CREATE TABLE IF NOT EXISTS scheduled_user_posts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id INTEGER NOT NULL,
        channel_id INTEGER NOT NULL,
        media_type TEXT DEFAULT 'text',
        text_content TEXT DEFAULT '',
        media_items_json TEXT DEFAULT '[]',
        scheduled_at TEXT,
        repeat_rule TEXT DEFAULT 'none',
        status TEXT DEFAULT 'pending',
        retry_count INTEGER DEFAULT 0,
        last_error TEXT DEFAULT '',
        sent_at TEXT DEFAULT '',
        created_at TEXT,
        updated_at TEXT
    );
    """)

    # Indekslar
    try:
        con.execute("CREATE INDEX IF NOT EXISTS idx_recent_posts_channel ON recent_posts(channel_id, created_at DESC);")
        con.execute("CREATE INDEX IF NOT EXISTS idx_recent_images ON recent_images(channel_id, created_at DESC);")
        con.execute("CREATE INDEX IF NOT EXISTS idx_va_memory_channel ON va_content_memory(channel_id, id DESC);")
        con.execute("CREATE INDEX IF NOT EXISTS idx_ai_queue_status_pub ON ai_content_queue(status, publish_at);")
        con.execute("CREATE INDEX IF NOT EXISTS idx_ai_queue_channel ON ai_content_queue(channel_id, created_at DESC);")
        con.execute("CREATE INDEX IF NOT EXISTS idx_analytics_channel_date ON channel_analytics_snapshots(channel_id, snapshot_date);")
        con.execute("CREATE INDEX IF NOT EXISTS idx_comment_replies_hash ON ai_comment_replies(chat_id, comment_hash, created_at DESC);")
        con.execute("CREATE INDEX IF NOT EXISTS idx_sched_user_due ON scheduled_user_posts(status, scheduled_at);")
        con.execute("CREATE INDEX IF NOT EXISTS idx_sched_user_owner ON scheduled_user_posts(owner_id, channel_id, status);")
    except Exception as e_idx:
        logger.warning(f"Indeks yaratish xatosi: {e_idx}")

    # Mavjud eski jadvallarga yetishmayotgan ustunlarni qo'shish
    for col, col_type in [
        ("detailed_prompt", "TEXT DEFAULT ''"),
        ("custom_hours", "TEXT DEFAULT ''"),
        ("polls_sent", "INTEGER DEFAULT 0"),
        ("group_messages", "INTEGER DEFAULT 0"),
        ("warnings", "INTEGER DEFAULT 0"),
        ("bans", "INTEGER DEFAULT 0"),
        ("current_topic", "TEXT DEFAULT ''"),
        ("arc_day", "INTEGER DEFAULT 1"),
        ("arc_total_days", "INTEGER DEFAULT 3"),
        ("last_cliffhanger", "TEXT DEFAULT ''"),
        ("username", "TEXT DEFAULT ''"),
        ("photo_file_id", "TEXT DEFAULT ''"),
        ("group_title", "TEXT DEFAULT ''"),
        ("unlinked", "INTEGER DEFAULT 0"),
        ("unlinked_at", "TEXT DEFAULT ''"),
        ("comment_ai_enabled", "INTEGER DEFAULT 1"),
    ]:
        try:
            con.execute(f"ALTER TABLE channels ADD COLUMN {col} {col_type}")
        except Exception:
            pass

    for tbl, col, col_type in [
        ("ai_agent_logs", "run_id", "TEXT DEFAULT ''"),
        ("ai_content_queue", "image_status", "TEXT DEFAULT ''"),
        ("ai_content_queue", "image_score", "INTEGER DEFAULT 0"),
        ("ai_content_queue", "image_hash", "TEXT DEFAULT ''"),
    ]:
        try:
            con.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {col_type}")
        except Exception:
            pass

    for col, col_type in [
        ("external_id", "TEXT DEFAULT ''"),
        ("pay_url", "TEXT DEFAULT ''"),
    ]:
        try:
            con.execute(f"ALTER TABLE payments ADD COLUMN {col} {col_type}")
        except Exception:
            pass

    # Boshlang'ich sozlamalarni .env dan xavfsiz yozish
    if DEFAULT_CARD_NUMBER:
        con.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('card_number', ?)", (DEFAULT_CARD_NUMBER,))
    if DEFAULT_CARD_OWNER:
        con.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('card_owner', ?)", (DEFAULT_CARD_OWNER,))
    if GEMINI_API_KEY:
        con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('gemini_api_key', ?)", (GEMINI_API_KEY,))
    if GROQ_API_KEY:
        con.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('groq_api_key', ?)", (GROQ_API_KEY,))
    if YOUTUBE_API_KEY:
        con.execute(
            "INSERT INTO settings (key, value) VALUES ('youtube_api_key', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE value IS NULL OR value=''",
            (YOUTUBE_API_KEY,),
        )
    if PEXELS_API_KEY:
        con.execute(
            "INSERT INTO settings (key, value) VALUES ('pexels_api_key', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE value IS NULL OR value=''",
            (PEXELS_API_KEY,),
        )

    # Mavjud foydalanuvchilarni subscriptions jadvaliga sinxronlash
    try:
        today_s = datetime.now(TZ).strftime("%Y-%m-%d")
        con.execute(
            """
            INSERT OR IGNORE INTO subscriptions (user_id, plan_name, expires_at, daily_posts_count, last_post_date, created_at)
            SELECT user_id,
                   CASE
                     WHEN plan = 'max' THEN 'max'
                     WHEN plan IN ('standard', 'pro') THEN 'pro'
                     ELSE 'start'
                   END,
                   expires_at,
                   0,
                   ?,
                   COALESCE(joined_at, '')
            FROM users
            """,
            (today_s,),
        )
    except Exception as e_sub:
        logger.warning(f"Obunalar sinxronizatsiya xatosi: {e_sub}")

    con.commit()
