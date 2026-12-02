"""
SERVICES/BACKUP_SERVICE.PY - Bitta tranzaksiyali Backup & Restore (Admin va Shaxsiy foydalanuvchi zaxirasi).
"""
import json
import logging
import os
import sqlite3
import time
from datetime import datetime
from typing import Tuple

from aiogram import Bot, types

from config import ADMIN_IDS, BACKUP_FILE, PLANS, TZ, now_utc
from database.connection import get_connection, q
from database.repositories import get_user_subscription, is_admin

logger = logging.getLogger("automedia.backup")


def generate_full_backup_data() -> dict:
    """Barcha jadvallardan zaxira ma'lumotlarini yig'adi (log jadvallari oxirgi 50 ta bilan cheklangan)."""
    tables = [
        "users", "channels", "subscriptions", "settings",
        "va_channel_profiles", "va_content_memory",
        "payments", "violations", "required", "recent_posts",
        "giveaways", "giveaway_participants", "chat_insights",
        "group_moderation_rules", "channel_analytics_snapshots",
        "scheduled_user_posts",
    ]
    backup = {
        "version": "3.1",
        "bot": "AutoMedia (VOLTA AI)",
        "backup_date": datetime.now(TZ).isoformat(),
        "tables": {},
    }
    for t in tables:
        try:
            if t in ("recent_posts", "chat_insights", "channel_analytics_snapshots"):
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


def create_backup_file(filepath: str = "") -> str:
    """To'liq JSON zaxira faylini yaratadi va channels_backup.json ni ham yangilaydi."""
    start_ts = time.perf_counter()
    data = generate_full_backup_data()
    if not filepath:
        date_str = datetime.now(TZ).strftime("%Y_%m_%d")
        filepath = f"backup_{date_str}.json"
    try:
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        if "channels" in data.get("tables", {}):
            with open(BACKUP_FILE, "w", encoding="utf-8") as f_ch:
                json.dump(data["tables"]["channels"], f_ch, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"Zaxira faylini yozishda xatolik: {e}")
    finally:
        elapsed = time.perf_counter() - start_ts
        logger.info(f"create_backup_file yakunlandi ({elapsed:.3f}s) -> {filepath}")
    return filepath


def auto_backup_channels() -> None:
    create_backup_file()


def _upsert_channel_row(r: dict) -> None:
    q(
        """INSERT INTO channels (
                channel_id, owner_id, title, niche, audience, group_id, group_title, active,
                posts_sent, join_requests, joined, left_count, group_messages,
                warnings, bans, detailed_prompt, custom_hours, polls_sent,
                current_topic, arc_day, arc_total_days, last_cliffhanger,
                username, photo_file_id, unlinked, unlinked_at, created_at
             ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
             ON CONFLICT(channel_id) DO UPDATE SET
                owner_id=excluded.owner_id,
                title=excluded.title,
                niche=excluded.niche,
                audience=excluded.audience,
                group_id=excluded.group_id,
                group_title=excluded.group_title,
                active=excluded.active,
                detailed_prompt=excluded.detailed_prompt,
                custom_hours=excluded.custom_hours,
                current_topic=excluded.current_topic,
                arc_day=excluded.arc_day,
                arc_total_days=excluded.arc_total_days,
                last_cliffhanger=excluded.last_cliffhanger,
                username=excluded.username,
                photo_file_id=excluded.photo_file_id,
                unlinked=excluded.unlinked,
                unlinked_at=excluded.unlinked_at""",
        (
            r.get("channel_id"), r.get("owner_id"), r.get("title", ""), r.get("niche", ""),
            r.get("audience", ""), r.get("group_id"), r.get("group_title", ""), r.get("active", 1),
            r.get("posts_sent", 0), r.get("join_requests", 0), r.get("joined", 0),
            r.get("left_count", 0), r.get("group_messages", 0), r.get("warnings", 0),
            r.get("bans", 0), r.get("detailed_prompt", ""), r.get("custom_hours", ""),
            r.get("polls_sent", 0), r.get("current_topic", ""), r.get("arc_day", 1),
            r.get("arc_total_days", 3), r.get("last_cliffhanger", ""),
            r.get("username", ""), r.get("photo_file_id", ""),
            r.get("unlinked", 0), r.get("unlinked_at", ""), r.get("created_at", ""),
        ),
        commit=False,
    )


