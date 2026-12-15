"""
What Grot may approve on its own, from the merchant's autonomy settings.

The merchant chooses in Settings (and nothing is automatic until they have saved a choice):

  "Always ask me"                                   level < 80
  "Approve creator payments under my limit"         level >= 80
  "Approve creator payments and ad budgets ..."     level >= 90

Grot only decides approvals it raised itself (campaign runner, learning loop, creator work that
passed the automatic check), never ones the merchant asked for by hand, never an appeal after the
merchant asked for changes, and never anything above the merchant's limit. Stopping an ad that
isn't bringing sales only saves money, so it is allowed from level 80. Every decision Grot makes is
recorded on the approval (decided_by = "grot") and the merchant is told.
"""
import logging
from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

logger = logging.getLogger("organism.autonomy")

CREATOR_PAYMENTS_LEVEL = 80
AD_BUDGETS_LEVEL = 90
STOP_ADS_LEVEL = 80
MAX_AUTO_ATTEMPTS = 3  # tries to carry out an ad decision before handing it back to the merchant


@dataclass(frozen=True)
class Policy:
    confirmed: bool
    level: int
    limit: float


ASK_EVERYTHING = Policy(confirmed=False, level=0, limit=0.0)


def policy_for(db: Session, user_id: str) -> Policy:
    from routers.marketing_os import AutonomySettingsDB
    s = db.query(AutonomySettingsDB).filter(AutonomySettingsDB.user_id == user_id).first()
    if not s or not getattr(s, "confirmed_at", None):
        return ASK_EVERYTHING
    return Policy(confirmed=True, level=int(s.autonomy_level or 0), limit=max(0.0, float(s.approval_threshold_amount or 0.0)))


def may_auto_approve(policy: Policy, action_type: str, cost: float) -> bool:
    """True when Grot may approve this on the merchant's behalf."""
    if not policy.confirmed:
        return False
    cost = float(cost or 0.0)
    if action_type == "ad_pause":
        return policy.level >= STOP_ADS_LEVEL
    if cost < 0 or cost > policy.limit:
        return False
    if action_type == "approve_gig_payout":
        return policy.level >= CREATOR_PAYMENTS_LEVEL
    if action_type == "ad_launch":
        return policy.level >= AD_BUDGETS_LEVEL
    return False


def _money(amount: float, currency: Optional[str]) -> str:
    cur = (currency or "NGN").upper()
    return f"₦{amount:,.0f}" if cur == "NGN" else f"{cur} {amount:,.0f}"


def approve_as_grot(db: Session, gate, currency: Optional[str] = None) -> None:
    """Mark an approval as decided by Grot and tell the merchant why."""
    from datetime import datetime
    gate.status = "approved"
    gate.decided_by = "grot"
    gate.reviewed_at = datetime.utcnow()
    if gate.action_type == "ad_pause":
        message = f"{gate.title}: Grot did this for you because the ad wasn't bringing sales. You can change this in Settings."
    else:
        message = (f"{gate.title}: Grot approved {_money(gate.cost_amount or 0.0, currency)} for you because it's "
                   f"under your limit. You can change your limit in Settings.")
    try:
        from routers.marketing_network import _create_notification
        _create_notification(db=db, user_id=gate.user_id, role="merchant", notif_type="info",
                             title="Grot approved something for you", message=message)
    except Exception as e:  # a missing notification must not undo the decision
        logger.info(f"[autonomy] notify skipped: {e}")


def maybe_auto_approve(db: Session, gate, currency: Optional[str] = None) -> bool:
    """Approve `gate` as Grot if the merchant's settings allow it. Returns True if it did."""
    if gate.status != "pending_merchant":
        return False
    if not may_auto_approve(policy_for(db, gate.user_id), gate.action_type, gate.cost_amount or 0.0):
        return False
    approve_as_grot(db, gate, currency)
    return True
