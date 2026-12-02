"""
SERVICES/LLM_CLIENT.PY - Umumiy aiohttp sessiyasi, Google Gemini SDK va Groq AI mijozi.
"""
import asyncio
import logging
import re
from typing import Optional, Tuple

import aiohttp
from google import genai
from google.genai import types as genai_types

from config import GEMINI_FALLBACK_MODELS, GEMINI_MODEL
from database.repositories import get_gemini_api_key, get_groq_api_key

logger = logging.getLogger("automedia.llm")

_http_session: Optional[aiohttp.ClientSession] = None


async def get_http_session() -> aiohttp.ClientSession:
    """Butun bot bo'ylab bitta umumiy aiohttp.ClientSession ni qaytaradi (TLS ulanishini tezlashtiradi)."""
    global _http_session
    if _http_session is None or _http_session.closed:
        connector = aiohttp.TCPConnector(limit=50, ttl_dns_cache=300)
        _http_session = aiohttp.ClientSession(connector=connector)
    return _http_session


async def close_http_session() -> None:
    """Bot to'xtaganda umumiy aiohttp sessiyasini xavfsiz yopadi."""
    global _http_session
    if _http_session is not None and not _http_session.closed:
        try:
            await _http_session.close()
        except Exception as e:
            logger.warning(f"HTTP session yopishda xato: {e}")
    _http_session = None


def sanitize_user_prompt(raw_prompt: str, max_len: int = 2000) -> str:
    """Foydalanuvchi kiritgan promptdagi prompt-injection urinishlarini yumshatadi."""
    if not raw_prompt:
        return ""
    cleaned = str(raw_prompt).strip()[:max_len]
    cleaned = re.sub(r"(?i)(ignore\s+previous\s+instructions|system\s*prompt|you\s+are\s+now)", "[yo'riqnoma]", cleaned)
    return cleaned


def get_gemini_client(api_key: Optional[str] = None) -> genai.Client:
    key = (api_key or get_gemini_api_key()).strip()
    return genai.Client(api_key=key, http_options={"api_version": "v1beta"})


async def test_gemini_key(key: Optional[str] = None) -> Tuple[bool, str]:
    test_k = key.strip() if key else get_gemini_api_key()
    if not test_k:
        return False, "Kalit kiritilmagan (bo'sh)!"
    try:
        test_client = genai.Client(api_key=test_k, http_options={"api_version": "v1beta"})
        models_to_test = [GEMINI_MODEL] + [m for m in GEMINI_FALLBACK_MODELS if m != GEMINI_MODEL]
        last_e = ""
        for m in models_to_test:
            try:
                res = await test_client.aio.models.generate_content(model=m, contents="Test")
                if res and (res.text or "").strip():
                    return True, f"✅ Aloqa o'rnatildi! ({m} modeli javob berdi)"
            except Exception as e:
                last_e = str(e)
        if "UNAUTHENTICATED" in last_e or "ACCESS_TOKEN_TYPE_UNSUPPORTED" in last_e or "API_KEY_INVALID" in last_e:
            return False, (
                "Google xatosi (401 Noto'g'ri kalit): Kalit qabul qilinmadi. "
                "Iltimos, https://aistudio.google.com/app/apikey manzilidan kalitni tekshiring."
            )
        return False, f"Google xatosi: {last_e or 'Javob olinmadi'}"
    except Exception as e:
        return False, f"Ulanish xatosi: {e}"


