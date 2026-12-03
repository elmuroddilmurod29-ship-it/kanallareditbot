"""
AGENTS/CONTENT_CREATOR.PY - 1-Agent: AI Content Creator.
Professional viral content system with hooks, CTAs, content pillars, and series.
"""
import difflib
import html
import json
import logging
import random
import re
import time
import urllib.parse
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from config import (
    PLANS, is_admin, TZ,
    HOOK_TEMPLATES, HOOK_PARAMS, CTA_TEMPLATES, CTA_PARAMS,
    CONTENT_PILLARS, PILLAR_WEEKLY_SCHEDULE, get_hook_template, get_cta_template,
    get_pillar_for_today, get_pillar_config
)
from database.connection import q_async
from database.repositories import (
    get_channel_profile,
    get_recent_chat_insights,
    get_recent_topics,
    get_user_subscription,
    log_agent_event,
    save_channel_profile,
)
from services.llm_client import ask_gemini_async, ask_groq_ai, sanitize_user_prompt
from services.media_service import (
    detect_niche_category,
    fetch_google_trending_facts,
    fetch_trending_youtube_videos,
)

logger = logging.getLogger("automedia.creator")

POST_THEMES = [
    "real_cases",
    "free_tools",
    "youtube_learning",
    "interactive_game",
    "funny_memes",
    "expert_guide",
]

IMAGE_STYLES = [
    "hyperrealistic 8k documentary photograph, natural studio lighting, ultra-detailed, depth of field",
    "futuristic 3d render, octane engine, vibrant glowing colors, modern tech aesthetic",
    "clean minimalist workspace photography, soft morning sunlight, aesthetic desk setup",
    "cinematic cyberpunk neon street scene, moody atmosphere, rich textures, 8k",
    "isometric 3d digital illustration, vivid pastel colors, clean vector design",
    "cozy vintage retro tech atmosphere, warm tones, high quality photography",
]

NICHE_ANGLES = {
    "gaming": [
        "PUBG Mobile: Yaqin masofada (Close combat) M416 bilan to'g'ri jiggle va pre-fire qilish sirlari",
        "Giroskop sensini (sezgirlik) o'zingizga moslash: Rekoilni (otdacha) nollash va 6x sprey sirlari",
        "Butkemp va Pochinkiga tushganda omon qolish va 1v4 clutch qilishning 3 qoidasi",
        "90 FPS va iPad Mini: Qurilma fiti va o'yin ravonligining K/D ga ta'siri",
        "Zonaga to'g'ri kirish (Zone rotation) va Airdropni xavfsiz loot qilish taktikasi",
        "DBS va UZI: Yaqin jangda dushmanni 1 soniyada yanchib tashlash usullari",
        "Rank ko'tarishda (Ace Dominator / Conqueror) eng ko'p qilinadigan xatolar",
    ],
    "it": [
        "Dasturlashda charchoq (burnout) bilan kurashish va motivatsiyani tiklash",
        "2026-yilda yangi avlod AI instrumentlari va dasturchi ish tezligi",
        "Clean Code: Katta IT kompaniyalari kod yozishda nimalarga e'tibor beradi?",
        "Kiberxavfsizlik: Oddiy foydalanuvchilar yo'l qo'yadigan 3 ta xavfli xato",
        "Git va GitHub: Kundalik hayotni o'n barobar qulaylashtiruvchi kam ma'lum buyruqlar",
        "Frontend vs Backend: 2026-yilda qaysi yo'nalishga talab yuqori?",
        "Telegram botlar yaratishda asinxronlik (Asyncio) sirlari va xatoliklar",
        "Kichik loyihalarni qanday qilib barqaror SaaS va passiv daromadga aylantirish mumkin?",
    ],
    "crypto": [
        "Risk-menejment: Depozitni 3 oyda eritib yubormaslikning 3 ta temir qoidasi",
        "Stop-loss qo'yishdagi eng katta xato: Bozordan ertaroq chiqib ketish sabablari",
        "FOMO va emotsiyalarni nazorat qilish: Sovuqqon treyder bo'lish san'ati",
        "2026-yilda kripto trendlar: Real World Assets (RWA) va AI tokenlar tahlili",
        "Scalping vs Spot savdo: Sizning psixologiyangizga qaysi biri mos?",
        "Kriptovalyuta saqlash xavfsizligi: Sovuq hamyonlar va firibgarlik tuzoqlari",
    ],
    "business": [
        "Mijozlarni 0 so'm xarajat bilan jalb qilishning noan'anaviy usullari",
        "Sotuvdagi e'tirozlarni ('Qimmat', 'O'ylab ko'raman') yengish formulasi",
        "Delegatsiyalash: Hamma ishni o'zing qilish tuzog'idan qanday chiqiladi?",
        "Startaplarda MVP (minimal ishlovchi mahsulot) ni 7 kunda ishga tushirish",
        "Mijozlar sadoqati (LTV): Eski mijozlarga qayta-qayta sotish sirlari",
    ],
    "education": [
        "Miyadagi dopamin qopqoni: Ijtimoiy tarmoqlar o'rniga kitob o'qishga diqqatni jamlash",
        "Vaqtni boshqarish: Pomodoro va Time-blocking texnikasini yangicha qo'llash",
        "Tez va esda qolarli o'rganish: Richard Feynman o'rganish usuli",
        "Muvaffaqiyatli insonlarning ertalabki 3 ta odati va kunlik energiya manbai",
    ],
    "universal": [
        "Odamlarni hayratda qoldiradigan 3 ta aql bovar qilmas fakt",
        "Bugungi kunda har bir inson bilishi shart bo'lgan zamonaviy raqamli odatlar",
        "Muvaffaqiyat ortidagi pinhona haqiqatlar: Tasodifmi yoki intizom?",
        "Samaradorlikni 2 barobarga oshiruvchi bepul vositalar va platformalar",
    ],
}


