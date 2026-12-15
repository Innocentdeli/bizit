"""
BizitPay partner API client for creator payouts.

A payout is a BizitPay escrow deal with MoniGrot as the client and the creator as the
provider: one milestone, funded from MoniGrot's BizitPay balance, then released. BizitPay
keeps 2% of each release. Deal creation is idempotent on our partner reference, so every
step can be retried safely.
"""
import os
from urllib.parse import quote
from typing import Any, Dict, Optional

import httpx


class BizitpayError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status

    @property
    def definitive(self) -> bool:
        """A 4xx (other than rate limiting) means retrying the same request won't help."""
        return 400 <= self.status < 500 and self.status != 429


def configured() -> bool:
    return bool(os.getenv("BIZITPAY_API_URL") and os.getenv("BIZITPAY_SECRET_KEY"))


async def _call(method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
    base = (os.getenv("BIZITPAY_API_URL") or "").rstrip("/")
    key = os.getenv("BIZITPAY_SECRET_KEY") or ""
    if not base or not key:
        raise BizitpayError(503, "BizitPay is not configured")
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            res = await client.request(
                method, f"{base}/api/partner/v1{path}",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=body,
            )
    except httpx.HTTPError as e:
        raise BizitpayError(503, f"BizitPay unreachable: {e.__class__.__name__}")
    try:
        data = res.json() if res.content else None
    except ValueError:
        data = None
    if res.status_code >= 400:
        message = data.get("message") if isinstance(data, dict) else None
        raise BizitpayError(res.status_code, message if isinstance(message, str) else f"BizitPay returned {res.status_code}")
    return data


async def get_provider(bizitpay_id: str) -> Optional[Dict[str, Any]]:
    try:
        return await _call("GET", f"/providers/{quote(bizitpay_id.strip(), safe='')}")
    except BizitpayError as e:
        if e.status == 404:
            return None
        raise


async def get_payout_deal(partner_reference: str) -> Optional[Dict[str, Any]]:
    try:
        return await _call("GET", f"/escrow/deals/by-reference/{quote(partner_reference, safe='')}")
    except BizitpayError as e:
        if e.status == 404:
            return None
        raise


async def create_payout_deal(partner_reference: str, bizitpay_id: str, amount: float, currency: str) -> Dict[str, Any]:
    return await _call("POST", "/escrow/deals", {
        "partnerReference": partner_reference,
        "providerBizitpayId": bizitpay_id,
        "title": "MoniGrot earnings",
        "description": "Earnings withdrawn from MoniGrot.",
        "currency": currency,
        "milestones": [{"title": "Earnings payout", "amount": round(float(amount), 2)}],
    })


async def fund_from_balance(deal_id: str, milestone_id: str) -> Dict[str, Any]:
    return await _call("POST", f"/escrow/deals/{deal_id}/milestones/{milestone_id}/fund", {"method": "wallet"})


async def release(deal_id: str, milestone_id: str) -> Dict[str, Any]:
    return await _call("POST", f"/escrow/deals/{deal_id}/milestones/{milestone_id}/release")


# ─── Deal Network: deals a merchant posted through MoniGrot (merchant link) ───

async def list_merchant_deals(link_id: str) -> Any:
    return await _call("GET", f"/merchant-links/{quote(link_id, safe='')}/deals")


async def list_deal_sales(link_id: str, deal_id: str) -> Any:
    return await _call("GET", f"/merchant-links/{quote(link_id, safe='')}/deals/{quote(deal_id, safe='')}/sales")
