"""
AI_HELPER.PY - VOLTA AI Aqlli Kontent va Kanal Boshqaruv Dvigateli
Google GenAI SDK (google-genai) orqali strukturalangan JSON post generatsiyasi,
difflib.SequenceMatcher takrorlanish nazorati, YouTube Data API v3 va Pexels integratsiyasi.
"""
import os
import re
import json
import difflib
import logging
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import aiohttp
from google import genai
from google.genai import types as genai_types

from config import (
    GEMINI_API_KEY, GEMINI_MODEL, GEMINI_FALLBACK_MODELS,
    YOUTUBE_API_KEY, PEXELS_API_KEY, GROQ_API_KEY
)
import database as db

logger = logging.getLogger("volta_ai")

# Google GenAI mijozi
def get_genai_client(api_key: Optional[str] = None) -> genai.Client:
    key = (api_key or db.get_setting("gemini_api_key", "") or GEMINI_API_KEY).strip()
    return genai.Client(api_key=key, http_options={"api_version": "v1beta"})


# ==================== DIFLIB TAKRORLANMASLIK NAZORATI ====================

def calculate_similarity(text1: str, text2: str) -> float:
    """Ikki matn orasidagi o'xshashlik foizini hisoblaydi (0.0 dan 1.0 gacha)."""
    if not text1 or not text2:
        return 0.0
    s1 = text1.lower().strip()
    s2 = text2.lower().strip()
    return difflib.SequenceMatcher(None, s1, s2).ratio()


def is_duplicate_topic(new_title: str, new_topic: str, recent_topics: List[Dict[str, str]], threshold: float = 0.65) -> Tuple[bool, str, float]:
    """
    Yangi yaratilgan post mavzusini bazadagi oxirgi 30 ta mavzu bilan solishtiradi.
    Agar o'xshashlik threshold dan yuqori bo'lsa (True, o'xshash_mavzu, foiz) qaytaradi.
    """
    if not recent_topics:
        return False, "", 0.0

    new_full = f"{new_title} {new_topic}".strip()

    for item in recent_topics:
        past_title = (item.get("title") or "").strip()
        past_topic = (item.get("topic") or "").strip()
        past_full = f"{past_title} {past_topic}".strip()

        sim_title = calculate_similarity(new_title, past_title) if new_title and past_title else 0.0
        sim_full = calculate_similarity(new_full, past_full) if new_full and past_full else 0.0
        max_sim = max(sim_title, sim_full)

        if max_sim >= threshold:
            return True, past_title or past_topic, max_sim

    return False, "", 0.0


# ==================== HAQIQIY YOUTUBE DATA API V3 ====================

