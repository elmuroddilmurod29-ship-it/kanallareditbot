"""
DATABASE/REPOSITORIES.PY - Foydalanuvchilar, Kanallar, Obunalar, AI Navbat va Tahlil ma'lumotlari CRUD qatlami.
"""
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from config import (
    ADMIN_IDS_SET,
    DEFAULT_CARD_NUMBER,
    DEFAULT_CARD_OWNER,
    GEMINI_API_KEY,
    GROQ_API_KEY,
    PEXELS_API_KEY,
    PLAN_DAYS,
    PLANS,
    PRIMARY_PLAN_KEYS,
    TZ,
    YOUTUBE_API_KEY,
    is_admin,
    now_utc,
    parse_iso_utc,
)
from database.connection import execute_insert_async, q, q_async

logger = logging.getLogger("automedia.repo")


def format_plans_summary() -> str:
    """Tariflar ro'yxatini matn ko'rinishida qaytaradi."""
    lines = []
    for k in PRIMARY_PLAN_KEYS:
        p = PLANS[k]
        if p["price"] == 0:
            price_str = "Mutlaqo Bepul (0 so'm)"
        else:
            price_str = f"{p['price']:,} so'm/oy".replace(",", " ")
        lines.append(
            f"💎 <b>{p['name']}</b> — <code>{price_str}</code>\n"
            f"📌 <i>{p['desc']}</i>"
        )
    return "\n\n".join(lines)


# ==================== SOZLAMALAR VA API KALITLAR ====================

def get_setting(key: str, default: str = "") -> str:
    try:
        r = q("SELECT value FROM settings WHERE key=?", (key,), one=True)
        if r and r["value"] is not None:
            return str(r["value"]).strip()
    except Exception:
        pass
    return default


def set_setting(key: str, value: str) -> None:
    try:
        q(
            "INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
            commit=True,
        )
    except Exception as e:
        logger.error(f"set_setting xatosi ({key}): {e}")


def get_card_info() -> Tuple[str, str]:
    num = get_setting("card_number", "") or DEFAULT_CARD_NUMBER
    owner = get_setting("card_owner", "") or DEFAULT_CARD_OWNER
    return num, owner


def get_gemini_api_key() -> str:
    return get_setting("gemini_api_key", "") or GEMINI_API_KEY


def get_groq_api_key() -> str:
    return get_setting("groq_api_key", "") or GROQ_API_KEY


def get_youtube_api_key() -> str:
    return get_setting("youtube_api_key", "") or YOUTUBE_API_KEY


def get_pexels_api_key() -> str:
    return get_setting("pexels_api_key", "") or PEXELS_API_KEY


# ==================== FOYDALANUVCHILAR VA OBUNALAR ====================

def register_user(u: Any) -> None:
    """Telegram foydalanuvchisini users va subscriptions jadvallariga xavfsiz yozadi."""
    now_s = now_utc().isoformat()
    today_s = datetime.now(TZ).strftime("%Y-%m-%d")
    q(
        """INSERT INTO users (user_id, username, full_name, joined_at) VALUES (?,?,?,?)
           ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, full_name=excluded.full_name""",
        (u.id, u.username, u.full_name, now_s),
        commit=True,
    )
    q(
        """INSERT INTO subscriptions (user_id, plan_name, expires_at, daily_posts_count, last_post_date, created_at)
           VALUES (?,'start',NULL,0,?,?)
           ON CONFLICT(user_id) DO NOTHING""",
        (u.id, today_s, now_s),
        commit=True,
    )