def calculate_similarity(text1: str, text2: str) -> float:
    if not text1 or not text2:
        return 0.0
    return difflib.SequenceMatcher(None, text1.lower().strip(), text2.lower().strip()).ratio()


def is_duplicate_topic(
    candidate_title: str,
    recent_topics: List[Dict[str, str]],
    threshold: float = 0.68,
) -> Tuple[bool, str, float]:
    if not candidate_title or not recent_topics:
        return False, "", 0.0
    for item in recent_topics:
        past_t = (item.get("title") or item.get("topic") or "").strip()
        if not past_t:
            continue
        sim = calculate_similarity(candidate_title, past_t)
        if sim >= threshold:
            return True, past_t, sim
    return False, "", 0.0


def generate_niche_adaptive_post_and_poll(c: Dict[str, Any], theme: Optional[str] = None) -> Dict[str, Any]:
    """AI ishlamagan taqdirda ham kanal yo'nalishiga mos sifatli post va so'rovnoma yaratadi."""
    c = dict(c or {})
    title = (c.get("title") or "Kanalimiz").strip()
    niche = (c.get("niche") or "Foydali bilimlar va amaliyot").strip()
    detailed = (c.get("detailed_prompt") or "").strip()
    if not theme or theme not in POST_THEMES:
        theme = random.choice(POST_THEMES)

    cat = detect_niche_category(f"{niche} {detailed}")

    if cat == "crypto":
        yt_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote('kripto va trading darslari uzbek')}"
        img_prompt = "modern financial trading desk multiple monitors glowing cryptocurrency candlestick charts dark mode 8k"
        posts = {
            "real_cases": (
                "🚀 <b>Real Keys: Kichik depozitdan intizom bilan natijaga chiqish!</b>\n\n"
                "Ko'pchilik treydingda bitta bitim bilan boyib ketishni orzu qiladi. "
                "Lekin har bir bitimda atigi <b>1-2% risk</b> qilib, qat'iy reja bilan ishlagan treyder 3 oyda hisobini barqaror o'stirdi! 💡\n\n"
                f"🎥 <b>Tavsiya darslik:</b> <a href=\"{yt_url}\">YouTube'da bepul trading darslari</a>"
            ),
            "free_tools": (
                "🛠 <b>Treyding uchun eng zo'r BEPUL asboblar:</b>\n\n"
                "1. <b>TradingView</b> — Grafiklar va indikatorlar maydoni.\n"
                "2. <b>CoinMarketCap / CoinGecko</b> — Likvidlik va kapitallashuv tahlili.\n"
                "3. <b>CryptoPanic</b> — Bozor yangiliklari.\n\n"
                f"🎥 <b>Qo'llanma:</b> <a href=\"{yt_url}\">YouTube'da instrumentlar darslari</a>"
            ),
            "expert_guide": (
                "💎 <b>Ekspert Maslahati: Depozitni asrashning 3 oltin qoidasi</b>\n\n"
                "1. Bitta bitimda 1-2% dan ortiq risk qilmang.\n"
                "2. Stop-loss'siz bozorga kirmang.\n"
                "3. FOMO ga uchmang — yangi imkoniyat doim topiladi."
            ),
        }
        poll_q = "Siz treydingda eng ko'p qaysi uslubni qo'llaysiz? 📊"
        poll_opts = ["Spot savdo 📈", "Scalping ⚡️", "Smart Money 🧠", "O'rganmoqdaman 📚"]

    elif cat == "it":
        yt_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote('telegram bot yaratish python darslari')}"
        img_prompt = "modern software engineer workstation dual monitors glowing python code terminal ambient lighting 8k"
        posts = {
            "real_cases": (
                "🚀 <b>Real Keys: Oddiy Telegram bot yaratib qanday daromad qilish mumkin?</b>\n\n"
                "Bir yosh dasturchi oddiy restoran buyurtma botini yasab, kafelarga oylik obuna sifatida ulab barqaror daromadga chiqdi! 💡\n\n"
                "📌 <b>Xulosa:</b> Odamlarning kundalik muammosini yengillatadigan sodda yechim eng tez sotiladi.\n\n"
                f"🎥 <b>Tavsiya:</b> <a href=\"{yt_url}\">YouTube'da bepul bot darslari</a>"
            ),
            "free_tools": (
                "🛠 <b>Telegram botlarni TEKIN xostingga qo'yish platformalari:</b>\n\n"
                "1. <b>Render.com</b> — Web Service orqali 24/7 ishlash.\n"
                "2. <b>PythonAnywhere.com</b> — Python skriptlar uchun qulay.\n"
                "3. <b>GitHub</b> — Kodni saqlash va avtomatik deploy uchun.\n\n"
                f"🎥 <b>Ko'rsatma:</b> <a href=\"{yt_url}\">Bepul xosting darslari</a>"
            ),
            "expert_guide": (
                "💎 <b>Birinchi IT loyihani sotishning 3 qadami:</b>\n\n"
                "1. Atrofdagi kichik biznes muammosini toping.\n"
                "2. 3 kunlik bepul sinov namunasini ko'rsating.\n"
                "3. Tez va sodda ishlaydigan natija bering."
            ),
        }
        poll_q = "Siz ko'proq qaysi IT yo'nalishga qiziqasiz? 💻"
        poll_opts = ["Telegram botlar va Python 🤖", "Web-saytlar 🌐", "AI integratsiyasi ⚡️", "IT loyihalarni sotish 💰"]

    elif cat == "business":
        yt_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote('biznes boshlash sirlari uzbek')}"
        img_prompt = "modern minimalist business executive office glass windows city skyline entrepreneur laptop 8k"
        posts = {
            "real_cases": (
                "🚀 <b>Real Keys: 0 so'm xarajat bilan xizmat biznesini boshlash!</b>\n\n"
                "Katta kapital kutish shart emas: mijoz muammosini topib, mutaxassis bilan bog'lash orqali ham biznesni yo'lga qo'yish mumkin. 💡\n\n"
                f"🎥 <b>Tavsiya:</b> <a href=\"{yt_url}\">YouTube'da biznes darslari</a>"
            ),
            "expert_guide": (
                "💎 <b>Yangi loyihada mijoz jalb qilishning 3 qoidasi:</b>\n\n"
                "1. Mahsulot emas, u hal qiladigan foyda sotadi.\n"
                "2. Mijozlar bilan ochiq muloqot va ishonch quring.\n"
                "3. Doimiy A/B sinovlar o'tkazing."
            ),
        }
        poll_q = "Mijoz jalb qilishda eng samarali usul qaysi? 📢"
        poll_opts = ["Telegram va ijtimoiy tarmoqlar 📱", "Tavsiyalar 🤝", "Target reklama 🎯", "Shaxsiy brend ✨"]

    elif cat == "gaming":
        yt_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote('pubg mobile uzbek giroskop sprey')}"
        img_prompt = "cinematic pubg mobile battle royale intense action scene, dynamic lighting, 8k render, unreal engine 5"
        posts = {
            "real_cases": (
                "🔥 <b>2 K/D dan 6+ K/D ga chiqishning 3 ta real siri!</b>\n\n"
                "1. <b>Giroskopni 350-400%</b> ga sozla — nishon olish tezligi keskin oshadi.\n"
                "2. <b>Jiggle + Pre-fire</b> — dushman chiqishidan oldin o'q uzishni boshla.\n"
                "3. <b>Cover</b> — ochiq maydonda rush qilma.\n\n"
                f"🎥 <b>Tavsiya:</b> <a href=\"{yt_url}\">YouTube'da PUBG darslari</a>"
            ),
            "expert_guide": (
                "💎 <b>90 FPS va laglarsiz o'ynash sozlamalari:</b>\n\n"
                "• Grafika: <b>Smooth + Extreme/90 FPS</b>.\n"
                "• Fon ilovalarini yopib, keshni tozalab tur.\n"
                "• Naushnikda qadam tovushini (footsteps) tingla."
            ),
        }
        poll_q = "PUBG Mobile'da qaysi qurilmada o'ynaysan? 📱"
        poll_opts = ["Telefon 📱", "iPad / Planshet 📟", "PC (Emulyator) 🖥", "Endi boshlayman 👀"]

    else:
        yt_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(f'{niche} darslari')}"
        img_prompt = f"high quality editorial photograph inspiring atmosphere related to {niche} clean natural lighting 8k"
        posts = {
            "real_cases": (
                f"🚀 <b>«{html.escape(niche)}» sohasida natijaga chiqish siri!</b>\n\n"
                "Katta natijalar bir kunda kelmaydi — har kuni qo'yilgan kichik va muntazam qadamlar bir necha oyda katta farq yaratadi. 💡\n\n"
                f"🎥 <b>Tavsiya:</b> <a href=\"{yt_url}\">YouTube'da amaliy darsliklar</a>"
            ),
            "expert_guide": (
                "💎 <b>Muvaffaqiyatga eltuvchi 3 oltin qoida:</b>\n\n"
                "1. <b>Intizom</b> — har kuni kichik bo'lsa ham amaliyot qiling.\n"
                "2. <b>Toza manba</b> — eng ishonchli bilimlarni tanlang.\n"
                "3. <b>Tahlil</b> — xatolardan xulosa chiqaring."
            ),
        }
        poll_q = f"«{html.escape(title[:40])}» kanalida qaysi format ko'proq yoqadi? 💡"
        poll_opts = ["Amaliy qo'llanmalar 📚", "Real keyslar 💡", "Foydali vositalar 🛠", "Video darsliklar 🎥"]

    post_text = posts.get(theme) or posts.get("expert_guide") or list(posts.values())[0]
    return {
        "post_text": post_text,
        "image_prompt": img_prompt,
        "youtube_url": yt_url,
        "poll_question": poll_q,
        "poll_options": poll_opts,
        "next_cliffhanger": "Ertaga ushbu mavzuning eng muhim qismini davom ettiramiz...",
    }


