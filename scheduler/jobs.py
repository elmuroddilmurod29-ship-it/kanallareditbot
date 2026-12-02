"""
SCHEDULER/JOBS.PY - Barqaror, DB-navbatga asoslangan AI Scheduler.
Server qayta yonganda ham rejalashtirilgan postlar yo'qolmaydi (ai_content_queue).
"""
import asyncio
import html
import json
import logging
import random
from datetime import datetime, timedelta

from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from agents.analytics_agent import collect_channel_snapshot
from agents.content_creator import generate_niche_adaptive_post_and_poll
from agents.quality_controller import generate_and_verify_post
from config import PLANS, TZ, fmt_dt, now_utc, parse_iso_utc
from database.connection import q_async
from database.repositories import (
    get_due_approved_posts,
    get_due_scheduled_user_posts,
    get_user_subscription,
    has_recent_or_queued_post,
    update_queue_item,
)
from services.backup_service import nightly_auto_backup
from services.publisher import (
    acquire_channel_lock,
    publish_poll_to_channel,
    publish_post_payload,
    release_channel_lock,
)
from services.scheduled_publisher import send_scheduled_post_to_channel

logger = logging.getLogger("automedia.scheduler")

_PREPARE_SEMAPHORE = asyncio.Semaphore(3)


def _get_channel_allowed_hours(c: dict, plan_info: dict) -> list[int]:
    if c.get("custom_hours"):
        try:
            hrs = [int(x.strip()) for x in str(c["custom_hours"]).split(",") if x.strip().isdigit()]
            if hrs:
                return hrs
        except Exception:
            pass
    return list(plan_info.get("hours") or [12])


async def prepare_scheduled_posts() -> None:
    """
    Rejalashtirilgan soatlar uchun 1-Agent + 2-Agent orqali kontentni oldindan tayyorlab,
    ai_content_queue jadvaliga 'approved' holatda yozadi.
    """
    now_tz = datetime.now(TZ)
    current_hour = now_tz.hour
    upcoming_hour = (now_tz + timedelta(minutes=20)).hour

    channels = await q_async("SELECT * FROM channels WHERE active=1 AND COALESCE(unlinked, 0)=0")
    for ch_row in channels:
        c = dict(ch_row)
        cid = c["channel_id"]
        owner_id = c.get("owner_id")
        if not owner_id:
            continue

        sub = get_user_subscription(owner_id)
        plan_info = sub["plan_info"]
        if sub["daily_posts_count"] >= plan_info.get("daily_post_limit", 1):
            continue

        allowed_hours = _get_channel_allowed_hours(c, plan_info)
        if current_hour not in allowed_hours and upcoming_hour not in allowed_hours:
            continue

        if await has_recent_or_queued_post(cid, minutes_window=45):
            continue

        can_poll = plan_info.get("polls", False)
        action_type = "poll" if (can_poll and random.random() < 0.25) else "post"

        # Agar kelayotgan soat yaqinlashayotgan bo'lsa publish_at ni o'sha soat boshiga qo'yamiz
        if upcoming_hour in allowed_hours and current_hour not in allowed_hours:
            target_dt = (now_tz + timedelta(minutes=20)).replace(minute=random.randint(0, 4), second=0, microsecond=0)
        else:
            target_dt = now_tz + timedelta(seconds=random.randint(15, 240))

        publish_at_utc = target_dt.astimezone(now_utc().tzinfo).isoformat()

        async def _prepare_one(ch_data: dict, act: str, pub_iso: str):
            async with _PREPARE_SEMAPHORE:
                try:
                    await generate_and_verify_post(
                        ch_data,
                        action_type=act,
                        with_image=True,
                        publish_at=pub_iso,
                    )
                except Exception as e_prep:
                    logger.error(f"Navbat tayyorlash xatosi ({ch_data.get('channel_id')}): {e_prep}")

        asyncio.create_task(_prepare_one(c, action_type, publish_at_utc))


async def dispatch_approved_posts(bot: Bot) -> None:
    """ai_content_queue dan vaqti kelgan 'approved' postlarni barqaror yuboradi."""
    due_items = await get_due_approved_posts(limit=15)
    for item in due_items:
        qid = item["id"]
        cid = item["channel_id"]
        c_row = await q_async("SELECT * FROM channels WHERE channel_id=? AND active=1 AND COALESCE(unlinked, 0)=0", (cid,), one=True)
        if not c_row:
            await update_queue_item(qid, "rejected")
            continue

        c = dict(c_row)
        owner_id = c.get("owner_id")
        if owner_id:
            sub = get_user_subscription(owner_id)
            if sub["daily_posts_count"] >= sub["plan_info"].get("daily_post_limit", 1):
                await update_queue_item(qid, "rejected")
                continue

        if item.get("action_type") == "poll":
            if not await acquire_channel_lock(cid):
                continue
            try:
                q_txt = (item.get("poll_question") or "").strip()
                try:
                    opts = json.loads(item.get("poll_options_json") or "[]")
                except Exception:
                    opts = []
                if not q_txt or len(opts) < 2:
                    ad = generate_niche_adaptive_post_and_poll(c)
                    q_txt, opts = ad["poll_question"], ad["poll_options"]
                ok, _ = await publish_poll_to_channel(bot, c, q_txt, opts)
                await update_queue_item(qid, "published" if ok else "failed")
            finally:
                await release_channel_lock(cid)
        else:
            try:
                opts = json.loads(item.get("poll_options_json") or "[]")
            except Exception:
                opts = []
            payload = {
                "post_text": item.get("post_text", ""),
                "image_prompt": item.get("image_prompt", ""),
                "youtube_url": item.get("youtube_url", ""),
                "poll_question": item.get("poll_question", ""),
                "poll_options": opts,
                "current_topic": item.get("current_topic", ""),
                "arc_day": item.get("arc_day", 1),
                "arc_total_days": item.get("arc_total_days", 3),
                "next_cliffhanger": item.get("next_cliffhanger", ""),
            }
            ok, _ = await publish_post_payload(bot, c, payload, with_image=bool(item.get("with_image", 1)))
            await update_queue_item(qid, "published" if ok else "failed")