def get_user_subscription(uid: int) -> Dict[str, Any]:
    """Foydalanuvchi obuna ma'lumotlari, muddat tekshiruvi va kunlik hisoblagichni qaytaradi."""
    today_s = datetime.now(TZ).strftime("%Y-%m-%d")
    sub = q("SELECT * FROM subscriptions WHERE user_id=?", (uid,), one=True)
    if not sub:
        u = q("SELECT plan, expires_at FROM users WHERE user_id=?", (uid,), one=True)
        plan_name = "start"
        exp_iso = None
        if u and u["plan"]:
            raw_p = str(u["plan"]).strip().lower()
            if raw_p == "max":
                plan_name = "max"
            elif raw_p in ("pro", "standard"):
                plan_name = "pro"
            exp_iso = u["expires_at"]
        q(
            """INSERT INTO subscriptions (user_id, plan_name, expires_at, daily_posts_count, last_post_date, created_at)
               VALUES (?,?,?,0,?,?)
               ON CONFLICT(user_id) DO NOTHING""",
            (uid, plan_name, exp_iso, today_s, now_utc().isoformat()),
            commit=True,
        )
        sub = q("SELECT * FROM subscriptions WHERE user_id=?", (uid,), one=True)

    plan_name = (sub["plan_name"] if sub and sub["plan_name"] else "start").strip().lower()
    if plan_name not in PLANS:
        plan_name = "start"
    elif plan_name == "basic":
        plan_name = "start"
    elif plan_name == "standard":
        plan_name = "pro"

    expires_at = sub["expires_at"] if sub else None
    daily_count = sub["daily_posts_count"] if sub else 0
    last_date = sub["last_post_date"] if sub else ""

    exp_dt = None
    if expires_at and plan_name != "start":
        exp_dt = parse_iso_utc(expires_at)
        if exp_dt and exp_dt < now_utc():
            plan_name = "start"
            exp_dt = None
            q("UPDATE subscriptions SET plan_name='start', expires_at=NULL WHERE user_id=?", (uid,), commit=True)
            q("UPDATE users SET plan='start', expires_at=NULL WHERE user_id=?", (uid,), commit=True)

    if last_date != today_s:
        daily_count = 0
        q("UPDATE subscriptions SET daily_posts_count=0, last_post_date=? WHERE user_id=?", (today_s, uid), commit=True)

    if is_admin(uid):
        plan_name = "max"
        exp_dt = datetime(2099, 1, 1, tzinfo=timezone.utc)

    return {
        "user_id": uid,
        "plan_name": plan_name,
        "expires_at": exp_dt,
        "daily_posts_count": daily_count,
        "plan_info": PLANS.get(plan_name, PLANS["start"]),
    }


def get_user_plan(uid: int) -> Tuple[str, Optional[datetime]]:
    if is_admin(uid):
        return "max", datetime(2099, 1, 1, tzinfo=timezone.utc)
    sub = get_user_subscription(uid)
    return sub["plan_name"], sub["expires_at"]


def apply_plan(uid: int, plan_key: str, days: int = PLAN_DAYS) -> Optional[datetime]:
    """Foydalanuvchiga tarifni belgilaydi va muddatini uzaytiradi."""
    _, exp = get_user_plan(uid)
    if isinstance(exp, str):
        exp = parse_iso_utc(exp)
    elif exp and isinstance(exp, datetime) and exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)

    if plan_key == "start":
        new_exp = None
    else:
        base = exp if (exp and exp > now_utc()) else now_utc()
        new_exp = base + timedelta(days=days)

    exp_iso = new_exp.isoformat() if new_exp else None
    q("UPDATE users SET plan=?, expires_at=? WHERE user_id=?", (plan_key, exp_iso, uid), commit=True)
    today_s = datetime.now(TZ).strftime("%Y-%m-%d")
    q(
        """INSERT INTO subscriptions (user_id, plan_name, expires_at, daily_posts_count, last_post_date, created_at)
           VALUES (?,?,?,0,?,?)
           ON CONFLICT(user_id) DO UPDATE SET
              plan_name=excluded.plan_name,
              expires_at=excluded.expires_at,
              last_post_date=excluded.last_post_date""",
        (uid, plan_key, exp_iso, today_s, now_utc().isoformat()),
        commit=True,
    )
    return new_exp


