"""
Promoter deal sales in campaign results.

Merchants can post BizitPay Deal Network deals (promoters sell for a share of each paid sale).
Those sales count toward the campaign that was running when the sale was paid: the most recently
started campaign of that merchant that had started by then and hadn't passed its deadline.
Refunded sales don't count. What promoters earned is paid out of the sales, not the campaign
budget, so it is kept apart from "spent".
"""
import json
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy.orm import Session

logger = logging.getLogger("organism.promoter_deal_results")

REFRESH_EVERY = timedelta(minutes=30)
EMPTY = {"customers": 0, "revenue": 0.0, "commission": 0.0}


def _parse_dt(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _deadline(project) -> Optional[datetime]:
    d = _parse_dt(getattr(project, "deadline", None))
    # A date-only deadline covers the whole day.
    if d and isinstance(project.deadline, str) and len(project.deadline) <= 10:
        d = d + timedelta(days=1)
    return d


def campaign_for_sale(paid_at: datetime, projects: Iterable[Any]) -> Optional[str]:
    """The id of the campaign a sale paid at `paid_at` belongs to, or None."""
    best = None
    for p in projects:
        started = _parse_dt(p.created_at)
        if not started or started > paid_at:
            continue
        end = _deadline(p)
        if end and paid_at > end:
            continue
        if best is None or started > _parse_dt(best.created_at):
            best = p
    return best.id if best else None


def attribute_sales(sales: List[Dict[str, Any]], projects: List[Any]) -> Dict[str, Dict[str, Any]]:
    """Totals per campaign id from BizitPay deal sales (Naira only; refunded sales skipped)."""
    totals: Dict[str, Dict[str, Any]] = {}
    for sale in sales:
        if sale.get("refundedAt") or (sale.get("currency") or "NGN").upper() != "NGN":
            continue
        paid_at = _parse_dt(sale.get("paidAt"))
        if not paid_at:
            continue
        pid = campaign_for_sale(paid_at, projects)
        if not pid:
            continue
        t = totals.setdefault(pid, dict(EMPTY))
        t["customers"] += 1
        t["revenue"] = round(t["revenue"] + float(sale.get("amount") or 0), 2)
        t["commission"] = round(t["commission"] + float(sale.get("promoterCommission") or 0), 2)
    return totals


def stored_totals(project) -> Dict[str, Any]:
    try:
        data = json.loads(project.promoter_sales_json or "{}")
    except (TypeError, ValueError):
        data = {}
    return {k: data.get(k, v) for k, v in EMPTY.items()}


def _merchant_link(db: Session, user_id: str) -> Optional[str]:
    from sqlalchemy import text
    try:
        row = db.execute(text('SELECT "bizitpayMerchantLinkId" FROM "User" WHERE id = :uid'), {"uid": user_id}).first()
        return row[0] if row and row[0] else None
    except Exception:
        db.rollback()
        return None


async def sync_promoter_sales(db: Session, project, now: Optional[datetime] = None) -> bool:
    """Refresh this merchant's promoter deal totals on their campaigns (at most every 30 minutes).
    Returns True when anything was updated. Never raises: results just stay as they were."""
    from organism import bizitpay
    from routers.marketing_os import MarketingProjectDB

    now = now or datetime.utcnow()
    try:
        fetched = _parse_dt(json.loads(project.promoter_sales_json or "{}").get("fetched_at"))
    except (TypeError, ValueError):
        fetched = None
    if fetched and now - fetched < REFRESH_EVERY:
        return False
    if not bizitpay.configured() or (project.budget_currency or "NGN").upper() != "NGN":
        return False
    link_id = _merchant_link(db, project.user_id)
    if not link_id:
        return False

    try:
        deals = await bizitpay.list_merchant_deals(link_id) or []
        sales: List[Dict[str, Any]] = []
        for deal in deals:
            if (deal.get("sold") or 0) > 0 or (deal.get("stats") or {}).get("sales"):
                sales.extend(await bizitpay.list_deal_sales(link_id, deal["id"]) or [])
    except Exception as e:
        logger.info(f"[promoter_sales] user {project.user_id}: {e}")
        return False

    projects = db.query(MarketingProjectDB).filter(MarketingProjectDB.user_id == project.user_id).all()
    totals = attribute_sales(sales, projects)
    changed = False
    for p in projects:
        new = {**totals.get(p.id, EMPTY), "fetched_at": now.isoformat()}
        if p.id == project.id or p.id in totals or p.promoter_sales_json:
            encoded = json.dumps(new, sort_keys=True)
            if encoded != p.promoter_sales_json:
                p.promoter_sales_json = encoded
                changed = True
    return changed
