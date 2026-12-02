"""
SERVICES/PAYMENT_SERVICE.PY - Karta orqali to'lov hamda TolovAPI.uz avtomatik to'lov integratsiyasi.
"""
import logging
from typing import Any, Dict, Optional

import aiohttp

from config import SHOP_ID, SHOP_KEY, TOLOV_API_URL, now_utc
from database.connection import execute_insert_async
from services.llm_client import get_http_session

logger = logging.getLogger("automedia.payment")


def is_tolovapi_configured() -> bool:
    return bool(SHOP_ID and SHOP_KEY and TOLOV_API_URL)


async def create_tolovapi_invoice(
    uid: int,
    plan_key: str,
    amount: int,
    description: str = "",
) -> Optional[Dict[str, Any]]:
    """TolovAPI.uz orqali to'lov havolasi yaratadi (sozlangan bo'lsa)."""
    if not is_tolovapi_configured() or amount <= 0:
        return None
    try:
        pid = await execute_insert_async(
            "INSERT INTO payments (user_id, plan, amount, file_id, status, created_at) VALUES (?,?,?,?,?,?)",
            (uid, plan_key, amount, "tolovapi", "pending", now_utc().isoformat()),
        )
        session = await get_http_session()
        payload = {
            "shop_id": SHOP_ID,
            "shop_key": SHOP_KEY,
            "amount": amount,
            "order_id": str(pid),
            "comment": description or f"AutoMedia {plan_key.upper()} tarifi",
        }
        async with session.post(
            f"{TOLOV_API_URL}create",
            json=payload,
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            if resp.status == 200:
                data = await resp.json()
                pay_url = data.get("pay_url") or data.get("url") or data.get("checkout_url")
                ext_id = str(data.get("id") or data.get("invoice_id") or pid)
                if pay_url:
                    return {"payment_id": pid, "external_id": ext_id, "pay_url": pay_url}
    except Exception as e:
        logger.warning(f"TolovAPI invoice yaratishda xato: {e}")
    return None


async def check_tolovapi_status(external_id: str) -> str:
    """TolovAPI.uz to'lov holatini tekshiradi ('paid' / 'pending' / 'failed')."""
    if not is_tolovapi_configured() or not external_id:
        return "pending"
    try:
        session = await get_http_session()
        payload = {"shop_id": SHOP_ID, "shop_key": SHOP_KEY, "id": external_id}
        async with session.post(
            f"{TOLOV_API_URL}check",
            json=payload,
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            if resp.status == 200:
                data = await resp.json()
                status = str(data.get("status") or "").lower()
                if status in ("paid", "success", "completed", "approved"):
                    return "paid"
                if status in ("failed", "canceled", "rejected", "expired"):
                    return "failed"
    except Exception as e:
        logger.warning(f"TolovAPI status tekshirishda xato: {e}")
    return "pending"