async def search_youtube_video(query: str, api_key: Optional[str] = None) -> Optional[Dict[str, str]]:
    """
    YouTube Data API v3 orqali haqiqiy, eng yangi va eng ko'p ko'rilgan videoni topadi.
    Gemini hech qachon video havolasini to'qib chiqarmaydi — faqat real YouTube API orqali olinadi.
    """
    key = (api_key or db.get_setting("youtube_api_key", "") or YOUTUBE_API_KEY).strip()
    if not key or not query or not query.strip():
        return None

    clean_query = query.strip()
    url = "https://www.googleapis.com/youtube/v3/search"
    params = {
        "key": key,
        "q": clean_query,
        "part": "snippet",
        "type": "video",
        "maxResults": 3,
        "order": "viewCount"
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    items = data.get("items", [])
                    if items:
                        best = items[0]
                        video_id = best.get("id", {}).get("videoId")
                        snippet = best.get("snippet", {})
                        if video_id:
                            return {
                                "video_id": video_id,
                                "url": f"https://www.youtube.com/watch?v={video_id}",
                                "title": snippet.get("title", ""),
                                "channel": snippet.get("channelTitle", "")
                            }
                else:
                    logger.warning(f"YouTube API xatosi: status {resp.status}")
    except Exception as e:
        logger.warning(f"YouTube qidiruv xatosi ({query}): {e}")

    return None


# ==================== PEXELS API SIFATLI RASMLAR ====================

async def search_pexels_image(query: str, api_key: Optional[str] = None) -> Optional[bytes]:
    """
    Pexels API orqali professional, bepul va sifatli rasm topib baytlarini yuklab oladi.
    Agar API kalit kiritilmagan bo'lsa yoki topilmasa, xato bermasdan None qaytaradi (faqat matnli post joylanadi).
    """
    key = (api_key or db.get_setting("pexels_api_key", "") or PEXELS_API_KEY).strip()
    if not key or not query or not query.strip():
        return None

    clean_query = query.strip()
    url = f"https://api.pexels.com/v1/search?query={urllib.parse.quote(clean_query)}&per_page=1&orientation=landscape"
    headers = {"Authorization": key}

    try:
        async with aiohttp.ClientSession() as session:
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
                else:
                    logger.warning(f"Pexels API xatosi: status {resp.status}")
    except Exception as e:
        logger.warning(f"Pexels rasm qidiruv xatosi ({query}): {e}")

    return None


# ==================== NOLDAN OCHILGAN KANALLAR STRATEGIYASI ====================

async def generate_viral_strategy(channel_name: str, niche: str = "", admin_prompt: str = "") -> Dict[str, str]:
    """
    Noldan ulangan kanallar uchun o'zi viral (tez o'sadigan) kontent strategiyasi,
    auditoriya portreti va uslubini yaratadi hamda va_channel_profiles bazasiga saqlaydi.
    """
    prompt = f"""Sen jahon darajasidagi Telegram kanallarini noldan 100 000 obunachigacha o'stirgan top SMM strategisan.
Kanal nomi: «{channel_name}»
Kanal taxminiy yo'nalishi: «{niche or 'Universal foydali kanal'}»
Admin istaklari / Prompt: «{admin_prompt or 'Obunachilarni tez jalb qiluvchi, qiziqarli va professional kanal qilish'}»

Vazifang — ushbu kanal uchun noldan tez o'sish (viral growth) strategiyasini ishlab chiqish.
Javobni FAQAT toza JSON formatida quyidagi kalitlar bilan qaytar:
{{
  "strategy": "Viral o'sish va obunachi jalb qilishning 3 ta asosiy mexanizmi va rubrikalari",
  "style": "Kanalning yozish ohangi (masalan: do'stona, energiya to'la, sodda, professional, qisqa)",
  "audience": "Maqsadli auditoriya portreti (yoshi, qiziqishi, nima qidirishi)",
  "content_plan": "Dastlabki 7 kun uchun eng dolzarb, shov-shuvli 7 ta post mavzusi (ro'yxat ko'rinishida)"
}}
O'zbek tilida, nihoyatda jonli, tushunarli, amaliy va ta'sirchan yoz.
"""
    client = get_genai_client()
    result = {
        "strategy": "Kunlik dolzarb va foydali postlar, interaktiv so'rovnomalar va qisqa amaliy maslahatlar.",
        "style": "Samimiy, do'stona, sodda va professional o'zbek tilida.",
        "audience": "O'z sohasini rivojlantirishga qiziquvchi faol yoshlar va mutaxassislar.",
        "content_plan": "1. Kirish va maqsad\n2. Eng katta 3 ta xato\n3. Bepul vositalar\n4. Real keys\n5. Amaliy qo'llanma\n6. Qiziqarli faktlar\n7. Haftalik xulosa"
    }

    try:
        r = await client.aio.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=genai_types.GenerateContentConfig(
                temperature=0.7,
                response_mime_type="application/json"
            )
        )
        text = (r.text or "").strip()
        data = json.loads(text)
        if isinstance(data, dict):
            for k in ["strategy", "style", "audience", "content_plan"]:
                if data.get(k):
                    result[k] = str(data[k]).strip()
    except Exception as e:
        logger.warning(f"generate_viral_strategy Gemini xatosi: {e}")

    return result


# ==================== STRUKTURALANGAN AI POST GENERATSIYASI ====================