def restore_database_from_file(filepath: str) -> Tuple[bool, str]:
    """Zaxira fayli (.json yoki .db) dan barcha ma'lumotlarni bitta tranzaksiya ichida tiklaydi."""
    start_ts = time.perf_counter()
    if not os.path.exists(filepath):
        return False, "Fayl topilmadi!"

    con = get_connection()
    lower_path = filepath.lower()
    ch_count = u_count = sub_count = st_count = 0

    if lower_path.endswith(".json"):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e_json:
            return False, f"JSON faylni o'qishda xatolik: {e_json}"

        if isinstance(data, dict) and "tables" in data:
            tables = data.get("tables", {})
            try:
                for r in tables.get("channels", []):
                    try:
                        _upsert_channel_row(r)
                        ch_count += 1
                    except Exception as e_ch:
                        logger.warning(f"Kanal tiklash xatosi: {e_ch}")

                for u in tables.get("users", []):
                    try:
                        q(
                            """INSERT INTO users (user_id, username, full_name, plan, expires_at, banned, joined_at)
                               VALUES (?,?,?,?,?,?,?)
                               ON CONFLICT(user_id) DO UPDATE SET
                                  username=excluded.username, full_name=excluded.full_name,
                                  plan=excluded.plan, expires_at=excluded.expires_at, banned=excluded.banned""",
                            (
                                u.get("user_id"), u.get("username"), u.get("full_name"),
                                u.get("plan"), u.get("expires_at"), u.get("banned", 0), u.get("joined_at"),
                            ),
                            commit=False,
                        )
                        u_count += 1
                    except Exception as e_u:
                        logger.warning(f"Foydalanuvchi tiklash xatosi: {e_u}")

                for s in tables.get("subscriptions", []):
                    try:
                        q(
                            """INSERT INTO subscriptions (user_id, plan_name, expires_at, daily_posts_count, last_post_date, created_at)
                               VALUES (?,?,?,?,?,?)
                               ON CONFLICT(user_id) DO UPDATE SET
                                  plan_name=excluded.plan_name, expires_at=excluded.expires_at,
                                  daily_posts_count=excluded.daily_posts_count, last_post_date=excluded.last_post_date""",
                            (
                                s.get("user_id"), s.get("plan_name", "start"), s.get("expires_at"),
                                s.get("daily_posts_count", 0), s.get("last_post_date"), s.get("created_at"),
                            ),
                            commit=False,
                        )
                        sub_count += 1
                    except Exception as e_s:
                        logger.warning(f"Obuna tiklash xatosi: {e_s}")

                for prof in tables.get("va_channel_profiles", []):
                    try:
                        q(
                            """INSERT INTO va_channel_profiles (channel_id, strategy, style, audience, content_plan, created_at, updated_at)
                               VALUES (?,?,?,?,?,?,?)
                               ON CONFLICT(channel_id) DO UPDATE SET
                                  strategy=excluded.strategy, style=excluded.style, audience=excluded.audience,
                                  content_plan=excluded.content_plan, updated_at=excluded.updated_at""",
                            (
                                prof.get("channel_id"), prof.get("strategy", ""), prof.get("style", ""),
                                prof.get("audience", ""), prof.get("content_plan", ""),
                                prof.get("created_at", ""), prof.get("updated_at", ""),
                            ),
                            commit=False,
                        )
                    except Exception:
                        pass

                for mem in tables.get("va_content_memory", []):
                    try:
                        q(
                            "INSERT INTO va_content_memory (channel_id, title, topic, content_type, created_at) VALUES (?,?,?,?,?)",
                            (
                                mem.get("channel_id"), mem.get("title", ""), mem.get("topic", ""),
                                mem.get("content_type", "post"), mem.get("created_at", ""),
                            ),
                            commit=False,
                        )
                    except Exception:
                        pass

                for st in tables.get("settings", []):
                    try:
                        q(
                            "INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                            (st.get("key"), st.get("value")),
                            commit=False,
                        )
                        st_count += 1
                    except Exception:
                        pass

                for req in tables.get("required", []):
                    try:
                        q("INSERT OR IGNORE INTO required (chat) VALUES (?)", (req.get("chat"),), commit=False)
                    except Exception:
                        pass

                for rule in tables.get("group_moderation_rules", []):
                    try:
                        q(
                            """INSERT INTO group_moderation_rules (
                                   group_id, strictness, ai_moderation_enabled, whitelist_words, banned_topics, custom_instruction, updated_at
                               ) VALUES (?,?,?,?,?,?,?)
                               ON CONFLICT(group_id) DO UPDATE SET
                                  strictness=excluded.strictness,
                                  ai_moderation_enabled=excluded.ai_moderation_enabled,
                                  whitelist_words=excluded.whitelist_words,
                                  banned_topics=excluded.banned_topics,
                                  custom_instruction=excluded.custom_instruction,
                                  updated_at=excluded.updated_at""",
                            (
                                rule.get("group_id"), rule.get("strictness", "standard"),
                                rule.get("ai_moderation_enabled", 1), rule.get("whitelist_words", ""),
                                rule.get("banned_topics", ""), rule.get("custom_instruction", ""),
                                rule.get("updated_at", ""),
                            ),
                            commit=False,
                        )
                    except Exception:
                        pass

                for sp in tables.get("scheduled_user_posts", []):
                    try:
                        q(
                            """INSERT INTO scheduled_user_posts (
                                   id, owner_id, channel_id, media_type, text_content, media_items_json,
                                   scheduled_at, repeat_rule, status, retry_count, last_error, sent_at, created_at, updated_at
                               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                               ON CONFLICT(id) DO UPDATE SET
                                   scheduled_at=excluded.scheduled_at,
                                   repeat_rule=excluded.repeat_rule,
                                   status=excluded.status,
                                   updated_at=excluded.updated_at""",
                            (
                                sp.get("id"), sp.get("owner_id"), sp.get("channel_id"),
                                sp.get("media_type", "text"), sp.get("text_content", ""),
                                sp.get("media_items_json", "[]"), sp.get("scheduled_at"),
                                sp.get("repeat_rule", "none"), sp.get("status", "pending"),
                                sp.get("retry_count", 0), sp.get("last_error", ""),
                                sp.get("sent_at", ""), sp.get("created_at", ""), sp.get("updated_at", ""),
                            ),
                            commit=False,
                        )
                    except Exception:
                        pass

                con.commit()
            except Exception as e_tx:
                con.rollback()
                return False, f"JSON zaxirani tranzaksiyada saqlashda xatolik: {e_tx}"

        elif isinstance(data, list):
            try:
                for r in data:
                    try:
                        _upsert_channel_row(r)
                        ch_count += 1
                    except Exception as e_old_ch:
                        logger.warning(f"Kanal tiklash xatosi: {e_old_ch}")
                con.commit()
            except Exception as e_tx_list:
                con.rollback()
                return False, f"Ro'yxat zaxirani saqlashda xatolik: {e_tx_list}"
        else:
            return False, "Fayl ichidagi ma'lumotlar strukturasi mos emas!"

    elif lower_path.endswith(".db") or lower_path.endswith(".sqlite"):
        temp_con = None
        try:
            temp_con = sqlite3.connect(filepath)
            temp_con.row_factory = sqlite3.Row
            temp_cur = temp_con.cursor()

            for tbl_name, handler_fn in [
                ("channels", lambda d: _upsert_channel_row(d)),
            ]:
                try:
                    temp_cur.execute(f"SELECT * FROM {tbl_name}")
                    for r in temp_cur.fetchall():
                        handler_fn(dict(r))
                        ch_count += 1
                except Exception as e_db_ch:
                    logger.warning(f"SQLite kanallarni tiklash xatosi: {e_db_ch}")

            try:
                temp_cur.execute("SELECT * FROM users")
                for r in temp_cur.fetchall():
                    u = dict(r)
                    q(
                        """INSERT INTO users (user_id, username, full_name, plan, expires_at, banned, joined_at)
                           VALUES (?,?,?,?,?,?,?)
                           ON CONFLICT(user_id) DO UPDATE SET
                              username=excluded.username, full_name=excluded.full_name,
                              plan=excluded.plan, expires_at=excluded.expires_at, banned=excluded.banned""",
                        (
                            u.get("user_id"), u.get("username"), u.get("full_name"),
                            u.get("plan"), u.get("expires_at"), u.get("banned", 0), u.get("joined_at"),
                        ),
                        commit=False,
                    )
                    u_count += 1
            except Exception:
                pass

            try:
                temp_cur.execute("SELECT * FROM subscriptions")
                for r in temp_cur.fetchall():
                    s = dict(r)
                    q(
                        """INSERT INTO subscriptions (user_id, plan_name, expires_at, daily_posts_count, last_post_date, created_at)
                           VALUES (?,?,?,?,?,?)
                           ON CONFLICT(user_id) DO UPDATE SET
                              plan_name=excluded.plan_name, expires_at=excluded.expires_at,
                              daily_posts_count=excluded.daily_posts_count, last_post_date=excluded.last_post_date""",
                        (
                            s.get("user_id"), s.get("plan_name", "start"), s.get("expires_at"),
                            s.get("daily_posts_count", 0), s.get("last_post_date"), s.get("created_at"),
                        ),
                        commit=False,
                    )
                    sub_count += 1
            except Exception:
                pass

            try:
                temp_cur.execute("SELECT * FROM settings")
                for r in temp_cur.fetchall():
                    st = dict(r)
                    q(
                        "INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (st.get("key"), st.get("value")),
                        commit=False,
                    )
                    st_count += 1
            except Exception:
                pass

            con.commit()
        except Exception as e_sqlite:
            con.rollback()
            return False, f"SQLite (.db) faylini tiklashda xatolik: {e_sqlite}"
        finally:
            if temp_con is not None:
                try:
                    temp_con.close()
                except Exception:
                    pass
    else:
        return False, "Noma'lum fayl turi! Faqat .json yoki .db zaxira fayllarini yuboring."

    elapsed = time.perf_counter() - start_ts
    logger.info(
        f"restore_database_from_file yakunlandi ({elapsed:.3f}s) -> {filepath} "
        f"(ch={ch_count}, u={u_count}, sub={sub_count}, st={st_count})"
    )

    summary = (
        f"• Ulangan kanallar: <b>{ch_count} ta</b>\n"
        f"• Foydalanuvchilar: <b>{u_count} ta</b>\n"
        f"• Obunalar va tariflar: <b>{sub_count} ta</b>\n"
        f"• Tizim sozlamalari: <b>{st_count} ta</b>"
    )
    return True, summary


