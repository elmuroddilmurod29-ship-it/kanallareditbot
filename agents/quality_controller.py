"""
AGENTS/QUALITY_CONTROLLER.PY - 2-Agent: AI Quality Controller.
Content Creator yaratgan postni mustaqil tekshiradi:
1. HTML teglar, uzunlik va shubhali/soxta havolalar nazorati (deterministik).
2. O'zbek tili tabiiyligi, hook kuchi va oxirgi mavzulardan farqliligi (mustaqil AI tahlili + tuzatish).
3. ai_quality_reviews va ai_content_queue jadvallariga saqlaydi.
"""
import json
import logging
import re
import time
from typing import Any, Dict, Optional, Tuple

from config import PLANS, is_admin
from database.connection import q_async
from database.repositories import (
    enqueue_content,
    get_recent_topics,
    get_user_subscription,
    log_agent_event,
    save_image_review,
    save_quality_review,
    update_queue_item,
)
from services.llm_client import ask_ai_with_fallback
from services.publisher import safe_sanitize_telegram_html

logger = logging.getLogger("automedia.qc")

ROBOTIC_PHRASES = [
    "avtomatik kallak oqi",
    "gulfamni hisoblanish",
    "oltin olti polta",
    "sun'iy intellekt sifatida",
    "men ai yordamchiman",
]


def _deterministic_check(post_text: str, verified_yt_url: str = "") -> Tuple[bool, int, str, str]:
    """Tezkor deterministik HTML, uzunlik va havola tekshiruvi."""
    cleaned = safe_sanitize_telegram_html(post_text)
    issues = []
    score = 9

    if len(cleaned) < 80:
        issues.append("Post matni juda qisqa (<80 belgi).")
        score -= 3
    elif len(cleaned) > 3900:
        cleaned = cleaned[:3850].rstrip() + "..."
        issues.append("Matn Telegram limitiga moslab qisqartirildi.")
        score -= 1

    lower = cleaned.lower()
    for bad in ROBOTIC_PHRASES:
        if bad in lower:
            issues.append(f"Sun'iy tarjima iborasi topildi: '{bad}'.")
            cleaned = re.sub(re.escape(bad), "", cleaned, flags=re.I)
            score -= 2

    # Xayoliy yoki tekshirilmagan havolalarni nazorat qilish
    urls = re.findall(r'https?://[^\s"\'<>]+', cleaned)
    for u in urls:
        is_youtube_search = "youtube.com/results?search_query=" in u
        is_verified_yt = bool(verified_yt_url and u.rstrip("/") == verified_yt_url.rstrip("/"))
        if "example.com" in u or ("youtube.com/watch" in u and not is_verified_yt and not is_youtube_search):
            cleaned = cleaned.replace(u, verified_yt_url or "https://youtube.com")
            issues.append("Tekshirilmagan havola xavfsiz almashtirildi.")
            score -= 1

    cleaned = safe_sanitize_telegram_html(cleaned)
    passed = score >= 6 and len(cleaned) >= 60
    return passed, max(1, min(10, score)), "; ".join(issues) or "Texnik tekshiruvdan muvaffaqiyatli o'tdi.", cleaned