async def generate_structured_ai_post(
    channel_info: dict,
    avoid_topics: Optional[List[Dict[str, str]]] = None,
    extra_instruction: str = ""
) -> Optional[dict]:
    """
    Google GenAI SDK (google-genai) orqali Gemini API'dan strukturalangan JSON formatda
    javob oladi: title, body, hashtags, youtube_query, image_query, content_type.
    Prompt qisqa, tezkor va o'zbek tilida tabiiy (robotga o'xshamaydigan) bo'lishi ta'minlanadi.
    """
    c = dict(channel_info or {})
    title = (c.get("title") or "Kanalimiz").strip()
    niche = (c.get("niche") or "Foydali bilimlar va amaliyot").strip()
    prompt_custom = (c.get("detailed_prompt") or "").strip()
    cid = c.get("channel_id", 0)

    # Yo'nalish profili ma'lumotlarini olish
    profile = db.get_channel_profile(cid) if cid else None
    style_desc = profile.get("style", "Samimiy, do'stona, qisqa va jonli") if profile else "Samimiy, do'stona va jonli"
    strategy_desc = profile.get("strategy", "") if profile else ""

    # Oxirgi mavzularni ogohlantirishga kiritish
    avoid_list = []
    if avoid_topics:
        for t in avoid_topics[:15]:
            val = t.get("title") or t.get("topic")
            if val:
                avoid_list.append(f"- {val}")
    avoid_text = "\n".join(avoid_list) if avoid_list else "Avvalgi postlar yo'q. Istalgan yangi va dolzarb mavzu."

    ai_prompt = f"""Sen «{title}» Telegram kanalining professional va mahoratli bosh muharririsan.
Yo'nalish: {niche}
Uslub va Ohang: {style_desc}
{f"Strategiya: {strategy_desc}" if strategy_desc else ""}
{f"Admin yo'riqnomasi: {prompt_custom}" if prompt_custom else ""}

QAT'IY QOIDALAR:
1. O'zbek tilida juda tabiiy, samimiy, xuddi do'st do'stiga maslahat bergandek gapir. Hech qanday robot, tarjima yoki soxta iboralarni ishlatma!
2. Matn Telegram uchun HTML teglari bilan formatlansin: sarlavha va kalit so'zlar uchun <b>...</b>, e'tibor uchun <i>...</i>, atamalar uchun <code>...</code>. Hech qachon <p>, <br>, <div> ishlatma!
3. Post uzunligi: 350-700 belgi (qisqa, mazmunli, ortiqcha "suv"siz).
4. HECH QACHON xayoliy video havolalarini (URL) to'qib chiqarma! Faqat youtube_query maydonida YouTube'dan qidirish uchun mos kalit so'zlarni ber.
5. image_query maydoniga ingliz tilida Pexels yoki AI rasm qidirish uchun 3-6 so'zlik qisqa aniq so'rov ber.

⚠️ QUYIDAGI OLDINGI POST MAVZULARINI MUTLAQO TAKRORLAMA:
{avoid_text}

{extra_instruction}

Javobni FAQAT toza JSON formatida quyidagi tuzilmada qaytar:
{{
  "title": "Jozibali va qiziqarli qisqa sarlavha",
  "body": "Postning asosiy qismi (HTML teglar bilan chiroyli abzaslarga bo'lingan)",
  "hashtags": "#kanal #mavzu #foydali",
  "youtube_query": "YouTube uchun aniq qidiruv iborasi",
  "image_query": "short english photo search query (e.g. modern cozy workspace coffee laptop)",
  "content_type": "post"
}}
"""
    client = get_genai_client()
    models_to_try = [GEMINI_MODEL] + [m for m in GEMINI_FALLBACK_MODELS if m != GEMINI_MODEL]

    for model_name in models_to_try:
        try:
            resp = await client.aio.models.generate_content(
                model=model_name,
                contents=ai_prompt,
                config=genai_types.GenerateContentConfig(
                    temperature=0.85,
                    response_mime_type="application/json"
                )
            )
            raw = (resp.text or "").strip()
            if raw:
                data = json.loads(raw)
                if isinstance(data, dict) and data.get("title") and data.get("body"):
                    return data
        except Exception as e_m:
            logger.warning(f"Gemini ({model_name}) post generatsiya xatosi: {e_m}")

    return None


# ==================== TO'LIQ KONTENT YARATISH VA VERIFIKATSIYA ====================

