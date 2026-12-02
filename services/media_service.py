"""
SERVICES/MEDIA_SERVICE.PY - YouTube Data API v3, Google News RSS, Pexels, Pollinations Flux va Curated rasmlar.
Barcha HTTP so'rovlar bitta umumiy aiohttp.ClientSession orqali bajariladi.
"""
import hashlib
import html
import logging
import random
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import aiohttp

from config import now_utc
from database.connection import q_async
from database.repositories import get_pexels_api_key, get_youtube_api_key
from services.llm_client import get_http_session

logger = logging.getLogger("automedia.media")

NICHE_CURATED_WALLPAPERS = {
    "gaming": [
        "https://images.unsplash.com/photo-1542751371-adc38448a05e?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1538481199705-c710c4e965fc?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1511512578047-dfb367046420?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1550745165-9bc0b252726f?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1560253023-3ec5d502959f?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1579373903781-fd5c0c30c4cd?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1612287233215-6134b2239d56?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1593305841991-05c297ba4575?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1526509867162-5b0c0d1b4b33?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1578632767115-351597cf2477?auto=format&fit=crop&w=1280&q=80",
    ],
    "crypto": [
        "https://images.unsplash.com/photo-1621416894569-0f39ed31d247?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1611974789855-9c2a0a7236a3?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1642543492481-44e81e3914a7?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1622979135225-d2ba269bc1df?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1590283603385-17ffb3a7f29f?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1559526324-4b87b5e36e44?auto=format&fit=crop&w=1280&q=80",
    ],
    "it": [
        "https://images.unsplash.com/photo-1518770660439-4636190af475?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1498050108023-c5249f4df085?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1526374965328-7f61d4dc18c5?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1550751827-4bd374c3f58b?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1504384308090-c894fdcc538d?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1551288049-bebda4e38f71?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1461749280684-dccba630e2f6?auto=format&fit=crop&w=1280&q=80",
    ],
    "business": [
        "https://images.unsplash.com/photo-1486406146926-c627a92ad1ab?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1454165804606-c3d57bc86b40?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1507679799987-c73779587ccf?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1519389950473-47ba0277781c?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1553729459-efe14ef6055d?auto=format&fit=crop&w=1280&q=80",
    ],
    "universal": [
        "https://images.unsplash.com/photo-1497633762265-9d179a990aa6?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1434030216411-0b793f4b4173?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1506744038136-46273834b3fb?auto=format&fit=crop&w=1280&q=80",
        "https://images.unsplash.com/photo-1519681393784-d120267933ba?auto=format&fit=crop&w=1280&q=80",
    ],
}


def detect_niche_category(text: str) -> str:
    n_lower = (text or "").lower()
    if any(k in n_lower for k in ["pubg", "pabg", "geym", "game", "gaming", "oyun", "o'yin", "kibersport", "esport", "free fire", "standoff", "cs", "dota", "brawl"]):
        return "gaming"
    if any(k in n_lower for k in ["treding", "trading", "kripto", "crypto", "forex", "valyuta", "scalping", "invest"]):
        return "crypto"
    if any(k in n_lower for k in ["bot", "sayt", "dastur", "python", "web", "kod", "developer", "it", "xosting"]):
        return "it"
    if any(k in n_lower for k in ["biznes", "startap", "savdo", "marketing", "sotuv", "daromad"]):
        return "business"
    if any(k in n_lower for k in ["ta'lim", "talim", "kitob", "ingliz", "til", "psixologiya", "oquv"]):
        return "education"
    return "universal"


async def test_youtube_key(key: Optional[str] = None) -> Tuple[bool, str]:
    test_k = key.strip() if key else get_youtube_api_key()
    if not test_k:
        return False, "YouTube API kaliti kiritilmagan!"
    url = "https://www.googleapis.com/youtube/v3/search"
    params = {"part": "snippet", "q": "test", "maxResults": 1, "key": test_k}
    try:
        session = await get_http_session()
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status == 200:
                return True, "✅ YouTube Data API v3 muvaffaqiyatli ulandi va so'rovga javob berdi!"
            txt = await resp.text()
            return False, f"YouTube API xatosi ({resp.status}): {txt[:120]}"
    except Exception as e:
        return False, f"YouTube ulanish xatosi: {e}"