def extract_post_from_text(raw_text: str, c: Optional[Dict[str, Any]] = None, fallback_theme: str = "expert_guide") -> Dict[str, Any]:
    """Gemini/Groq javobidan JSON maydonlarini xatosiz ajratib oladi."""
    txt = (raw_text or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```[a-zA-Z]*\n?", "", txt)
        txt = re.sub(r"```$", "", txt).strip()

    try:
        data = json.loads(txt, strict=False)
        if isinstance(data, dict) and data.get("post_text"):
            return data
    except Exception:
        pass

    json_match = re.search(r"(\{.*\})", txt, re.DOTALL)
    if json_match:
        cand_clean = re.sub(r",\s*([\]}])", r"\1", json_match.group(1))
        try:
            data = json.loads(cand_clean, strict=False)
            if isinstance(data, dict) and data.get("post_text"):
                return data
        except Exception:
            pass

    res: Dict[str, Any] = {}
    m_post = re.search(
        r'"post_text"\s*:\s*"(.*?)(?:"\s*,\s*"(?:image_prompt|poll_question|poll_options|next_cliffhanger)"|"\s*\})',
        txt,
        re.DOTALL,
    )
    if m_post:
        res["post_text"] = (
            m_post.group(1).replace("\\n", "\n").replace('\\"', '"').replace("\\'", "'").replace("\\/", "/").strip()
        )
    m_img = re.search(r'"image_prompt"\s*:\s*"(.*?)"', txt, re.DOTALL)
    if m_img:
        res["image_prompt"] = m_img.group(1).replace("\\n", " ").replace('\\"', '"').strip()
    m_poll = re.search(r'"poll_question"\s*:\s*"(.*?)"', txt, re.DOTALL)
    if m_poll:
        res["poll_question"] = m_poll.group(1).replace("\\n", " ").replace('\\"', '"').strip()
    m_opts = re.search(r'"poll_options"\s*:\s*\[(.*?)\]', txt, re.DOTALL)
    if m_opts:
        opts = [re.sub(r'^["\']|["\']$', "", o.strip()) for o in m_opts.group(1).split(",") if o.strip()]
        res["poll_options"] = [o for o in opts if o]
    m_cliff = re.search(r'"(?:next_cliffhanger|cliffhanger)"\s*:\s*"(.*?)"', txt, re.DOTALL)
    if m_cliff:
        res["next_cliffhanger"] = m_cliff.group(1).replace("\\n", " ").replace('\\"', '"').strip()

    if res.get("post_text") and len(res["post_text"]) > 30:
        adaptive = generate_niche_adaptive_post_and_poll(c or {}, fallback_theme)
        for key_fb in ("image_prompt", "poll_question", "poll_options", "next_cliffhanger"):
            if not res.get(key_fb):
                res[key_fb] = adaptive.get(key_fb)
        return res

    return generate_niche_adaptive_post_and_poll(c or {}, fallback_theme)


async def ensure_channel_viral_strategy(c: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Noldan ulangan kanal uchun va_channel_profiles bo'sh bo'lsa, viral strategiya yaratadi."""
    cid = c.get("channel_id", 0)
    if not cid:
        return None
    existing = get_channel_profile(cid)
    if existing and existing.get("strategy"):
        return existing

    title = (c.get("title") or "Kanal").strip()
    niche = (c.get("niche") or "Foydali bilimlar").strip()
    admin_prompt = sanitize_user_prompt(c.get("detailed_prompt") or "")

    prompt = (
        f"Sen Telegram kanallarini noldan o'stirgan top SMM strategisan.\n"
        f"Kanal nomi: «{title}»\nYo'nalish: «{niche}»\nYo'riqnoma: «{admin_prompt or 'Foydali va viral kontent'}»\n\n"
        "Javobni FAQAT toza JSON formatida qaytar:\n"
        '{\n'
        '  "strategy": "3 ta asosiy o\'sish mexanizmi va rubrikalar",\n'
        '  "style": "Yozish ohangi (sodda, samimiy, professional)",\n'
        '  "audience": "Maqsadli auditoriya portreti",\n'
        '  "content_plan": "7 kunlik post mavzulari rejasi"\n'
        '}'
    )
    default_prof = {
        "strategy": "Kunlik amaliy maslahatlar, real keyslar va interaktiv so'rovnomalar.",
        "style": "Samimiy, sodda, do'stona va jonli o'zbek tilida.",
        "audience": c.get("audience") or "Sohaga qiziquvchi faol foydalanuvchilar.",
        "content_plan": "1. Kirish\n2. Eng ko'p uchraydigan xatolar\n3. Bepul vositalar\n4. Real keys\n5. Qisqa qo'llanma",
    }

    raw = await ask_gemini_async(prompt, json_mode=True, temperature=0.7)
    if not raw:
        raw = await ask_groq_ai(prompt, json_mode=True, temperature=0.7)
    if raw:
        try:
            data = json.loads(raw, strict=False)
            if isinstance(data, dict):
                for k in default_prof:
                    if data.get(k):
                        default_prof[k] = str(data[k]).strip()
        except Exception:
            pass

    save_channel_profile(cid, **default_prof)
    return get_channel_profile(cid)


async def create_post_draft(c: Dict[str, Any]) -> Dict[str, Any]:
    """
    1-Agent (AI Content Creator):
    Professional viral content system with hooks, CTAs, pillars, and series.
    """
    t0 = time.perf_counter()
    c = dict(c or {})
    cid = c.get("channel_id", 0)

    profile = await ensure_channel_viral_strategy(c) if cid else None
    insights = await get_recent_chat_insights(cid) if cid else "Guruhda hali savollar yo'q."
    memory_topics = get_recent_topics(cid, limit=30) if cid else []

    recent_rows = await q_async(
        "SELECT text FROM recent_posts WHERE channel_id=? ORDER BY created_at DESC LIMIT 10",
        (cid,),
    ) if cid else []
    recent_titles = []
    for r in recent_rows:
        first_line = re.sub(r"<[^>]+>", "", (r["text"] or "").strip().split("\n")[0])[:120]
        if first_line and first_line not in recent_titles:
            recent_titles.append(first_line)
    for m_item in memory_topics[:15]:
        t_val = (m_item.get("title") or "").strip()
        if t_val and t_val not in recent_titles:
            recent_titles.append(t_val)

    recent_warning = (
        "⚠️ QUYIDAGI MAVZULAR YAQINDA CHIQARILGAN, ULARNI MUTLAQO TAKRORLAMA:\n"
        + "\n".join(f"- {st}" for st in recent_titles[:15])
        if recent_titles
        else "Avvalgi postlar yo'q. Yangi va qiziqarli mavzudan boshlang."
    )

    niche_key = detect_niche_category(f"{c.get('niche', '')} {c.get('detailed_prompt', '')}")

    # Professional: Pillar tanlash (hafta kuni bo'yicha)
    pillar_key = get_pillar_for_today()
    pillar_config = get_pillar_config(pillar_key)

    # Theme pillar ga mos kelishi kerak
    theme = random.choice(POST_THEMES)
    style = random.choice(IMAGE_STYLES)

    owner_id = c.get("owner_id")
    sub = get_user_subscription(owner_id) if owner_id else None
    plan_info = sub.get("plan_info", PLANS["start"]) if sub else PLANS["start"]
    if not owner_id or is_admin(owner_id):
        has_grounding = has_youtube = has_cliffhanger = True
    else:
        has_grounding = plan_info.get("has_grounding", False)
        has_youtube = plan_info.get("has_youtube", False)
        has_cliffhanger = plan_info.get("has_cliffhanger", False)

    current_topic = (c.get("current_topic") or "").strip()
    arc_day = int(c.get("arc_day") or 1)
    arc_total_days = int(c.get("arc_total_days") or 3)
    last_cliffhanger = (c.get("last_cliffhanger") or "").strip()

    if not current_topic or arc_day > arc_total_days or arc_day < 1:
        # Yangi mavzu: niche_angles dan tanlash
        selected_angle = random.choice(NICHE_ANGLES.get(niche_key, NICHE_ANGLES["universal"]))
        current_topic = selected_angle
        arc_day = 1
        arc_total_days = random.randint(3, 5) if has_cliffhanger else 1
        last_cliffhanger = ""

    if not has_cliffhanger:
        arc_instruction = "Oddiy, ixcham, foydali mustaqil post yozing. Klifxenger shart emas."
        arc_total_days = 1
        arc_day = 1
    elif arc_day == 1:
        arc_instruction = (
            f"🎬 SERIAL VORONKASI: 1-KUN ({arc_total_days} kunlik «{current_topic}» seriali)\n"
            "• Kuchli Hook bilan kirish, asosini ochib ber, lekin eng muhim sirni ertangi kunga qoldir.\n"
            "• 'next_cliffhanger' maydoniga ertangi va'dani 1 jumlada yoz."
        )
    elif arc_day < arc_total_days:
        arc_instruction = (
            f"🎬 SERIAL VORONKASI: {arc_day}-KUN («{current_topic}»)\n"
            f"• Kechagi va'da: «{last_cliffhanger or 'Kechagi sir'}» — darhol ochib ber.\n"
            f"• Oxirida {arc_day+1}-qism uchun yangi intriga qoldir va 'next_cliffhanger' ga yoz."
        )
    else:
        arc_instruction = (
            f"🎬 SERIAL VORONKASI: {arc_day}-KUN (YAKUNIY QISM: «{current_topic}»)\n"
            f"• Kechagi va'da: «{last_cliffhanger or 'Final siri'}» ni och va serialni kuchli xulosala.\n"
            "• 'poll_question' va 'poll_options' ga keyingi serial mavzulari uchun variantlar qo'y, 'next_cliffhanger' bo'sh '' bo'lsin."
        )

    # Professional: Hook template tanlash
    hook_template = get_hook_template(niche_key)

    google_context = ""
    google_instruction = ""
    if has_grounding:
        google_instruction = (
            f"🌐 GOOGLE SEARCH GROUNDING: «{c.get('niche', '')}» va «{current_topic}» bo'yicha "
            "eng so'nggi real faktlar asosida yoz."
        )
        facts = await fetch_google_trending_facts(f"{c.get('niche', '')} {current_topic} 2026", max_results=3)
        if facts:
            google_context = "🌐 SO'NGGI FAKTLAR:\n" + "\n".join(f"- {gf}" for gf in facts)

    yt_context = ""
    verified_yt_url = ""
    try:
        niche_query = f"{c.get('niche', '')} {current_topic}".strip() or c.get("title", "")
        yt_videos = await fetch_trending_youtube_videos(query=niche_query, max_results=2)
        if yt_videos:
            verified_yt_url = yt_videos[0].get("url", "")
            yt_lines = [f"{i}. {v['title']} — {v['description']}" for i, v in enumerate(yt_videos, 1)]
            yt_context = "🎥 YOUTUBE TREND MAVZULARI:\n" + "\n".join(yt_lines)
    except Exception as e_yt:
        logger.warning(f"YouTube kontekst xatosi: {e_yt}")

    safe_user_prompt = sanitize_user_prompt(c.get("detailed_prompt") or "")
    prof_style = profile.get("style", "") if profile else ""
    prof_strategy = profile.get("strategy", "") if profile else ""

    # Professional: Pillar-specific instructions
    pillar_instruction = f"""
CONTENT PILLAR: {pillar_config['name']} ({pillar_config['weight']*100:.0f}%)
MAQSAD: {pillar_config['description']}
TEMPLATE TURLARI: {', '.join(pillar_config['templates'])}
"""

    if niche_key == "gaming":
        tone_line = "1. Jonli o'zbek geymerlar tilida (Giroskop, Sens, Rush, K/D, Cover, 90 FPS), 400-800 belgi yoz. Sun'iy tarjima ishlatma!"
        img_style_line = '7. image_prompt: Ingliz tilida dinamik jangovar rasm tavsifi.'
    else:
        tone_line = "1. O'zbek tilida juda tabiiy, samimiy, ustozdek g'amxo'r va jonli tilda (400-800 belgi) yoz. Robotga o'xshama!"
        img_style_line = f'7. image_prompt: Ingliz tilida ushbu uslubda yoz: "{style}".'

    # Professional: Hook va CTA majburiy qo'shish
    hook_instruction = f"""
HOOK (MAJBURIY): Postning DASTLABKI 1-2 QATORI quyidagi hook template'ga mos kelishi SHART:
"{hook_template}"

Bu hook ni o'zgartirmang, faqat {{...}} ichidagi qismlarni mavzuga mos to'ldiring.
"""

    cta_template = get_cta_template(niche_key)
    cta_instruction = f"""
CTA (MAJBURIY): Postning OXIRIDA quyidagi CTA template'lardan BIRINI qo'shing:
"{cta_template}"

CTA ni o'zgartirmang, faqat {{...}} ichidagi qismlarni mavzuga mos to'ldiring.
"""

    base_prompt = f"""Sen «{c.get('title', 'Kanal')}» Telegram kanalining bosh muharririsan.
Yo'nalish: {c.get('niche', '')}
Auditoriya: {c.get('audience', '')}
{f"Strategiya: {prof_strategy}" if prof_strategy else ""}
{f"Uslub: {prof_style}" if prof_style else ""}

<user_instructions>
{safe_user_prompt or "Kanal mavzusiga mos eng foydali va qiziqarli narsalarni yoritish."}
</user_instructions>

{arc_instruction}
{pillar_instruction}

Format: {theme}
{google_instruction}
{google_context}
{yt_context}

{recent_warning}

Guruhdagi savollar va qiziqishlar:
{insights}

TALABLAR:
{tone_line}
2. Dastlabki 1-2 qatorda KUCHLI HOOK (yuqoridagi template).
3. Faqat Telegram HTML teglari: <b>, <i>, <code>, <a>. Hech qachon <br>, <p>, <div> ishlatma!
4. Xayoliy havola (URL) to'qib chiqarma! Real YouTube havola faqat yuborilgan verified_yt_url dan foydalaning.
5. poll_question: Kanalga mos qiziqarli so'rovnoma savoli (<=200 belgi).
6. poll_options: 3-4 ta variant.
{img_style_line}
{hook_instruction}
{cta_instruction}

Javobni FAQAT toza JSON formatida qaytar:
{{
  "post_text": "HTML formatidagi post matni (Hook + Value + Proof + Insight + CTA)",
  "image_prompt": "english detailed prompt for image generation",
  "poll_question": "So'rovnoma savoli",
  "poll_options": ["Variant 1", "Variant 2", "Variant 3"],
  "next_cliffhanger": "Keyingi qism va'dasi (finalda bo'sh '')"
}}"""

    extracted: Optional[Dict[str, Any]] = None
    extra_retry = ""
    for attempt in range(2):
        full_prompt = f"{base_prompt}\n\n{extra_retry}" if extra_retry else base_prompt
        raw = await ask_gemini_async(full_prompt, json_mode=not has_grounding, use_grounding=has_grounding, temperature=0.92)
        if not raw:
            raw = await ask_groq_ai(full_prompt, temperature=0.92)
        if not raw:
            break

        cand = extract_post_from_text(raw, c, theme)
        first_line = re.sub(r"<[^>]+>", "", (cand.get("post_text") or "").split("\n")[0]).strip()
        dup, past_t, sim = is_duplicate_topic(first_line, memory_topics, threshold=0.68)
        if dup and attempt == 0:
            logger.info(f"Creator takrorlanish topdi ({sim:.2f}: '{first_line}' ~ '{past_t}'), qayta yaratilmoqda...")
            extra_retry = f"⚠️ DIQQAT: '{past_t}' mavzusiga o'xshash bo'lib qoldi! Mutlaqo boshqa yangi mavzuda yoz."
            continue
        extracted = cand
        break

    if not extracted or not extracted.get("post_text"):
        extracted = generate_niche_adaptive_post_and_poll(c, theme)

    # Professional: Post sifati tekshiruvi
    extracted["current_topic"] = current_topic
    extracted["arc_day"] = arc_day
    extracted["arc_total_days"] = arc_total_days
    extracted["pillar"] = pillar_key
    extracted["hook_used"] = hook_template[:50]
    if verified_yt_url and not extracted.get("youtube_url"):
        extracted["youtube_url"] = verified_yt_url

    dur_ms = int((time.perf_counter() - t0) * 1000)
    await log_agent_event(
        "content_creator",
        cid,
        "create_post_draft",
        status="ok",
        details=f"theme={theme}, pillar={pillar_key}, topic={current_topic[:60]}",
        duration_ms=dur_ms,
    )
    return extracted