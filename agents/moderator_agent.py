"""
AGENTS/MODERATOR_AGENT.PY - Guruh AI Moderatori va Keshlangan Ruxsat Tekshiruvi.
1-qavat: Tezkor transliteratsiya + Regex (so'kinish, scam, stavka).
2-qavat: Shubhali xabarlar uchun Groq LLM kontekstli AI moderatsiya (group_moderation_rules asosida).
"""
import json
import logging
import re
import time
from typing import Dict, Optional, Tuple

from aiogram import Bot

from database.repositories import get_group_rules, log_agent_event
from services.llm_client import ask_ai_with_fallback

logger = logging.getLogger("automedia.moderator")

ROOT_PROFANITIES = [
    r"(?:pashol\s*|di\s*|poshol\s*)?na[hx]u[yj]\w*",
    r"dalba(?:yo|ye|e|o)[bp]\w*",
    r"sik[a-z0-9']*\w*",
    r"[qk][o'u]?t[o']?[qk]\w*",
    r"gandon\w*",
    r"(?:z?h|j)ala[bp]\w*",
    r"ch[ou]rt\w*",
    r"[ye]iban\w*",
    r"eblan\w*",
    r"bl[ya]+[td]?\w*",
    r"suk[ai]\w*",
    r"haromi\w*",
    r"onang[nd]i\w*",
    r"foxish[aa]\w*",
    r"porno\w*",
    r"pedik\w*",
    r"pizd[ae]\w*",
    r"shilta\w*",
    r"qanjiq\w*",
    r"xuy\w*",
    r"zaeb\w*",
    r"poxuy\w*",
]

STANDALONE_PROFANITIES = [
    r"ahmoq\w*", r"itvachcha\w*", r"padariga\w*", r"chmo\w*", r"lox\w*",
    r"tupoy\w*", r"tentak\w*", r"mol\b", r"eshak\w*", r"maraz\w*", r"jinni\w*",
]

PROFANITY_RE = re.compile(
    r"(" + "|".join(ROOT_PROFANITIES) + r"|(?<!\w)(?:" + "|".join(STANDALONE_PROFANITIES) + r")(?!\w))",
    re.I,
)

SCAM_PATTERNS = [
    r"kuniga\s*\d+\$?", r"kunlik\s*daromad", r"oyiga\s*\d+\$?",
    r"daromad\s*100%", r"investitsiya\s*(?:qiling|qilib)?", r"lichkaga\s*(?:yozing|o'ting)?",
    r"\blich\b", r"\blichka\b", r"pul\s*ko'paytirish", r"garantiyali\s*daromad",
    r"vznos", r"kripto(?:valyuta)?\s*ko'paytir", r"pul\s*tikib", r"tez\s*boyish",
    r"sxema\s*bor", r"tekinga\s*\d+\$?", r"tekin\s*pul", r"oson\s*pul",
    r"adminman\s*pul", r"parolingizni", r"1xbet", r"stavka", r"linebet",
    r"melbet", r"mostbet", r"kazinolar?", r"kripto\s*piramida",
    r"shuncha\s*pul\s*ishladim", r"sarmoyasiz\s*daromad",
    r"1win", r"aviator", r"lucky\s*jet", r"bukmeker", r"ruletka",
    r"t\.me/\+", r"t\.me/joinchat/", r"t\.me/[a-zA-Z0-9_]+bot\?start=",
    r"bit\.ly/", r"clck\.ru/", r"tinyurl\.com/", r"pul\s*ishlash", r"sarmoya",
    r"kripto\s*bot",
]
SCAM_RE = re.compile(r"(" + "|".join(SCAM_PATTERNS) + r")", re.I)

SUSPICIOUS_AI_RE = re.compile(
    r"(https?://|t\.me/|@[a-zA-Z0-9_]{4,}|sotiladi|arzon|aksiya|chegirma|obuna\s*bo'ling|kanalimga|reklama|ish\s*bor)",
    re.I,
)

# Bot identifikatori va guruh adminlari uchun TTL kesh (har xabarda Telegram API ga urilmaslik uchun)
_cached_bot_info: Optional[Tuple[int, str]] = None
_admin_cache: Dict[Tuple[int, int], Tuple[bool, float]] = {}
ADMIN_CACHE_TTL_SEC = 300.0


async def get_cached_bot_info(bot: Bot) -> Tuple[int, str]:
    """Bot ID va username ni xotirada keshlaydi."""
    global _cached_bot_info
    if _cached_bot_info is None:
        me = await bot.me()
        _cached_bot_info = (me.id, (me.username or "").lower())
    return _cached_bot_info