def increment_daily_post_count(uid: int) -> None:
    if not uid:
        return
    today_s = datetime.now(TZ).strftime("%Y-%m-%d")
    q(
        """UPDATE subscriptions
           SET daily_posts_count = CASE WHEN last_post_date = ? THEN daily_posts_count + 1 ELSE 1 END,
               last_post_date = ?
           WHERE user_id=?""",
        (today_s, today_s, uid),
        commit=True,
    )


def check_user_limits(uid: int, action_type: str) -> Tuple[bool, str]:
    """Tarif bo'yicha post, so'rovnoma, kanal va guruh limitlarini tekshiradi."""
    if is_admin(uid):
        return True, ""

    sub = get_user_subscription(uid)
    p_info = sub["plan_info"]
    daily_used = sub["daily_posts_count"]
    daily_limit = p_info.get("daily_post_limit", 1)

    if action_type in ("post", "imgpost"):
        if daily_used >= daily_limit:
            return False, (
                f"⚠️ <b>Kunlik post limiti tugadi!</b>\n\n"
                f"Sizning <b>{p_info['name']}</b> tarifingiz bo'yicha kunlik limit: <b>{daily_limit} ta</b> post.\n"
                f"Bugun chiqarilgan: <b>{daily_used} ta</b> post.\n\n"
                f"💡 <i>Ko'proq post chiqarish va Google Search / YouTube trendlaridan foydalanish uchun tarifingizni yangilang:</i>\n\n"
                f"{format_plans_summary()}"
            )

    elif action_type == "poll":
        if not p_info.get("polls", False):
            return False, (
                f"⚠️ <b>So'rovnoma (Poll) funksiyasi cheklangan!</b>\n\n"
                f"Sizning <b>{p_info['name']}</b> tarifingizda so'rovnomalar mavjud emas.\n"
                f"Ushbu funksiya «PRO KANAL» va «MAX MEDIA» tariflarida faol.\n\n"
                f"💡 <i>Tarifingizni yangilash uchun tanlang:</i>\n\n"
                f"{format_plans_summary()}"
            )
        if daily_used >= daily_limit:
            return False, (
                f"⚠️ <b>Kunlik limit tugadi!</b>\n\n"
                f"Sizning <b>{p_info['name']}</b> tarifingiz bo'yicha kunlik limit: <b>{daily_limit} ta</b> xabar/so'rovnoma.\n"
                f"Bugun yuborilgan: <b>{daily_used} ta</b>.\n\n"
                f"💡 <i>Tarifingizni yangilang:</i>\n\n"
                f"{format_plans_summary()}"
            )

    elif action_type == "add_channel":
        ch_count = q("SELECT COUNT(*) c FROM channels WHERE owner_id=? AND COALESCE(unlinked, 0)=0", (uid,), one=True)["c"]
        max_ch = p_info.get("channels", 1)
        if ch_count >= max_ch:
            return False, (
                f"⚠️ <b>Kanal ulash limiti to'ldi!</b>\n\n"
                f"Sizning <b>{p_info['name']}</b> tarifingizda ko'pi bilan <b>{max_ch} ta</b> kanal ulash mumkin.\n"
                f"Sizda hozir ulangan: <b>{ch_count} ta</b> kanal.\n\n"
                f"💡 <i>Ko'proq kanal ulash uchun yuqoriroq tarifga o'ting:</i>\n\n"
                f"{format_plans_summary()}"
            )

    elif action_type == "add_group":
        grp_count = q(
            "SELECT COUNT(DISTINCT group_id) c FROM channels WHERE owner_id=? AND COALESCE(unlinked, 0)=0 AND group_id IS NOT NULL AND group_id != 0",
            (uid,),
            one=True,
        )["c"]
        max_grp = p_info.get("max_groups", 1)
        if grp_count >= max_grp:
            return False, (
                f"⚠️ <b>Guruh nazorati limiti to'ldi!</b>\n\n"
                f"Sizning <b>{p_info['name']}</b> tarifingizda ko'pi bilan <b>{max_grp} ta</b> guruh ulash mumkin.\n"
                f"Sizda hozir ulangan: <b>{grp_count} ta</b> guruh.\n\n"
                f"💡 <i>Cheksiz guruhlarni nazorat qilish uchun «MAX MEDIA» tarifiga o'ting:</i>\n\n"
                f"{format_plans_summary()}"
            )

    return True, ""