def auto_restore_channels() -> int:
    if not os.path.exists(BACKUP_FILE):
        return 0
    ok, _ = restore_database_from_file(BACKUP_FILE)
    return q("SELECT COUNT(*) as c FROM channels", one=True)["c"] if ok else 0


async def nightly_auto_backup(bot: Bot) -> None:
    """Har kecha soat 00:00 da adminlarga avtomatik backup yuboruvchi vazifa."""
    try:
        filepath = create_backup_file()
        if not os.path.exists(filepath):
            return
        filename = os.path.basename(filepath)
        doc = types.FSInputFile(filepath, filename=filename)
        caption = (
            f"🌙 <b>TUNGI AVTOMATIK ZAXIRA (NIGHTLY BACKUP)</b>\n\n"
            f"📅 <b>Sana:</b> <code>{datetime.now(TZ).strftime('%d.%m.%Y %H:%M:%S')}</code>\n"
            f"📁 <b>Fayl:</b> <code>{filename}</code>\n"
            f"📦 Barcha jadvallar xavfsiz saqlandi."
        )
        for admin_id in ADMIN_IDS:
            try:
                await bot.send_document(admin_id, document=doc, caption=caption)
            except Exception as e_send:
                logger.warning(f"Admin ({admin_id}) ga tungi avto-backup yuborib bo'lmadi: {e_send}")
    except Exception as e:
        logger.error(f"Tungi avto-backup xatosi: {e}")