async def fetch_trending_youtube_videos(
    query: str,
    api_key: Optional[str] = None,
    max_results: int = 3,
) -> List[Dict[str, str]]:
    """
    YouTube Data API v3 orqali so'nggi 7 kundagi eng ko'p ko'rilgan videolarni oladi.
    API kalit .env (YOUTUBE_API_KEY) yoki bazadagi settings jadvalidan o'qiladi.
    """
    videos: List[Dict[str, str]] = []
    active_key = (api_key or get_youtube_api_key()).strip()
    seven_days_ago = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    session = await get_http_session()

    if active_key:
        try:
            url = "https://www.googleapis.com/youtube/v3/search"
            params = {
                "key": active_key,
                "part": "snippet",
                "q": query,
                "type": "video",
                "order": "viewCount",
                "maxResults": max_results,
                "publishedAfter": seven_days_ago,
            }
            async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    for item in data.get("items", []):
                        snippet = item.get("snippet", {})
                        t = (snippet.get("title") or "").strip()
                        d = (snippet.get("description") or "").strip()
                        vid_id = item.get("id", {}).get("videoId", "")
                        if t:
                            videos.append({
                                "video_id": vid_id,
                                "title": html.unescape(t),
                                "description": html.unescape(d)[:300],
                                "channel": snippet.get("channelTitle", ""),
                                "url": f"https://www.youtube.com/watch?v={vid_id}" if vid_id else "",
                            })
                    if videos:
                        return videos[:max_results]
                else:
                    txt = await resp.text()
                    logger.warning(f"YouTube Data API v3 javobi ({resp.status}): {txt[:120]}")
        except Exception as e:
            logger.warning(f"YouTube Data API v3 xatosi: {e}")

    # Zaxira qidiruv (API kvotasi tugaganda ham bot to'xtab qolmasligi uchun)
    try:
        encoded = urllib.parse.quote(query)
        url = f"https://www.youtube.com/results?search_query={encoded}&sp=EgQIAxAB"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "uz,en;q=0.9",
        }
        async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=6)) as resp:
            if resp.status == 200:
                text = await resp.text()
                matches = re.findall(
                    r'"videoRenderer":\{"videoId":"([^"]+)".*?"title":\{"runs":\[\{"text":"([^"]+)"\}.*?"descriptionSnippet":\{"runs":\[\{"text":"([^"]*)"',
                    text,
                )
                if not matches:
                    v_ids = re.findall(r'"videoId":"([a-zA-Z0-9_-]{11})"', text)
                    v_titles = re.findall(r'"title":\{"runs":\[\{"text":"([^"]+)"\}', text)
                    for i in range(min(len(v_ids), len(v_titles), max_results)):
                        videos.append({
                            "video_id": v_ids[i],
                            "title": html.unescape(v_titles[i]),
                            "description": f"{query} bo'yicha dolzarb video",
                            "url": f"https://www.youtube.com/watch?v={v_ids[i]}",
                        })
                else:
                    for m in matches[:max_results]:
                        videos.append({
                            "video_id": m[0],
                            "title": html.unescape(m[1]),
                            "description": html.unescape(m[2])[:300],
                            "url": f"https://www.youtube.com/watch?v={m[0]}",
                        })
    except Exception as e:
        logger.warning(f"YouTube fallback qidiruv xatosi: {e}")

    if not videos:
        videos = [{
            "video_id": "",
            "title": f"{query}: eng yangi amaliy qo'llanma",
            "description": "Eng so'nggi yangiliklar, tavsiyalar va amaliy keyslar",
            "url": f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}",
        }]
    return videos[:max_results]


async def search_youtube_video(query: str, api_key: Optional[str] = None) -> Optional[Dict[str, str]]:
    """Berilgan so'rov bo'yicha 1 ta eng mos YouTube videoni qaytaradi."""
    if not query or not query.strip():
        return None
    vids = await fetch_trending_youtube_videos(query.strip(), api_key=api_key, max_results=1)
    return vids[0] if vids else None


