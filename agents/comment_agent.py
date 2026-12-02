"""
AGENTS/COMMENT_AGENT.PY - 4-Agent: Comment AI.
Faqat botga ulangan faol kanallar va ularning muhokama guruhlarida post izohlariga
tabiiy, mavzuga mos, takrorlanmas javob tayyorlaydi.
"""
import hashlib
import logging
import re
import time
from typing import Any, Dict, Optional, Tuple

from database.repositories import has_replied_to_comment, log_agent_event
from services.llm_client import ask_ai_with_fallback

logger = logging.getLogger("automedia.comment")


def compute_comment_hash(text: str) -> str:
    norm = re.sub(r"\s+", " ", (text or "").lower().strip())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:32]


def is_comment_eligible(text: str) -> Tuple[bool, str]:
    """
    Noaniq, juda qisqa, faqat stiker/emoji yoki xavfli/provokatsion izohlarni filtrlaydi.
    """
    clean = (text or "").strip()
    if not clean or clean.startswith("/"):
        return False, "buyruq yoki bo'sh izoh"

    alnum_chars = re.findall(r"[a-zA-Z0-9\u0400-\u04FF]", clean)
    if len(alnum_chars) < 3:
        return False, "noaniq yoki juda qisqa izoh"

    if len(clean) > 1200:
        return False, "haddan tashqari uzun matn"

    # Shubhali/provokatsion yoki buyurtma/siyosiy provokatsiya belgilari
    unsafe_re = re.compile(
        r"(parol|karta\s*raqam|cvv|sms\s*kod|hack|vzlom|terror|extrem|narkotik|porno)",
        re.I,
    )
    if unsafe_re.search(clean):
        return False, "xavfsizlik filtri"

    return True, "ok"


async def generate_comment_reply(
    channel_dict: Dict[str, Any],
    chat_id: int,
    message_id: int,
    comment_text: str,
    post_context: str = "",
    force_mention: bool = False,
    run_id: str = "",
) -> Tuple[Optional[str], str]:
    """
    Comment AI: izohga tabiiy javob tayyorlaydi.
    Qaytaradi: (reply_text | None, status_reason)
    """
    t0 = time.perf_counter()
    cid = int(channel_dict.get("channel_id") or 0)

    if not channel_dict or not channel_dict.get("active") or channel_dict.get("unlinked"):
        return None, "kanal_faol_emas"

    if not int(channel_dict.get("comment_ai_enabled", 1) if channel_dict.get("comment_ai_enabled") is not None else 1):
        return None, "comment_ai_ochirilgan"

    ok_elig, reason = is_comment_eligible(comment_text)
    if not ok_elig:
        return None, reason

    c_hash = compute_comment_hash(comment_text)
    if await has_replied_to_comment(chat_id, message_id, c_hash):
        return None, "takroriy_izoh"

    # Oddiy suhbatda faqat savol/izoh mazmunli bo'lsa yoki botga murojaat bo'lsa javob beramiz
    is_question_or_topic = force_mention or (
        "?" in comment_text
        or any(w in comment_text.lower() for w in ["qanday", "qaysi", "nima", "nega", "qayerda", "maslahat", "yordam", "narx", "bormi", "tushunmadim", "rahmat"])
    )
    if not is_question_or_topic:
        return None, "savol_yoki_murojaat_emas"

    niche = channel_dict.get("niche") or "Umumiy foydali bilimlar"
    title = channel_dict.get("title") or "Kanal"
    ctx_snippet = re.sub(r"<[^>]+>", "", (post_context or ""))[:400]

    system_prompt = (
        f"Sen «{title}» Telegram kanalining muhokama bo'limidagi samimiy va bilimdon mutaxassisisan.\n"
        f"Kanal yo'nalishi: {niche}.\n"
        "QAT'IY QOIDALAR:\n"
        "- O'zbek tilida tabiiy, iliq, qisqa (1-3 gap, 350 belgidan oshmasin) va foydali javob ber.\n"
        "- HTML faqat <b>, <i>, <code> teglaridan foydalan.\n"
        "- Agar izoh noaniq bo'lsa yoki ishonching komil bo'lmasa, taxminiy yolg'on fakt to'qima.\n"
        "- O'zingni bot yoki AI deb tanishtirma."
    )
    user_prompt = (
        f"{f'Post mazmuni: {ctx_snippet}' if ctx_snippet else ''}\n"
        f"Foydalanuvchi izohi: {comment_text[:500]}"
    ).strip()

    reply_text, provider = await ask_ai_with_fallback(
        user_prompt,
        system_prompt=system_prompt,
        temperature=0.65,
    )

    dur_ms = int((time.perf_counter() - t0) * 1000)
    await log_agent_event(
        "comment_agent",
        cid,
        "generate_comment_reply",
        status="ok" if reply_text else "empty",
        details=f"provider={provider}",
        duration_ms=dur_ms,
        run_id=run_id,
    )
    return (reply_text.strip() if reply_text else None), provider