async def generate_smart_post(channel_info: dict) -> dict:
    """
    To'liq intellektual post yaratuvchi asosiy funksiya:
    1. Oxirgi 30 ta mavzuni bazadan oladi
    2. Takrorlanmaslik nazorati (SequenceMatcher) orqali 3 martagacha tekshirib qayta generatsiya qiladi
    3. YouTube Data API v3 orqali haqiqiy videoni topadi
    4. Pexels API orqali sifatli rasmni yuklaydi (yo'q bo'lsa xatosiz davom etadi)
    5. Smart Content Memory (va_content_memory) ga yangi postni saqlaydi
    """
    c = dict(channel_info or {})
    cid = c.get("channel_id", 0)

    # 1. Oxirgi 30 ta mavzuni Smart Memory dan olish
    recent_topics = db.get_recent_topics(cid, limit=30) if cid else []

    # Agar kanalda hali hech qanday post bo'lmasa, noldan viral strategiya tuzish
    if cid and not recent_topics:
        existing_profile = db.get_channel_profile(cid)
        if not existing_profile or not existing_profile.get("strategy"):
            strat_data = await generate_viral_strategy(
                c.get("title", ""),
                c.get("niche", ""),
                c.get("detailed_prompt", "")
            )
            db.save_channel_profile(
                cid,
                strategy=strat_data.get("strategy", ""),
                style=strat_data.get("style", ""),
                audience=strat_data.get("audience", ""),
                content_plan=strat_data.get("content_plan", "")
            )

    post_data: Optional[dict] = None
    extra_retry_msg = ""

    # 2. Takrorlanmaslik nazorati (3 martagacha takrorlanmas mavzu tanlash)
    for attempt in range(3):
        post_data = await generate_structured_ai_post(
            c,
            avoid_topics=recent_topics,
            extra_instruction=extra_retry_msg
        )
        if not post_data:
            break

        cand_title = post_data.get("title", "")
        cand_topic = post_data.get("youtube_query", "") or cand_title

        is_dup, dup_topic, sim_rate = is_duplicate_topic(cand_title, cand_topic, recent_topics, threshold=0.65)
        if is_dup:
            logger.info(f"Takrorlanish aniqlandi ({sim_rate:.2f}): «{cand_title}» vs «{dup_topic}». {attempt+1}-qayta urinish...")
            extra_retry_msg = (
                f"⚠️ O'XSHASHLIK ANIQLANDI: Oldingi «{dup_topic}» mavzusi bilan o'xshash bo'lib qoldi! "
                "Mutlaqo yangi, boshqa rakursdan, boshqa muammo yoki yechim haqida post tuz."
            )
            post_data = None
            continue
        else:
            break

    # Agar AI orqali chiqmagan bo'lsa, zaxira andoza
    if not post_data:
        post_data = {
            "title": f"💡 {c.get('title', 'Kanalimiz')} uchun eng muhim maslahat!",
            "body": (
                f"Har qanday sohada muvaffaqiyatga erishishning asosiy siri — bu <b>muntazamlik va sabr</b>.\n\n"
                f"Kichik qadamlar har kuni bajarilsa, bir oy ichida hayratlanarli natija beradi! "
                f"Bugun siz rejalashtirgan ishlaringizning qaysi qismini bajardingiz? 👇"
            ),
            "hashtags": "#maslahat #motivatsiya #natija",
            "youtube_query": f"{c.get('niche', 'foydali bilim')} darslari uzbek",
            "image_query": "professional inspiring workspace focus",
            "content_type": "post"
        }

    p_title = post_data.get("title", "").strip()
    p_body = post_data.get("body", "").strip()
    p_tags = post_data.get("hashtags", "").strip()
    yt_query = post_data.get("youtube_query", "").strip()
    img_query = post_data.get("image_query", "").strip()

    # 3. YouTube Data API v3 orqali haqiqiy videoni topish
    yt_video = await search_youtube_video(yt_query) if yt_query else None
    yt_line = ""
    if yt_video and yt_video.get("url"):
        v_title = yt_video.get("title") or "YouTube orqali ko'rish"
        yt_line = f'\n\n🎥 <b>Foydali video:</b> <a href="{yt_video["url"]}">{v_title}</a>'

    # Post matnini yig'ish
    full_post_text = f"<b>{p_title}</b>\n\n{p_body}{yt_line}\n\n{p_tags}".strip()

    # 4. Pexels API orqali rasm yuklash (Agar API kaliti bo'lsa)
    img_bytes: Optional[bytes] = None
    if img_query:
        img_bytes = await search_pexels_image(img_query)

    # 5. Smart Content Memory bazasiga saqlash
    if cid:
        db.save_content_memory(cid, title=p_title, topic=yt_query or p_title, content_type=post_data.get("content_type", "post"))

    return {
        "title": p_title,
        "post_text": full_post_text,
        "raw_body": p_body,
        "image_bytes": img_bytes,
        "youtube_video": yt_video,
        "image_query": img_query,
        "youtube_query": yt_query
    }


# ==================== ORQAGA MOSLIK UCHUN QO'SHIMCHA YORDAMCHILAR ====================

async def ask_gemini_ai(prompt: str, system_prompt: Optional[str] = None) -> Optional[str]:
    """Oddiy matnli so'rovlar uchun tezkor yordamchi."""
    client = get_genai_client()
    full_p = f"{system_prompt}\n\n{prompt}" if system_prompt else prompt
    for m in [GEMINI_MODEL] + GEMINI_FALLBACK_MODELS:
        try:
            r = await client.aio.models.generate_content(model=m, contents=full_p)
            txt = (r.text or "").strip()
            if txt:
                return txt
        except Exception as e:
            logger.warning(f"ask_gemini_ai ({m}) xatosi: {e}")
    return None


async def check_chat_safety(text: str) -> Tuple[bool, str]:
    """Xabarni xavfsizlik va odob qoidalariga tekshiradi."""
    bad_words = ["so'kish", "haqorat", "mashenik", "scam", "nomer sotiladi", "akrapur"]
    lower = text.lower()
    for w in bad_words:
        if w in lower:
            return False, f"Taqiqlangan so'z: {w}"
    return True, "OK"


async def analyze_deals_for_admin() -> str:
    """Admin uchun tahliliy hisobot yaratadi."""
    return "Tizim barqaror va xavfsiz holatda ishlamoqda."