# ==================== KANALLAR, PROFILLAR VA SMART XOTIRA ====================

def own_channel(cid: int, uid: int, allow_admin: bool = False) -> Optional[Dict[str, Any]]:
    """Faqat kanal egasiga tegishli ulangan (uzilmagan) kanalni qaytaradi."""
    if allow_admin and is_admin(uid):
        row = q("SELECT * FROM channels WHERE channel_id=? AND COALESCE(unlinked, 0)=0", (cid,), one=True)
    else:
        row = q(
            "SELECT * FROM channels WHERE channel_id=? AND owner_id=? AND COALESCE(unlinked, 0)=0",
            (cid, uid),
            one=True,
        )
    return dict(row) if row else None


async def get_user_channels(uid: int) -> List[Dict[str, Any]]:
    """Foydalanuvchining botga ulagan barcha faol/pauza kanallarini qaytaradi."""
    rows = await q_async(
        "SELECT * FROM channels WHERE owner_id=? AND COALESCE(unlinked, 0)=0 ORDER BY created_at DESC",
        (uid,),
    )
    return [dict(r) for r in rows]


async def unlink_channel_from_bot(cid: int, uid: int, drop_group: bool = False) -> Tuple[bool, int]:
    """
    Kanalni botdan xavfsiz uzadi (Telegram'dagi kanal va guruhning o'zi o'chirilmaydi).
    Faqat shu kanalning navbatdagi vazifalari to'xtatiladi.
    Qaytaradi: (muvaffaqiyat, bekor qilingan navbat vazifalari soni)
    """
    c = own_channel(cid, uid, allow_admin=False)
    if not c:
        return False, 0

    now_s = now_utc().isoformat()
    if drop_group:
        await q_async(
            "UPDATE channels SET active=0, unlinked=1, unlinked_at=?, group_id=NULL, group_title='' WHERE channel_id=? AND owner_id=?",
            (now_s, cid, uid),
            commit=True,
        )
    else:
        await q_async(
            "UPDATE channels SET active=0, unlinked=1, unlinked_at=? WHERE channel_id=? AND owner_id=?",
            (now_s, cid, uid),
            commit=True,
        )

    pending_rows = await q_async(
        "SELECT COUNT(*) c FROM ai_content_queue WHERE channel_id=? AND status IN ('draft','reviewing','approved')",
        (cid,),
        one=True,
    )
    sched_rows = await q_async(
        "SELECT COUNT(*) c FROM scheduled_user_posts WHERE channel_id=? AND status IN ('draft','pending','paused')",
        (cid,),
        one=True,
    )
    cancelled_count = (int(pending_rows["c"]) if pending_rows else 0) + (int(sched_rows["c"]) if sched_rows else 0)
    await q_async(
        "UPDATE ai_content_queue SET status='cancelled', updated_at=? WHERE channel_id=? AND status IN ('draft','reviewing','approved')",
        (now_s, cid),
        commit=True,
    )
    await q_async(
        "UPDATE scheduled_user_posts SET status='cancelled', updated_at=? WHERE channel_id=? AND status IN ('draft','pending','paused')",
        (now_s, cid),
        commit=True,
    )
    return True, cancelled_count


async def unlink_group_from_channel(cid: int, uid: int) -> bool:
    """Kanalga ulangan muhokama guruhini bot sozlamasidan uzadi (guruhning o'zi o'chirilmaydi)."""
    c = own_channel(cid, uid, allow_admin=False)
    if not c:
        return False
    await q_async(
        "UPDATE channels SET group_id=NULL, group_title='' WHERE channel_id=? AND owner_id=?",
        (cid, uid),
        commit=True,
    )
    return True


