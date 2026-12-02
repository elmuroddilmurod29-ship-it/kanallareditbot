"""
AGENTS/IMAGE_CREATOR.PY - 5-Agent: Image Creator AI.
Post mazmunidan professional vizual prompt tuzadi, rasm generatsiya qiladi
yoki zaxira manbalardan (Pexels / Curated Unsplash / Picsum) oladi.
Har doim Quality Controller AI tasdig'idan o'tishi uchun metadata bilan qaytaradi.
"""
import hashlib
import logging
import random
import re
import time
import urllib.parse
from typing import Any, Dict, Optional

import aiohttp

from config import now_utc
from database.connection import q_async
from database.repositories import log_agent_event
from services.llm_client import ask_ai_with_fallback, get_http_session
from services.media_service import (
    NICHE_CURATED_WALLPAPERS,
    detect_niche_category,
    search_pexels_image,
)

logger = logging.getLogger("automedia.image_creator")


async def build_visual_prompt(post_text: str, niche: str, hint_prompt: str = "") -> str:
    """Post mazmuniga mos, professional rang va kompozitsiyaga ega inglizcha rasm promptini yaratadi."""
    if hint_prompt and len(hint_prompt.strip()) > 20:
        base = hint_prompt.strip()[:280]
    else:
        clean_post = re.sub(r"<[^>]+>", "", post_text or "")[:350]
        ai_prompt = (
            f"Create ONE concise English image generation prompt (12-25 words) for a Telegram post.\n"
            f"Niche: {niche}\nPost snippet: {clean_post}\n"
            "Rules: cohesive color palette, cinematic studio lighting, clean composition, NO text/letters/watermarks inside image. "
            "Return ONLY the prompt text."
        )
        raw, _ = await ask_ai_with_fallback(ai_prompt, temperature=0.6)
        base = (raw or f"editorial modern illustration about {niche}").strip().strip('"')[:280]

    cat = detect_niche_category(f"{niche} {base}")
    if cat == "gaming":
        return f"{base}, cinematic battle royale scene, dramatic lighting, rich contrast, 8k, no text"
    return f"{base}, balanced colors, clean composition, high resolution editorial photography, no text"


async def remember_verified_image(channel_id: int, img_key: str) -> None:
    if not channel_id or not img_key:
        return
    try:
        await q_async(
            "INSERT INTO recent_images (channel_id, image_key, created_at) VALUES (?, ?, ?)",
            (channel_id, img_key, now_utc().isoformat()),
            commit=True,
        )
        await q_async(
            "DELETE FROM recent_images WHERE channel_id=? AND rowid NOT IN "
            "(SELECT rowid FROM recent_images WHERE channel_id=? ORDER BY created_at DESC LIMIT 30)",
            (channel_id, channel_id),
            commit=True,
        )
    except Exception as e:
        logger.warning(f"recent_images saqlash xatosi: {e}")


async def create_post_image(
    post_text: str,
    niche: str,
    channel_id: int = 0,
    hint_prompt: str = "",
    attempt_idx: int = 0,
    run_id: str = "",
) -> Dict[str, Any]:
    """
    Rasm yaratadi yoki zaxira manbadan oladi.
    Takrorlanmaslik uchun oxirgi 30 ta rasm keshi bilan solishtiradi.
    """
    t0 = time.perf_counter()
    used_keys = set()
    if channel_id:
        try:
            rows = await q_async(
                "SELECT image_key FROM recent_images WHERE channel_id=? ORDER BY created_at DESC LIMIT 30",
                (channel_id,),
            )
            used_keys = {r["image_key"] for r in rows if r["image_key"]}
        except Exception:
            pass

    visual_prompt = await build_visual_prompt(post_text, niche, hint_prompt=hint_prompt)
    session = await get_http_session()

    image_bytes: Optional[bytes] = None
    image_hash = ""
    image_source = "none"

    # 1. Pollinations Flux AI (birinchi urinishlarda)
    if attempt_idx == 0:
        for _ in range(2):
            try:
                seed = random.randint(100000, 999999999)
                encoded = urllib.parse.quote(visual_prompt[:320])
                url = f"https://image.pollinations.ai/prompt/{encoded}?width=1280&height=720&model=flux&seed={seed}&nologo=true"
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=12)) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        if len(data) > 8000:
                            h = hashlib.md5(data[:4096]).hexdigest()
                            if h not in used_keys:
                                image_bytes, image_hash, image_source = data, h, "pollinations_flux"
                                break
            except Exception as e_flux:
                logger.warning(f"Flux AI urinishi: {e_flux}")
                break

    # 2. Pexels API (kalit .env da bo'lsa)
    if image_bytes is None:
        pexels_data = await search_pexels_image(visual_prompt[:80])
        if pexels_data and len(pexels_data) > 8000:
            h = hashlib.md5(pexels_data[:4096]).hexdigest()
            if h not in used_keys:
                image_bytes, image_hash, image_source = pexels_data, h, "pexels"

    # 3. Curated Unsplash + Picsum Fallback
    if image_bytes is None:
        cat = detect_niche_category(f"{niche} {visual_prompt}")
        if cat == "education":
            cat = "universal"
        pool = list(NICHE_CURATED_WALLPAPERS.get(cat, NICHE_CURATED_WALLPAPERS["universal"]))
        pool.append(f"https://picsum.photos/1280/720?random={random.randint(1, 999999)}")
        random.shuffle(pool)

        for u in pool:
            u_key = hashlib.md5(u.encode("utf-8")).hexdigest()
            if u_key in used_keys:
                continue
            try:
                async with session.get(u, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        if len(data) > 8000:
                            h = hashlib.md5(data[:4096]).hexdigest()
                            if h not in used_keys:
                                image_bytes, image_hash, image_source = data, h, "curated_fallback"
                                break
            except Exception:
                continue

    dur_ms = int((time.perf_counter() - t0) * 1000)
    await log_agent_event(
        "image_creator",
        channel_id,
        "create_post_image",
        status="ok" if image_bytes else "empty",
        details=f"source={image_source}, bytes={len(image_bytes or b'')}",
        duration_ms=dur_ms,
        run_id=run_id,
    )
    return {
        "image_bytes": image_bytes,
        "image_hash": image_hash,
        "image_source": image_source,
        "image_prompt": visual_prompt,
    }
