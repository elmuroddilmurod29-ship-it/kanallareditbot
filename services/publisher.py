"""
SERVICES/PUBLISHER.PY - Telegram kanalga kafolatli Post, Rasm va So'rovnoma yuborish xizmati.
"""
import asyncio
import html
import logging
import random
import re
from typing import Any, Dict, Optional, Tuple

from aiogram import Bot, types
from aiogram.enums import ParseMode

from config import PLANS, now_utc
from database.connection import q_async
from database.repositories import (
    get_user_subscription,
    increment_daily_post_count,
    save_content_memory,
)
from services.backup_service import auto_backup_channels
from services.media_service import download_post_image

logger = logging.getLogger("automedia.publisher")

_channel_post_locks = set()
_locks_mutex = asyncio.Lock()
_cached_bot_username: Optional[str] = None


async def acquire_channel_lock(cid: int) -> bool:
    async with _locks_mutex:
        if cid in _channel_post_locks:
            return False
        _channel_post_locks.add(cid)
        return True


async def release_channel_lock(cid: int) -> None:
    async with _locks_mutex:
        _channel_post_locks.discard(cid)


def safe_sanitize_telegram_html(text: str) -> str:
    """Telegram Bot API HTML formatini xavfsiz tozalaydi va yopilmagan teglarni yopadi."""
    if not text:
        return ""
    s = re.sub(r"<(?:br|p|div|tr|li)\s*/?>", "\n", text, flags=re.IGNORECASE)
    s = re.sub(r"</(?:p|div|tr|li|ul|ol|table)>", "\n", s, flags=re.IGNORECASE)

    allowed_tags = {
        "b", "strong", "i", "em", "u", "ins", "s", "strike", "del",
        "a", "code", "pre", "blockquote", "tg-spoiler",
    }
    s = re.sub(r"&(?!(?:amp|lt|gt|quot);)", "&amp;", s)

    tag_pattern = re.compile(r"(</?([a-zA-Z0-9\-_]+)(?:\s+[^>]*?)?>)")
    pos = 0
    result = []
    tag_stack = []

    for match in tag_pattern.finditer(s):
        start, end = match.span()
        full_tag = match.group(1)
        tag_name = match.group(2).lower()
        is_closing = full_tag.startswith("</")

        result.append(s[pos:start].replace("<", "&lt;"))
        pos = end

        if tag_name not in allowed_tags:
            continue

        if is_closing:
            if tag_name in tag_stack:
                while tag_stack and tag_stack[-1] != tag_name:
                    result.append(f"</{tag_stack.pop()}>")
                if tag_stack and tag_stack[-1] == tag_name:
                    tag_stack.pop()
                    result.append(f"</{tag_name}>")
        else:
            if tag_name == "a":
                m_href = re.search(r'href\s*=\s*["\']([^"\']+)["\']', full_tag, re.IGNORECASE)
                if m_href:
                    result.append(f'<a href="{m_href.group(1)}">')
                    tag_stack.append("a")
            else:
                result.append(f"<{tag_name}>")
                tag_stack.append(tag_name)

    result.append(s[pos:].replace("<", "&lt;"))
    while tag_stack:
        result.append(f"</{tag_stack.pop()}>")

    cleaned = "".join(result)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def prepare_safe_caption(text: str, max_len: int = 1020) -> str:
    cleaned = safe_sanitize_telegram_html(text)
    if len(cleaned) <= max_len:
        return cleaned
    truncated = cleaned[:max_len]
    last_break = max(truncated.rfind("\n"), truncated.rfind(". "), truncated.rfind("! "))
    if last_break > 300:
        truncated = truncated[: last_break + 1]
    return safe_sanitize_telegram_html(truncated)


async def _get_bot_tag(bot: Bot) -> str:
    global _cached_bot_username
    if not _cached_bot_username:
        try:
            me = await bot.me()
            _cached_bot_username = f"@{me.username}" if (me and me.username) else "@kanalareditbot"
        except Exception:
            _cached_bot_username = "@kanalareditbot"
    return _cached_bot_username