async def get_channels_by_group(group_id: int) -> List[Dict[str, Any]]:
    """Bir guruhga ulangan barcha faol kanallarni qaytaradi (multi-channel izolyatsiya)."""
    rows = await q_async("SELECT * FROM channels WHERE group_id=? AND active=1 AND COALESCE(unlinked, 0)=0", (group_id,))
    return [dict(r) for r in rows]


def get_channel_profile(channel_id: int) -> Optional[Dict[str, Any]]:
    r = q("SELECT * FROM va_channel_profiles WHERE channel_id=?", (channel_id,), one=True)
    return dict(r) if r else None


def save_channel_profile(
    channel_id: int,
    strategy: str = "",
    style: str = "",
    audience: str = "",
    content_plan: str = "",
) -> bool:
    try:
        now_s = datetime.now(TZ).isoformat()
        q(
            """INSERT INTO va_channel_profiles (channel_id, strategy, style, audience, content_plan, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(channel_id) DO UPDATE SET
                  strategy=excluded.strategy,
                  style=excluded.style,
                  audience=excluded.audience,
                  content_plan=excluded.content_plan,
                  updated_at=excluded.updated_at""",
            (channel_id, strategy, style, audience, content_plan, now_s, now_s),
            commit=True,
        )
        return True
    except Exception as e:
        logger.error(f"save_channel_profile xatosi ({channel_id}): {e}")
        return False


def save_content_memory(channel_id: int, title: str, topic: str, content_type: str = "post") -> None:
    try:
        now_s = datetime.now(TZ).isoformat()
        q(
            "INSERT INTO va_content_memory (channel_id, title, topic, content_type, created_at) VALUES (?,?,?,?,?)",
            (channel_id, (title or "")[:200], (topic or "")[:200], content_type, now_s),
            commit=True,
        )
    except Exception as e:
        logger.error(f"save_content_memory xatosi ({channel_id}): {e}")


def get_recent_topics(channel_id: int, limit: int = 30) -> List[Dict[str, str]]:
    try:
        rows = q(
            "SELECT title, topic, content_type, created_at FROM va_content_memory WHERE channel_id=? ORDER BY id DESC LIMIT ?",
            (channel_id, limit),
        )
        res = [{"title": r["title"] or "", "topic": r["topic"] or ""} for r in rows]
        if not res:
            old_rows = q(
                "SELECT text FROM recent_posts WHERE channel_id=? ORDER BY rowid DESC LIMIT ?",
                (channel_id, limit),
            )
            for r in old_rows:
                first_line = (r["text"] or "").strip().split("\n")[0][:120]
                if first_line:
                    res.append({"title": first_line, "topic": first_line})
        return res
    except Exception as e:
        logger.warning(f"get_recent_topics xatosi ({channel_id}): {e}")
        return []


async def get_recent_chat_insights(channel_id: int, limit: int = 15) -> str:
    rows = await q_async(
        "SELECT user_name, text FROM chat_insights WHERE channel_id=? ORDER BY id DESC LIMIT ?",
        (channel_id, limit),
    )
    if not rows:
        return "Guruhda hali alohida savollar yozilmagan."
    return "\n".join(f"- {r['user_name'] or 'A`zo'}: {r['text']}" for r in rows)


# ==================== AI NAVBAT, SIFAT NAZORATI, LOGLAR VA ANALITIKA ====================