async def expiry_reminders(bot: Bot) -> None:
    now = now_utc()
    rows = await q_async("SELECT user_id, plan, expires_at FROM users WHERE plan IS NOT NULL AND expires_at IS NOT NULL")
    for u in rows:
        exp_dt = parse_iso_utc(u["expires_at"])
        if not exp_dt:
            continue
        left = exp_dt - now
        if timedelta(0) < left <= timedelta(days=1) or timedelta(days=2) < left <= timedelta(days=3):
            plan_info = PLANS.get(u["plan"], PLANS["start"])
            try:
                await bot.send_message(
                    u["user_id"],
                    f"⏳ <b>Eslatma:</b> Sizning <b>{plan_info['name']}</b> tarifingiz <b>{fmt_dt(exp_dt)}</b> da tugaydi.\n"
                    "Uzluksiz postlar uchun «💎 Tariflar & To'lov» bo'limi orqali uzaytirishingiz mumkin.",
                )
            except Exception:
                pass


async def collect_daily_analytics(bot: Bot) -> None:
    rows = await q_async("SELECT * FROM channels WHERE active=1 AND COALESCE(unlinked, 0)=0")
    for r in rows:
        try:
            await collect_channel_snapshot(bot, dict(r))
        except Exception as e:
            logger.warning(f"Kunlik snapshot xatosi ({r['channel_id']}): {e}")


async def weekly_stats_report(bot: Bot) -> None:
    try:
        max_users = await q_async("SELECT user_id FROM subscriptions WHERE plan_name='max'")
        for u in max_users:
            uid = u["user_id"]
            chs = await q_async("SELECT * FROM channels WHERE owner_id=? AND active=1 AND COALESCE(unlinked, 0)=0", (uid,))
            if not chs:
                continue
            text = "📈 <b>HAFTALIK KANAL FAOLLIGI VA O'SISH STATISTIKASI</b>\n\n"
            for c in chs:
                text += (
                    f"📺 <b>Kanal:</b> <b>{html.escape(c['title'])}</b>\n"
                    f"📝 <b>Chiqarilgan postlar:</b> {c['posts_sent']} ta\n"
                    f"📊 <b>So'rovnomalar:</b> {c['polls_sent']} ta\n"
                    f"👥 <b>Yangi a'zolar:</b> +{c['joined']} ta\n"
                    f"🚪 <b>Chiqib ketganlar:</b> -{c['left_count']} ta\n"
                    f"💬 <b>Guruhdagi xabarlar:</b> {c['group_messages']} ta\n"
                    f"🛡 <b>Moderatsiya:</b> {c['warnings'] + c['bans']} ta\n\n"
                )
            text += "<i>«MAX MEDIA / BIZNES» tarifi avtomatik haftalik hisoboti.</i>"
            try:
                await bot.send_message(uid, text)
            except Exception as e_send:
                logger.warning(f"Haftalik hisobot yuborilmadi ({uid}): {e_send}")
    except Exception as e:
        logger.warning(f"Haftalik hisobot xatosi: {e}")


async def dispatch_scheduled_user_posts(bot: Bot) -> None:
    """scheduled_user_posts jadvalidan vaqti kelgan postlarni avtomatik yuboradi."""
    due_posts = await get_due_scheduled_user_posts(limit=20)
    for row in due_posts:
        try:
            await send_scheduled_post_to_channel(bot, row)
        except Exception as e:
            logger.error(f"Scheduled user post yuborish xatosi (#{row.get('id')}): {e}")


def setup_scheduler(bot: Bot) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone=TZ)
    scheduler.add_job(prepare_scheduled_posts, "cron", minute="0,15,30,45", id="prepare_scheduled_posts")
    scheduler.add_job(dispatch_approved_posts, "interval", minutes=1, args=[bot], id="dispatch_approved_posts")
    scheduler.add_job(dispatch_scheduled_user_posts, "interval", seconds=30, args=[bot], id="dispatch_scheduled_user_posts")
    scheduler.add_job(expiry_reminders, "cron", hour=10, minute=0, args=[bot], id="expiry_reminders")
    scheduler.add_job(collect_daily_analytics, "cron", hour=23, minute=30, args=[bot], id="collect_daily_analytics")
    scheduler.add_job(weekly_stats_report, "cron", day_of_week="sun", hour=20, minute=0, args=[bot], id="weekly_stats_report")
    scheduler.add_job(nightly_auto_backup, "cron", hour=0, minute=0, args=[bot], id="nightly_auto_backup")
    return scheduler