async def is_admin_of_cached(bot: Bot, chat_id: int, user_id: int) -> bool:
    """Foydalanuvchining guruh/kanal adminligini 5 daqiqalik kesh bilan tekshiradi."""
    from config import is_admin

    if is_admin(user_id):
        return True
    key = (chat_id, user_id)
    now_m = time.monotonic()
    cached = _admin_cache.get(key)
    if cached and (now_m - cached[1]) < ADMIN_CACHE_TTL_SEC:
        return cached[0]
    try:
        m = await bot.get_chat_member(chat_id, user_id)
        is_adm = m.status in ("administrator", "creator")
    except Exception:
        is_adm = False
    _admin_cache[key] = (is_adm, now_m)
    return is_adm


def normalize_text_for_moderation(text: str) -> str:
    """Leetspeak, kirill-lotin transliteratsiyasi va belgilardan tozalaydi."""
    if not text:
        return ""
    t = text.lower()
    trans_map = {
        "@": "a", "$": "s", "0": "o", "1": "i", "!": "i", "|": "i", "3": "e",
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
        "ж": "j", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
        "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
        "ф": "f", "х": "x", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh",
        "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
        "ў": "o", "қ": "q", "ғ": "g", "ҳ": "h",
    }
    norm = "".join(trans_map.get(ch, ch) for ch in t)
    compact = re.sub(r"[\s\.\,\-\_\*\#\/\\]+", "", norm)
    return f"{norm} {compact}"


async def evaluate_message_safety(
    text_content: str,
    chat_id: int,
    ai_moderation_enabled: bool = False,
    is_vip: bool = False,
) -> Tuple[str, str, bool]:
    """
    2-qavatli moderatsiya baholashi.
    Qaytaradi: (action: 'ok'|'warn'|'ban', reason_text, immediate_vip_ban)
    """
    norm_text = normalize_text_for_moderation(text_content)
    full_check_text = f"{text_content} {norm_text}"

    # 1-qavat: Tezkor Regex
    if PROFANITY_RE.search(full_check_text):
        return "warn", "guruhda so'kinish, haqorat va kamsitish taqiqlanadi", False

    if SCAM_RE.search(full_check_text):
        return "ban" if is_vip else "warn", "guruhda firibgarlik, stavka, spam va noqonuniy reklamalar qat'iyan man etiladi", is_vip

    # 2-qavat: AI Kontekstli Moderatsiya (faqat shubhali xabarlar uchun va tarifda yoqilgan bo'lsa)
    if ai_moderation_enabled and SUSPICIOUS_AI_RE.search(text_content):
        rules = await get_group_rules(chat_id)
        if not rules.get("ai_moderation_enabled", 1):
            return "ok", "", False

        whitelist = [w.strip().lower() for w in (rules.get("whitelist_words") or "").split(",") if w.strip()]
        if any(w in text_content.lower() for w in whitelist):
            return "ok", "", False

        t0 = time.perf_counter()
        mod_prompt = (
            f"Guruh xabarini tekshir. Qoidalar darajasi: {rules.get('strictness', 'standard')}.\n"
            f"Taqiqlangan mavzular: {rules.get('banned_topics') or 'yashirin reklama, spam, haqorat, firibgarlik'}.\n"
            f"Qo'shimcha ko'rsatma: {rules.get('custom_instruction') or 'oddiy foydali suhbatga ruxsat ber'}.\n\n"
            f"XABAR: {text_content[:500]}\n\n"
            'FAQAT JSON qaytar: {"action": "ok"|"warn"|"ban", "reason": "o\'zbekcha qisqa sabab"}'
        )
        raw, provider = await ask_ai_with_fallback(mod_prompt, json_mode=True, temperature=0.1)
        if raw:
            try:
                res = json.loads(raw, strict=False)
                act = str(res.get("action") or "ok").lower()
                reason = str(res.get("reason") or "guruh qoidalariga zid xabar").strip()
                if act in ("warn", "ban"):
                    dur_ms = int((time.perf_counter() - t0) * 1000)
                    await log_agent_event(
                        "moderator_agent",
                        chat_id,
                        "ai_moderation",
                        status=act,
                        details=f"{provider}: {reason[:130]}",
                        duration_ms=dur_ms,
                    )
                    return act, reason, (act == "ban" and is_vip)
            except Exception:
                pass

    return "ok", "", False