async def enqueue_content(
    channel_id: int,
    owner_id: int,
    payload: Dict[str, Any],
    action_type: str = "post",
    with_image: bool = True,
    status: str = "draft",
    quality_score: int = 0,
    quality_feedback: str = "",
    publish_at: Optional[str] = None,
) -> int:
    now_s = now_utc().isoformat()
    pub_s = publish_at or now_s
    opts_json = json.dumps(payload.get("poll_options") or [], ensure_ascii=False)
    return await execute_insert_async(
        """INSERT INTO ai_content_queue (
               channel_id, owner_id, post_text, image_prompt, youtube_url,
               poll_question, poll_options_json, current_topic, arc_day,
               arc_total_days, next_cliffhanger, action_type, with_image,
               status, quality_score, quality_feedback, publish_at, created_at, updated_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            channel_id,
            owner_id or 0,
            payload.get("post_text", ""),
            payload.get("image_prompt", ""),
            payload.get("youtube_url", ""),
            payload.get("poll_question", ""),
            opts_json,
            payload.get("current_topic", ""),
            int(payload.get("arc_day") or 1),
            int(payload.get("arc_total_days") or 3),
            payload.get("next_cliffhanger", ""),
            action_type,
            1 if with_image else 0,
            status,
            quality_score,
            quality_feedback,
            pub_s,
            now_s,
            now_s,
        ),
    )


async def update_queue_item(
    queue_id: int,
    status: str,
    post_text: Optional[str] = None,
    quality_score: Optional[int] = None,
    quality_feedback: Optional[str] = None,
) -> None:
    now_s = now_utc().isoformat()
    if post_text is not None and quality_score is not None:
        await q_async(
            """UPDATE ai_content_queue
               SET status=?, post_text=?, quality_score=?, quality_feedback=?, updated_at=?
               WHERE id=?""",
            (status, post_text, quality_score, quality_feedback or "", now_s, queue_id),
            commit=True,
        )
    else:
        await q_async(
            "UPDATE ai_content_queue SET status=?, updated_at=? WHERE id=?",
            (status, now_s, queue_id),
            commit=True,
        )


async def get_due_approved_posts(limit: int = 20) -> List[Dict[str, Any]]:
    now_s = now_utc().isoformat()
    rows = await q_async(
        """SELECT * FROM ai_content_queue
           WHERE status='approved' AND publish_at <= ?
           ORDER BY publish_at ASC LIMIT ?""",
        (now_s, limit),
    )
    return [dict(r) for r in rows]


async def has_recent_or_queued_post(channel_id: int, minutes_window: int = 45) -> bool:
    cutoff = (now_utc() - timedelta(minutes=minutes_window)).isoformat()
    q_row = await q_async(
        """SELECT 1 FROM ai_content_queue
           WHERE channel_id=? AND status IN ('draft','reviewing','approved','published') AND created_at >= ?
           LIMIT 1""",
        (channel_id, cutoff),
        one=True,
    )
    if q_row:
        return True
    r_row = await q_async(
        "SELECT created_at FROM recent_posts WHERE channel_id=? ORDER BY created_at DESC LIMIT 1",
        (channel_id,),
        one=True,
    )
    if r_row and r_row["created_at"]:
        last_dt = parse_iso_utc(r_row["created_at"])
        if last_dt and (now_utc() - last_dt).total_seconds() < minutes_window * 60:
            return True
    return False


async def save_quality_review(
    queue_id: int,
    channel_id: int,
    score: int,
    passed: bool,
    feedback: str,
    revised_text: str,
    reviewer_model: str,
) -> None:
    try:
        await q_async(
            """INSERT INTO ai_quality_reviews (
                   queue_id, channel_id, score, passed, feedback, revised_text, reviewer_model, created_at
               ) VALUES (?,?,?,?,?,?,?,?)""",
            (
                queue_id,
                channel_id,
                score,
                1 if passed else 0,
                feedback[:500],
                revised_text[:4000],
                reviewer_model,
                now_utc().isoformat(),
            ),
            commit=True,
        )
    except Exception as e:
        logger.warning(f"save_quality_review xatosi: {e}")


async def log_agent_event(
    agent_name: str,
    channel_id: int,
    action: str,
    status: str = "ok",
    details: str = "",
    duration_ms: int = 0,
    run_id: str = "",
) -> None:
    try:
        await q_async(
            """INSERT INTO ai_agent_logs (agent_name, channel_id, action, status, details, duration_ms, run_id, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                agent_name,
                channel_id or 0,
                action,
                status,
                (details or "")[:500],
                duration_ms,
                run_id[:64],
                now_utc().isoformat(),
            ),
            commit=True,
        )
    except Exception as e:
        logger.warning(f"log_agent_event xatosi: {e}")