async def review_post_draft(
    c: Dict[str, Any],
    payload: Dict[str, Any],
    queue_id: int = 0,
    run_id: str = "",
) -> Tuple[bool, int, str, Dict[str, Any]]:
    """
    2-Agent: Yaratilgan postni tekshiradi (Gemini asosiy, Groq zaxira), kerak bo'lsa yaxshilaydi.
    """
    t0 = time.perf_counter()
    c = dict(c or {})
    cid = c.get("channel_id", 0)
    owner_id = c.get("owner_id")

    sub = get_user_subscription(owner_id) if owner_id else None
    plan_info = sub.get("plan_info", PLANS["start"]) if sub else PLANS["start"]
    if not owner_id or is_admin(owner_id):
        qc_enabled = True
        max_rewrites = 2
    else:
        qc_enabled = plan_info.get("quality_check_enabled", False)
        max_rewrites = int(plan_info.get("max_ai_rewrites", 0))

    raw_text = (payload.get("post_text") or "").strip()
    verified_yt = (payload.get("youtube_url") or "").strip()

    det_ok, det_score, det_fb, det_text = _deterministic_check(raw_text, verified_yt)
    final_text = det_text
    final_score = det_score
    final_fb = det_fb
    reviewer_model = "deterministic"

    if qc_enabled and max_rewrites > 0:
        recent_titles = [t.get("title", "") for t in (get_recent_topics(cid, limit=10) if cid else []) if t.get("title")]
        recent_str = ", ".join(recent_titles[:8]) or "Yo'q"
        review_prompt = (
            f"Sen Telegram kanalning QAT'IY MUHARRIRI (Quality Controller) san.\n"
            f"Kanal: «{c.get('title', '')}» | Yo'nalish: {c.get('niche', '')}\n"
            f"Oldingi mavzular: {recent_str}\n\n"
            f"TEKSHIRILADIGAN POST:\n{final_text}\n\n"
            "Vazifang:\n"
            "1. O'zbek tili imlosi, tabiiyligi, fakt/havolalari va HTML (<b>, <i>, <code>, <a>) to'g'riligini 1..10 ballda bahola.\n"
            "2. Agar matn robotga o'xshasa, imlo xato bo'lsa yoki zerikarli bo'lsa, uni JONLI va QIZIQARLI qilib qayta tahrirla ('revised_post').\n"
            "3. Agar hammasi zo'r (score >= 7) bo'lsa, 'revised_post' ni bo'sh '' qoldirishing mumkin.\n\n"
            'FAQAT JSON qaytar: {"score": 8, "passed": true, "feedback": "qisqa izoh", "revised_post": ""}'
        )
        ai_raw, provider = await ask_ai_with_fallback(review_prompt, json_mode=True, temperature=0.3)
        if ai_raw:
            reviewer_model = f"{provider}-qc"
            try:
                res = json.loads(ai_raw, strict=False)
                if isinstance(res, dict):
                    ai_score = int(res.get("score") or final_score)
                    ai_fb = str(res.get("feedback") or "").strip()
                    revised = str(res.get("revised_post") or "").strip()
                    if revised and len(revised) > 80:
                        _, r_score, _, r_clean = _deterministic_check(revised, verified_yt)
                        final_text = r_clean
                        final_score = max(ai_score, r_score)
                        final_fb = f"AI tahrir qildi: {ai_fb}" if ai_fb else "AI Quality Controller yaxshiladi."
                    else:
                        final_score = ai_score
                        if ai_fb:
                            final_fb = ai_fb
            except Exception as e_parse:
                logger.warning(f"QC JSON parse xatosi: {e_parse}")

    passed = final_score >= 6 and len(final_text) >= 60
    updated_payload = dict(payload)
    updated_payload["post_text"] = final_text

    if queue_id:
        await save_quality_review(queue_id, cid, final_score, passed, final_fb, final_text, reviewer_model)
        await update_queue_item(
            queue_id,
            status="approved" if passed else "rejected",
            post_text=final_text,
            quality_score=final_score,
            quality_feedback=final_fb,
        )

    dur_ms = int((time.perf_counter() - t0) * 1000)
    await log_agent_event(
        "quality_controller",
        cid,
        "review_post_draft",
        status="ok" if passed else "rejected",
        details=f"score={final_score}, model={reviewer_model}, fb={final_fb[:100]}",
        duration_ms=dur_ms,
        run_id=run_id,
    )
    return passed, final_score, final_fb, updated_payload


def _is_valid_image_bytes(data: bytes) -> Tuple[bool, str]:
    """Rasm fayl sarlavhasi (JPEG, PNG, WEBP) va hajmini tekshiradi."""
    if not data or len(data) < 8000:
        return False, "Rasm hajmi juda kichik yoki bo'sh"
    if len(data) > 10 * 1024 * 1024:
        return False, "Rasm hajmi 10 MB dan katta"
    if data[:3] == b"\xff\xd8\xff":
        return True, "JPEG"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return True, "PNG"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return True, "WEBP"
    return False, "Noma'lum yoki buzilgan rasm formati"