async def publish_poll_to_channel(
    bot: Bot,
    c: Dict[str, Any],
    question: str,
    options: list,
) -> Tuple[bool, str]:
    """Kanalga so'rovnomani yuborish va statistikani yangilash (locksiz ichki yordamchi)."""
    cid = c.get("channel_id")
    if not cid or not question or len(options) < 2:
        return False, "❌ So'rovnoma ma'lumotlari yetarli emas."

    try:
        try:
            await bot.send_poll(chat_id=cid, question=question[:250], options=options[:10], is_anonymous=False)
        except Exception:
            await bot.send_poll(chat_id=cid, question=question[:250], options=options[:10], is_anonymous=True)

        await q_async("UPDATE channels SET polls_sent = polls_sent + 1 WHERE channel_id=?", (cid,), commit=True)
        owner_id = c.get("owner_id")
        if owner_id:
            increment_daily_post_count(owner_id)
        auto_backup_channels()

        opts_formatted = "\n".join(f"{i+1}. {opt}" for i, opt in enumerate(options[:10]))
        return True, (
            f"📊 <b>Interaktiv so'rovnoma «{html.escape(c.get('title', 'Kanal'))}» kanaliga muvaffaqiyatli yuborildi!</b>\n\n"
            f"📌 <b>Kanal yo'nalishi:</b> {html.escape(c.get('niche', ''))}\n\n"
            f"❓ <b>Savol:</b> {html.escape(question)}\n\n"
            f"🔘 <b>Variantlar:</b>\n{html.escape(opts_formatted)}"
        )
    except Exception as e:
        logger.error(f"Kanalga poll yuborishda xatolik ({cid}): {e}")
        return False, f"❌ <b>So'rovnoma yuborilmadi:</b> <code>{html.escape(str(e))}</code>"