async def save_analytics_snapshot(
    channel_id: int,
    subscribers_count: int,
    c: Dict[str, Any],
    ai_summary: str = "",
) -> None:
    today_s = datetime.now(TZ).strftime("%Y-%m-%d")
    await q_async(
        """INSERT INTO channel_analytics_snapshots (
               channel_id, subscribers_count, posts_sent, polls_sent, joined, left_count,
               group_messages, warnings, bans, ai_summary, snapshot_date, created_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            channel_id,
            subscribers_count,
            int(c.get("posts_sent") or 0),
            int(c.get("polls_sent") or 0),
            int(c.get("joined") or 0),
            int(c.get("left_count") or 0),
            int(c.get("group_messages") or 0),
            int(c.get("warnings") or 0),
            int(c.get("bans") or 0),
            ai_summary[:2000],
            today_s,
            now_utc().isoformat(),
        ),
        commit=True,
    )


async def get_latest_analytics(channel_id: int, limit: int = 7) -> List[Dict[str, Any]]:
    rows = await q_async(
        "SELECT * FROM channel_analytics_snapshots WHERE channel_id=? ORDER BY id DESC LIMIT ?",
        (channel_id, limit),
    )
    return [dict(r) for r in rows]


async def get_group_rules(group_id: int) -> Dict[str, Any]:
    row = await q_async("SELECT * FROM group_moderation_rules WHERE group_id=?", (group_id,), one=True)
    if row:
        return dict(row)
    return {
        "group_id": group_id,
        "strictness": "standard",
        "ai_moderation_enabled": 1,
        "whitelist_words": "",
        "banned_topics": "",
        "custom_instruction": "",
    }


# ==================== COMMENT AI & IMAGE QC REPOSITORIES ====================

async def has_replied_to_comment(chat_id: int, message_id: int, comment_hash: str) -> bool:
    """Bir xil xabar ID yoki oxirgi 24 soatdagi bir xil matnli izohga qayta javob berilmasligini tekshiradi."""
    r1 = await q_async(
        "SELECT 1 FROM ai_comment_replies WHERE chat_id=? AND message_id=? LIMIT 1",
        (chat_id, message_id),
        one=True,
    )
    if r1:
        return True
    cutoff = (now_utc() - timedelta(hours=24)).isoformat()
    r2 = await q_async(
        "SELECT 1 FROM ai_comment_replies WHERE chat_id=? AND comment_hash=? AND created_at>=? AND status='sent' LIMIT 1",
        (chat_id, comment_hash, cutoff),
        one=True,
    )
    return bool(r2)


async def save_comment_reply(
    chat_id: int,
    channel_id: int,
    message_id: int,
    user_id: int,
    comment_hash: str,
    comment_text: str,
    reply_text: str,
    qc_score: int = 0,
    status: str = "sent",
) -> None:
    try:
        await q_async(
            """INSERT OR IGNORE INTO ai_comment_replies (
                   chat_id, channel_id, message_id, user_id, comment_hash,
                   comment_text, reply_text, qc_score, status, created_at
               ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                chat_id, channel_id, message_id, user_id, comment_hash,
                (comment_text or "")[:500], (reply_text or "")[:1500],
                qc_score, status, now_utc().isoformat(),
            ),
            commit=True,
        )
    except Exception as e:
        logger.warning(f"save_comment_reply xatosi: {e}")