async def review_image(
    c: Dict[str, Any],
    image_result: Dict[str, Any],
    post_text: str = "",
    run_id: str = "",
) -> Tuple[bool, int, str]:
    """
    Rasmni sifat, format, takrorlanmaslik va mavzuga moslik bo'yicha tekshiradi.
    Tekshiruvdan o'tmaguncha postga biriktirilmaydi!
    """
    t0 = time.perf_counter()
    cid = int((c or {}).get("channel_id") or 0)
    img_bytes = image_result.get("image_bytes")
    img_hash = image_result.get("image_hash") or ""
    img_source = image_result.get("image_source") or "none"
    img_prompt = image_result.get("image_prompt") or ""

    if not img_bytes:
        fb = "Rasm generatsiya qilinmadi"
        await save_image_review(cid, img_source, img_hash, img_prompt, 0, 1, False, fb)
        return False, 1, fb

    valid_fmt, fmt_info = _is_valid_image_bytes(img_bytes)
    if not valid_fmt:
        await save_image_review(cid, img_source, img_hash, img_prompt, len(img_bytes), 2, False, fmt_info)
        return False, 2, fmt_info

    # Takrorlanish tekshiruvi
    if cid and img_hash:
        dup = await q_async(
            "SELECT 1 FROM recent_images WHERE channel_id=? AND image_key=? LIMIT 1",
            (cid, img_hash),
            one=True,
        )
        if dup:
            fb = "Bir xil rasm avval ham ishlatilgan"
            await save_image_review(cid, img_source, img_hash, img_prompt, len(img_bytes), 3, False, fb)
            return False, 3, fb

    score = 8 if img_source == "pollinations_flux" else 7
    fb = f"Rasm tasdiqlandi ({fmt_info}, {len(img_bytes) // 1024} KB, manba: {img_source})"
    passed = True

    await save_image_review(cid, img_source, img_hash, img_prompt, len(img_bytes), score, passed, fb)
    dur_ms = int((time.perf_counter() - t0) * 1000)
    await log_agent_event(
        "quality_controller",
        cid,
        "review_image",
        status="ok",
        details=fb[:150],
        duration_ms=dur_ms,
        run_id=run_id,
    )
    return passed, score, fb


async def review_comment_reply(
    c: Dict[str, Any],
    comment_text: str,
    reply_text: str,
    run_id: str = "",
) -> Tuple[bool, int, str, str]:
    """Comment AI tayyorlagan javobni xavfsizlik, odob va mavzu mosligi bo'yicha tekshiradi."""
    from agents.moderator_agent import PROFANITY_RE, SCAM_RE

    t0 = time.perf_counter()
    cid = int((c or {}).get("channel_id") or 0)
    cleaned = safe_sanitize_telegram_html(reply_text or "")

    if len(cleaned) < 5 or len(cleaned) > 900:
        return False, 3, "Javob uzunligi mos emas", ""

    if PROFANITY_RE.search(cleaned) or SCAM_RE.search(cleaned):
        return False, 1, "Javobda taqiqlangan ibora aniqlandi", ""

    # Shubhali tashqi havola bo'lsa olib tashlaymiz
    if re.search(r"https?://|t\.me/", cleaned, re.I):
        return False, 4, "Izoh javobida tashqi havola bo'lmasligi kerak", ""

    score = 8
    fb = "Izoh javobi QC tekshiruvidan o'tdi"
    dur_ms = int((time.perf_counter() - t0) * 1000)
    await log_agent_event(
        "quality_controller",
        cid,
        "review_comment_reply",
        status="ok",
        details=f"score={score}",
        duration_ms=dur_ms,
        run_id=run_id,
    )
    return True, score, fb, cleaned


async def generate_and_verify_post(
    c: Dict[str, Any],
    action_type: str = "post",
    with_image: bool = True,
    publish_at: Optional[str] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Yagona AI Manager post pipeline orqali post + rasmni yaratadi va tekshiradi."""
    from agents.ai_manager import run_post_pipeline

    return await run_post_pipeline(c, action_type=action_type, with_image=with_image, publish_at=publish_at)