async def publish_post_payload(
    bot: Bot,
    c: Dict[str, Any],
    data: Dict[str, Any],
    with_image: bool = True,
) -> Tuple[bool, str]:
    """Tayyorlangan postni kanalga rasm yoki matn ko'rinishida kafolatli yetkazadi."""
    c = dict(c or {})
    cid = c.get("channel_id")
    if not cid:
        return False, "❌ Kanal ma'lumotlari topilmadi!"

    if not await acquire_channel_lock(cid):
        return False, "⚠️ Ushbu kanalga ayni paytda post tayyorlanmoqda. Iltimos, biroz kuting."

    try:
        raw_post_text = (data.get("post_text") or "").strip()
        if not raw_post_text:
            return False, "❌ Post matni bo'sh."

        owner_id = c.get("owner_id")
        sub = get_user_subscription(owner_id) if owner_id else None
        p_info = sub["plan_info"] if sub else PLANS["start"]
        if p_info.get("watermark", False):
            bot_tag = await _get_bot_tag(bot)
            watermark_line = f"\n\n🤖 {bot_tag} orqali yaratildi"
            if watermark_line not in raw_post_text:
                raw_post_text = raw_post_text.rstrip() + watermark_line

        safe_html = safe_sanitize_telegram_html(raw_post_text)
        img_prompt = data.get("image_prompt", "")
        sent = False
        error_detail = ""

        if with_image:
            try:
                img_bytes = data.get("verified_image_bytes")
                img_hash = data.get("verified_image_hash", "")
                if not img_bytes and not data.get("image_qc_checked"):
                    from agents.ai_manager import run_verified_image_pipeline
                    img_bytes, img_hash = await run_verified_image_pipeline(c, safe_html, hint_prompt=img_prompt)
                if img_bytes:
                    if img_hash:
                        from agents.image_creator import remember_verified_image
                        await remember_verified_image(cid, img_hash)
                    photo_file = types.BufferedInputFile(img_bytes, filename="post_image.jpg")
                    if len(safe_html) <= 1020:
                        try:
                            await bot.send_photo(cid, photo=photo_file, caption=safe_html, parse_mode=ParseMode.HTML)
                            sent = True
                        except Exception as e_ph:
                            logger.warning(f"HTML rasm caption xatosi: {e_ph}, toza matnga o'tiladi")
                            clean_caption = re.sub(r"<[^>]+>", "", raw_post_text)[:1020]
                            photo_retry = types.BufferedInputFile(img_bytes, filename="post_image.jpg")
                            try:
                                await bot.send_photo(cid, photo=photo_retry, caption=clean_caption, parse_mode=None)
                                sent = True
                            except Exception as e_ph2:
                                logger.warning(f"Rasm qayta yuborishda xato: {e_ph2}")
                    else:
                        caption_hook = prepare_safe_caption(safe_html, max_len=1020)
                        try:
                            await bot.send_photo(cid, photo=photo_file, caption=caption_hook, parse_mode=ParseMode.HTML)
                            sent = True
                        except Exception:
                            try:
                                await bot.send_photo(cid, photo=photo_file)
                                await bot.send_message(cid, safe_html[:4090], parse_mode=ParseMode.HTML)
                                sent = True
                            except Exception as e_ph3:
                                logger.warning(f"Rasm va xabar ajratib yuborishda xato: {e_ph3}")
            except Exception as e_img:
                logger.warning(f"Rasm bilan yuborishda xato: {e_img}, matn ko'rinishida yuboriladi...")

        if not sent:
            try:
                await bot.send_message(cid, safe_html[:4090], parse_mode=ParseMode.HTML)
                sent = True
            except Exception:
                try:
                    clean_text = re.sub(r"<[^>]+>", "", raw_post_text)[:4090]
                    await bot.send_message(cid, clean_text, parse_mode=None)
                    sent = True
                except Exception as e2:
                    error_detail = str(e2)
                    logger.error(f"Post mutlaqo yuborilmadi ({cid}): {e2}")

        if sent:
            if owner_id:
                increment_daily_post_count(owner_id)
            cur_topic = data.get("current_topic") or c.get("current_topic") or "Dolzarb mavzular"
            cur_day = int(data.get("arc_day") or c.get("arc_day") or 1)
            tot_days = int(data.get("arc_total_days") or c.get("arc_total_days") or 3)
            next_cliff = (data.get("next_cliffhanger") or "").strip()

            if cur_day < tot_days:
                next_day = cur_day + 1
                await q_async(
                    "UPDATE channels SET current_topic=?, arc_day=?, arc_total_days=?, last_cliffhanger=?, posts_sent = posts_sent + 1 WHERE channel_id=?",
                    (cur_topic, next_day, tot_days, next_cliff, cid),
                    commit=True,
                )
            else:
                next_total = random.randint(3, 5)
                await q_async(
                    "UPDATE channels SET current_topic='', arc_day=1, arc_total_days=?, last_cliffhanger='', posts_sent = posts_sent + 1 WHERE channel_id=?",
                    (next_total, cid),
                    commit=True,
                )
                if data.get("poll_question") and data.get("poll_options"):
                    await publish_poll_to_channel(bot, c, data["poll_question"], data["poll_options"])

            await q_async("INSERT INTO recent_posts VALUES (?,?,?)", (cid, safe_html, now_utc().isoformat()), commit=True)

            # Smart Content Memory ga ham yozish (takrorlanmaslik nazorati uchun)
            first_line = re.sub(r"<[^>]+>", "", safe_html.split("\n")[0]).strip()[:180]
            save_content_memory(cid, title=first_line, topic=cur_topic, content_type="post")

            auto_backup_channels()
            preview = safe_html[:350] + ("..." if len(safe_html) > 350 else "")
            return True, (
                f"🎉 <b>Post «{html.escape(c.get('title', 'Kanal'))}» kanaliga muvaffaqiyatli yuborildi!</b>\n\n"
                f"📌 <b>Kanal yo'nalishi:</b> {html.escape(c.get('niche', ''))}\n"
                f"🎬 <b>Serial:</b> {cur_day}/{tot_days}-kun («{html.escape(cur_topic[:35])}»)\n\n"
                f"📝 <b>Post matni:</b>\n{preview}"
            )
        return False, f"❌ <b>Xatolik yuz berdi:</b> <code>{html.escape(error_detail or 'Telegram kanalda bot huquqini tekshiring')}</code>"
    finally:
        await release_channel_lock(cid)
