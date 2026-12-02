"""
AGENTS/ANALYTICS_AGENT.PY - AI Analytics Agenti.
Kanal ko'rsatkichlarini snapshotga yig'adi, o'sish dinamikasini tahlil qiladi va strategik tavsiyalar beradi.
"""
import html
import logging
import time
from typing import Any, Dict

from aiogram import Bot

from config import PLANS, is_admin
from database.repositories import (
    get_channel_profile,
    get_latest_analytics,
    get_recent_chat_insights,
    get_recent_topics,
    get_user_subscription,
    log_agent_event,
    save_analytics_snapshot,
)
from services.llm_client import ask_ai_with_fallback

logger = logging.getLogger("automedia.analytics")


async def collect_channel_snapshot(bot: Bot, c: Dict[str, Any], ai_summary: str = "") -> int:
    """Kanalning joriy obunachi soni va faolligini snapshotga saqlaydi."""
    cid = c.get("channel_id")
    if not cid:
        return 0
    subs = 0
    try:
        subs = await bot.get_chat_member_count(cid)
    except Exception:
        pass
    await save_analytics_snapshot(cid, subs, c, ai_summary=ai_summary)
    return subs


async def analyze_channel_performance(bot: Bot, c: Dict[str, Any]) -> str:
    """Kanal bo'yicha to'liq statistik va AI strategik tahlil yaratadi."""
    t0 = time.perf_counter()
    c = dict(c or {})
    cid = c.get("channel_id", 0)
    owner_id = c.get("owner_id")

    sub = get_user_subscription(owner_id) if owner_id else None
    plan_info = sub.get("plan_info", PLANS["start"]) if sub else PLANS["start"]
    analytics_ai_enabled = bool(is_admin(owner_id) or plan_info.get("analytics_enabled", False))

    subs_now = await collect_channel_snapshot(bot, c)
    history = await get_latest_analytics(cid, limit=7)
    delta_subs = 0
    if len(history) >= 2:
        prev_subs = int(history[1].get("subscribers_count") or 0)
        if prev_subs > 0 and subs_now > 0:
            delta_subs = subs_now - prev_subs

    topics = get_recent_topics(cid, limit=10)
    topics_str = ", ".join(t.get("title", "")[:50] for t in topics[:6] if t.get("title")) or "Hali postlar kam"
    insights = await get_recent_chat_insights(cid, limit=8)
    profile = get_channel_profile(cid)

    ai_rec = ""
    if analytics_ai_enabled:
        prompt = (
            f"Sen Telegram kanal o'sishi bo'yicha AI Analitiksan.\n"
            f"Kanal: «{c.get('title', '')}» | Yo'nalish: {c.get('niche', '')}\n"
            f"Hozirgi obunachilar: {subs_now} (o'zgarish: {delta_subs:+d})\n"
            f"Postlar: {c.get('posts_sent', 0)} | So'rovnomalar: {c.get('polls_sent', 0)}\n"
            f"Yangi qo'shilganlar: +{c.get('joined', 0)} | Chiqib ketganlar: -{c.get('left_count', 0)}\n"
            f"Guruh xabarlari: {c.get('group_messages', 0)} | Ogohlantirish/Ban: {c.get('warnings', 0)}/{c.get('bans', 0)}\n"
            f"Oxirgi mavzular: {topics_str}\n"
            f"Guruh savollari:\n{insights}\n"
            f"Hozirgi strategiya: {(profile or {}).get('strategy', 'Belgilanmagan')}\n\n"
            "O'zbek tilida 3-4 ta aniq, qisqa va amaliy tavsiya ber (qaysi mavzuni kuchaytirish, qaysi soatda chiqarish, "
            "qanday jalb qilish). Oddiy matn va <b> teglari bilan yoz, 600 belgidan oshmasin."
        )
        ai_rec, _ = await ask_ai_with_fallback(prompt, temperature=0.5)
        ai_rec = ai_rec or ""
        if ai_rec:
            await save_analytics_snapshot(cid, subs_now, c, ai_summary=ai_rec[:1500])

    dur_ms = int((time.perf_counter() - t0) * 1000)
    await log_agent_event(
        "analytics_agent",
        cid,
        "analyze_channel_performance",
        status="ok",
        details=f"subs={subs_now}, delta={delta_subs}",
        duration_ms=dur_ms,
    )

    delta_txt = f" ({delta_subs:+d})" if delta_subs else ""
    report = (
        f"📈 <b>AI ANALITIKA: {html.escape(c.get('title', 'Kanal'))}</b>\n\n"
        f"👥 <b>Obunachilar:</b> <b>{subs_now}{delta_txt}</b>\n"
        f"📝 <b>Postlar:</b> <b>{c.get('posts_sent', 0)} ta</b> | 📊 <b>So'rovlar:</b> <b>{c.get('polls_sent', 0)} ta</b>\n"
        f"📥 <b>Kirgan / Chiqqan:</b> +{c.get('joined', 0)} / -{c.get('left_count', 0)}\n"
        f"💬 <b>Guruh faolligi:</b> {c.get('group_messages', 0)} ta xabar\n"
        f"🛡 <b>Moderatsiya:</b> {c.get('warnings', 0)} ogoh / {c.get('bans', 0)} ban\n\n"
    )
    if ai_rec:
        report += f"🧠 <b>AI Strateg Tavsiyalari:</b>\n{ai_rec}"
    else:
        report += "💡 <i>Chuqur AI tavsiyalar PRO KANAL va MAX MEDIA tariflarida avtomatik ishlaydi.</i>"
    return report