def create_user_backup(uid: int) -> Tuple[str, bytes]:
    ch_rows = q("SELECT * FROM channels WHERE owner_id=? AND COALESCE(unlinked, 0)=0", (uid,))
    channels_data = []
    for c in ch_rows:
        c = dict(c)
        channels_data.append({
            "channel_id": c["channel_id"],
            "title": c["title"],
            "niche": c["niche"],
            "audience": c["audience"],
            "group_id": c["group_id"],
            "active": c["active"],
            "detailed_prompt": c.get("detailed_prompt", ""),
            "custom_hours": c.get("custom_hours", ""),
            "current_topic": c.get("current_topic", ""),
            "arc_day": c.get("arc_day", 1),
            "arc_total_days": c.get("arc_total_days", 3),
            "last_cliffhanger": c.get("last_cliffhanger", ""),
        })

    payload = {
        "version": "1.0",
        "backup_type": "user_personal_backup",
        "user_id": uid,
        "created_at": now_utc().isoformat(),
        "channels_count": len(channels_data),
        "channels": channels_data,
    }
    filename = f"user_backup_{uid}_{datetime.now(TZ).strftime('%Y%m%d_%H%M%S')}.json"
    content_bytes = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    return filename, content_bytes


def restore_user_backup(uid: int, json_data: dict) -> Tuple[bool, str]:
    if not isinstance(json_data, dict):
        return False, "❌ Fayl formati noto'g'ri (JSON obyekt emas)."

    file_uid = json_data.get("user_id")
    if not file_uid or int(file_uid) != uid:
        return False, "⛔ <b>Xavfsizlik xatosi:</b> Ushbu zaxira fayli boshqa foydalanuvchiga tegishli!"

    channels = json_data.get("channels", [])
    if not isinstance(channels, list):
        return False, "❌ Kanallar ro'yxati topilmadi."

    get_user_subscription(uid)
    con = get_connection()
    start_ts = time.perf_counter()
    restored_count = 0
    try:
        for ch in channels:
            cid = ch.get("channel_id")
            if not cid:
                continue
            existing = q("SELECT owner_id FROM channels WHERE channel_id=?", (cid,), one=True)
            if existing and existing["owner_id"] != uid and not is_admin(uid):
                continue

            q(
                """INSERT INTO channels (
                       channel_id, owner_id, title, niche, audience, group_id, active,
                       detailed_prompt, custom_hours, current_topic, arc_day, arc_total_days, last_cliffhanger,
                       unlinked, unlinked_at, created_at
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0,'',?)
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
                       last_cliffhanger=excluded.last_cliffhanger,
                       unlinked=0,
                       unlinked_at=''""",
                (
                    cid, uid, ch.get("title", "Kanal"), ch.get("niche", "Umumiy"),
                    ch.get("audience", "Barcha"), ch.get("group_id"), ch.get("active", 1),
                    ch.get("detailed_prompt", ""), ch.get("custom_hours", ""),
                    ch.get("current_topic", ""), ch.get("arc_day", 1),
                    ch.get("arc_total_days", 3), ch.get("last_cliffhanger", ""),
                    now_utc().isoformat(),
                ),
                commit=False,
            )
            restored_count += 1

        con.commit()
    except Exception as e_user_tx:
        con.rollback()
        return False, f"❌ Shaxsiy zaxirani tiklashda xatolik: {e_user_tx}"

    elapsed = time.perf_counter() - start_ts
    logger.info(f"restore_user_backup yakunlandi ({elapsed:.3f}s) -> uid={uid}, count={restored_count}")
    auto_backup_channels()
    return True, f"✅ <b>Shaxsiy zaxirangiz muvaffaqiyatli tiklandi!</b>\n\nTiklandi: <b>{restored_count} ta</b> kanal."