async def save_image_review(
    channel_id: int,
    image_source: str,
    image_hash: str,
    image_prompt: str,
    byte_size: int,
    score: int,
    passed: bool,
    feedback: str,
) -> None:
    try:
        await q_async(
            """INSERT INTO ai_image_reviews (
                   channel_id, image_source, image_hash, image_prompt,
                   byte_size, score, passed, feedback, created_at
               ) VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                channel_id, image_source[:60], image_hash[:64], (image_prompt or "")[:300],
                byte_size, score, 1 if passed else 0, (feedback or "")[:300], now_utc().isoformat(),
            ),
            commit=True,
        )
    except Exception as e:
        logger.warning(f"save_image_review xatosi: {e}")


# ==================== SCHEDULED USER POSTS REPOSITORIES ====================

async def create_scheduled_user_post(
    owner_id: int,
    channel_id: int,
    media_type: str,
    text_content: str,
    media_items: List[Dict[str, str]],
    scheduled_at_iso: str,
    repeat_rule: str = "none",
    status: str = "pending",
) -> int:
    now_s = now_utc().isoformat()
    return await execute_insert_async(
        """INSERT INTO scheduled_user_posts (
               owner_id, channel_id, media_type, text_content, media_items_json,
               scheduled_at, repeat_rule, status, retry_count, last_error, sent_at, created_at, updated_at
           ) VALUES (?,?,?,?,?,?,?,?,0,'','',?,?)""",
        (
            owner_id,
            channel_id,
            media_type,
            text_content or "",
            json.dumps(media_items or [], ensure_ascii=False),
            scheduled_at_iso,
            repeat_rule or "none",
            status,
            now_s,
            now_s,
        ),
    )


async def get_scheduled_user_posts(
    owner_id: int,
    channel_id: int,
    status_filter: Optional[str] = None,
    limit: int = 25,
) -> List[Dict[str, Any]]:
    if status_filter:
        rows = await q_async(
            """SELECT * FROM scheduled_user_posts
               WHERE owner_id=? AND channel_id=? AND status=?
               ORDER BY scheduled_at ASC, id DESC LIMIT ?""",
            (owner_id, channel_id, status_filter, limit),
        )
    else:
        rows = await q_async(
            """SELECT * FROM scheduled_user_posts
               WHERE owner_id=? AND channel_id=?
               ORDER BY id DESC LIMIT ?""",
            (owner_id, channel_id, limit),
        )
    return [dict(r) for r in rows]


async def get_scheduled_user_post(post_id: int, owner_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    if owner_id is not None:
        row = await q_async(
            "SELECT * FROM scheduled_user_posts WHERE id=? AND owner_id=?",
            (post_id, owner_id),
            one=True,
        )
    else:
        row = await q_async("SELECT * FROM scheduled_user_posts WHERE id=?", (post_id,), one=True)
    return dict(row) if row else None


async def get_due_scheduled_user_posts(limit: int = 20) -> List[Dict[str, Any]]:
    now_s = now_utc().isoformat()
    rows = await q_async(
        """SELECT * FROM scheduled_user_posts
           WHERE status='pending' AND scheduled_at IS NOT NULL AND scheduled_at <= ?
           ORDER BY scheduled_at ASC LIMIT ?""",
        (now_s, limit),
    )
    return [dict(r) for r in rows]


async def claim_scheduled_user_post(post_id: int) -> bool:
    """Bir post 2 marta yuborilmasligi uchun atomik 'sending' blokirovkasi."""
    from database.connection import get_connection
    con = get_connection()
    now_s = now_utc().isoformat()
    cur = con.execute(
        "UPDATE scheduled_user_posts SET status='sending', updated_at=? WHERE id=? AND status='pending'",
        (now_s, post_id),
    )
    con.commit()
    return cur.rowcount == 1


async def update_scheduled_user_post(post_id: int, owner_id: Optional[int] = None, **fields: Any) -> bool:
    if not fields:
        return False
    allowed_cols = {
        "media_type", "text_content", "media_items_json", "scheduled_at",
        "repeat_rule", "status", "retry_count", "last_error", "sent_at",
    }
    sets = []
    args = []
    for k, v in fields.items():
        if k in allowed_cols:
            sets.append(f"{k}=?")
            args.append(v)
    if not sets:
        return False
    sets.append("updated_at=?")
    args.append(now_utc().isoformat())
    if owner_id is not None:
        args.extend([post_id, owner_id])
        await q_async(f"UPDATE scheduled_user_posts SET {', '.join(sets)} WHERE id=? AND owner_id=?", tuple(args), commit=True)
    else:
        args.append(post_id)
        await q_async(f"UPDATE scheduled_user_posts SET {', '.join(sets)} WHERE id=?", tuple(args), commit=True)
    return True