async def fetch_google_trending_facts(query: str, max_results: int = 3) -> List[str]:
    """Google News RSS orqali so'nggi yangilik va trend faktlarni oladi."""
    facts: List[str] = []
    try:
        encoded = urllib.parse.quote(query)
        url = f"https://news.google.com/rss/search?q={encoded}&hl=en-US&gl=US&ceid=US:en"
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        session = await get_http_session()
        async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=6)) as resp:
            if resp.status == 200:
                text = await resp.text()
                try:
                    root = ET.fromstring(text)
                    for item in root.findall(".//item")[:max_results]:
                        title = item.findtext("title")
                        if title:
                            clean_t = re.sub(r" - [^-]+$", "", title)
                            facts.append(clean_t.strip())
                except Exception:
                    pass
    except Exception as e:
        logger.warning(f"Google News RSS xatosi: {e}")

    if not facts:
        facts = [
            f"2026-yilda {query} sohasida AI vositalari va avtomatlashtirish eng yuqori o'sish ko'rsatmoqda.",
            f"Global bozorda {query} bo'yicha samaradorlikni oshirish va amaliy keyslar asosiy talabga aylandi.",
        ]
    return facts[:max_results]


async def search_pexels_image(query: str, api_key: Optional[str] = None) -> Optional[bytes]:
    """Pexels API orqali sifatli rasm yuklaydi (kalit bo'lmasa None qaytaradi)."""
    key = (api_key or get_pexels_api_key()).strip()
    if not key or not query or not query.strip():
        return None
    url = f"https://api.pexels.com/v1/search?query={urllib.parse.quote(query.strip())}&per_page=1&orientation=landscape"
    headers = {"Authorization": key}
    try:
        session = await get_http_session()
        async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status == 200:
                data = await resp.json()
                photos = data.get("photos", [])
                if photos:
                    src = photos[0].get("src", {})
                    img_url = src.get("large") or src.get("medium") or src.get("original")
                    if img_url:
                        async with session.get(img_url, timeout=aiohttp.ClientTimeout(total=10)) as img_resp:
                            if img_resp.status == 200:
                                return await img_resp.read()
    except Exception as e:
        logger.warning(f"Pexels rasm qidiruv xatosi ({query}): {e}")
    return None


async def _remember_image_key(channel_id: int, img_key: str) -> None:
    if not channel_id:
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
        logger.warning(f"recent_images yozish xatosi: {e}")


async def download_post_image(prompt: str, niche: str, channel_id: int = 0) -> Optional[bytes]:
    """Rasmni Flux AI -> Pexels -> Curated Unsplash -> Picsum zanjiridan oladi (30 talik dedup bilan)."""
    used_keys = set()
    if channel_id:
        try:
            rows = await q_async(
                "SELECT image_key FROM recent_images WHERE channel_id=? ORDER BY created_at DESC LIMIT 30",
                (channel_id,),
            )
            used_keys = {r["image_key"] for r in rows if r["image_key"]}
        except Exception as e_rk:
            logger.warning(f"recent_images o'qish xatosi: {e_rk}")

    niche_cat = detect_niche_category(f"{niche} {prompt}")
    if niche_cat == "education":
        niche_cat = "universal"

    p_clean = (prompt or niche).strip()
    if niche_cat == "gaming":
        flux_prompt = f"{p_clean}, cinematic intense battle royale action scene, pochinki military background, dramatic lighting, 8k render, unreal engine 5"
    else:
        flux_prompt = f"{p_clean}, high quality professional photography, 8k, cinematic lighting"

    session = await get_http_session()

    # 1. Pollinations Flux AI
    for _ in range(2):
        try:
            seed = random.randint(100000, 999999999)
            encoded = urllib.parse.quote(flux_prompt[:320])
            url = f"https://image.pollinations.ai/prompt/{encoded}?width=1280&height=720&model=flux&seed={seed}&nologo=true"
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=12)) as resp:
                if resp.status == 200:
                    data = await resp.read()
                    if len(data) > 8000:
                        img_key = hashlib.md5(data[:4096]).hexdigest()
                        if img_key not in used_keys:
                            await _remember_image_key(channel_id, img_key)
                            return data
        except Exception as e_flux:
            logger.warning(f"Flux AI rasm olishda urinish: {e_flux}")
            break

    # 2. Pexels API (agar kalit kiritilgan bo'lsa)
    pexels_data = await search_pexels_image(p_clean)
    if pexels_data and len(pexels_data) > 8000:
        img_key = hashlib.md5(pexels_data[:4096]).hexdigest()
        if img_key not in used_keys:
            await _remember_image_key(channel_id, img_key)
            return pexels_data

    # 3. Curated Unsplash & Picsum
    pool = list(NICHE_CURATED_WALLPAPERS.get(niche_cat, NICHE_CURATED_WALLPAPERS["universal"]))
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
                        await _remember_image_key(channel_id, u_key)
                        return data
        except Exception:
            continue

    return None