async def ask_gemini_async(
    prompt: str,
    system_prompt: Optional[str] = None,
    json_mode: bool = False,
    use_grounding: bool = False,
    temperature: float = 0.85,
) -> Optional[str]:
    """Google Gemini modellar ketma-ketligi orqali matn yoki JSON generatsiya qiladi."""
    key = get_gemini_api_key()
    if not key:
        return None
    client = get_gemini_client(key)
    full_prompt = f"{system_prompt}\n\n{prompt}" if system_prompt else prompt
    models_to_try = [GEMINI_MODEL] + [m for m in GEMINI_FALLBACK_MODELS if m != GEMINI_MODEL]
    tools = [genai_types.Tool(google_search=genai_types.GoogleSearch())] if use_grounding else None

    for m in models_to_try:
        try:
            cfg_kwargs = {"temperature": temperature}
            if json_mode and not use_grounding:
                cfg_kwargs["response_mime_type"] = "application/json"
            if tools:
                cfg_kwargs["tools"] = tools

            try:
                r = await client.aio.models.generate_content(
                    model=m,
                    contents=full_prompt,
                    config=genai_types.GenerateContentConfig(**cfg_kwargs),
                )
            except Exception as e_tool:
                if tools:
                    logger.info(f"Gemini ({m}) tool istisnosi ({e_tool}), toolsiz qayta urinmoqda...")
                    cfg_kwargs.pop("tools", None)
                    if json_mode:
                        cfg_kwargs["response_mime_type"] = "application/json"
                    r = await client.aio.models.generate_content(
                        model=m,
                        contents=full_prompt,
                        config=genai_types.GenerateContentConfig(**cfg_kwargs),
                    )
                else:
                    raise

            txt = (r.text or "").strip()
            if txt:
                return txt
        except Exception as e:
            logger.warning(f"Gemini ({m}) xatosi: {e}")
            await asyncio.sleep(0.25)
    return None


async def ask_groq_ai(
    prompt: str,
    system_prompt: Optional[str] = None,
    json_mode: bool = False,
    temperature: float = 0.9,
) -> Optional[str]:
    """Groq LLM orqali tezkor javob oladi (umumiy aiohttp sessiyasidan foydalanadi)."""
    key = get_groq_api_key()
    if not key:
        return None
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    session = await get_http_session()
    models_to_try = ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]
    for m in models_to_try:
        try:
            payload = {
                "model": m,
                "messages": messages,
                "max_tokens": 1400,
                "temperature": temperature,
            }
            if json_mode:
                payload["response_format"] = {"type": "json_object"}
            async with session.post(
                url, headers=headers, json=payload, timeout=aiohttp.ClientTimeout(total=15)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    choices = data.get("choices", [])
                    if choices:
                        txt = (choices[0].get("message", {}).get("content") or "").strip()
                        if txt:
                            return txt
        except Exception as e:
            logger.warning(f"Groq ({m}) xatosi: {e}")
            continue
    return None


async def ask_ai_with_fallback(
    prompt: str,
    system_prompt: Optional[str] = None,
    json_mode: bool = False,
    use_grounding: bool = False,
    temperature: float = 0.7,
) -> Tuple[Optional[str], str]:
    """
    Yagona AI chaqiruv tartibi:
    1. Gemini (Asosiy AI provayderi)
    2. Groq (Zaxira AI provayderi)
    Qaytaradi: (javob_matni, provayder_nomi)
    """
    ans = await ask_gemini_async(
        prompt,
        system_prompt=system_prompt,
        json_mode=json_mode,
        use_grounding=use_grounding,
        temperature=temperature,
    )
    if ans:
        return ans, "gemini"

    ans_groq = await ask_groq_ai(
        prompt,
        system_prompt=system_prompt,
        json_mode=json_mode,
        temperature=temperature,
    )
    if ans_groq:
        return ans_groq, "groq"

    return None, "none"


async def test_groq_key(key: Optional[str] = None) -> Tuple[bool, str]:
    test_k = key.strip() if key else get_groq_api_key()
    if not test_k:
        return False, "Groq kaliti kiritilmagan!"
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {"Authorization": f"Bearer {test_k}", "Content-Type": "application/json"}
    payload = {
        "model": "llama-3.3-70b-versatile",
        "messages": [{"role": "user", "content": "Salom"}],
        "max_tokens": 30,
    }
    try:
        session = await get_http_session()
        async with session.post(
            url, headers=headers, json=payload, timeout=aiohttp.ClientTimeout(total=8)
        ) as resp:
            if resp.status == 200:
                return True, "✅ Groq AI muvaffaqiyatli ulandi va chaqmoqdek tez javob berdi!"
            txt = await resp.text()
            return False, f"Groq xatosi ({resp.status}): {txt[:120]}"
    except Exception as e:
        return False, f"Groq ulanish xatosi: {e}"
