"""
The 14-day review rule for creator work (pure helpers, no database imports).

A merchant has 14 days to approve or reject work that's waiting for them. They're
reminded on day 3, 7 and 12. On day 14:
  - a tracked store sale on a bounty whose merchant accepted the 14-day term is paid;
  - anything else (submitted work, gigs, older bounties) goes to MoniGrot's review team.
"""
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

REVIEW_DEADLINE_DAYS = 14
REMINDER_DAYS = (3, 7, 12)

# Dispute states in which the 14-day rule can still pay a tracked sale.
_PAYABLE_DISPUTE_STATES = (None, "none", "arbitrated_approved")


def review_started(item: Any, fallback_attr: str = "created_at") -> Optional[datetime]:
    return getattr(item, "review_started_at", None) or getattr(item, fallback_attr, None)


def review_due(item: Any, fallback_attr: str = "created_at") -> Optional[datetime]:
    start = review_started(item, fallback_attr)
    return start + timedelta(days=REVIEW_DEADLINE_DAYS) if start else None


def reminder_level(age: timedelta) -> int:
    """How many reminders should have gone out by this age (0-3)."""
    return sum(1 for d in REMINDER_DAYS if age >= timedelta(days=d))


def is_tracked_sale(conv: Any) -> bool:
    return (conv.verification_method or "").startswith("store_webhook:")


def pays_at_deadline(conv: Any, bounty: Any) -> bool:
    """True when the 14-day rule pays this conversion instead of sending it to the team."""
    return bool(
        is_tracked_sale(conv)
        and getattr(bounty, "deadline_terms_accepted_at", None)
        and conv.dispute_status in _PAYABLE_DISPUTE_STATES
    )


def conversion_review_deadline(conv: Any, bounty: Any) -> Dict[str, Any]:
    """Fields the merchant's review list shows: when it's due and what happens then."""
    if conv.status not in ("pending_escrow", "insufficient_escrow"):
        return {"review_due_at": None, "after_deadline": None, "in_team_review": False}
    due = review_due(conv)
    return {
        "review_due_at": due.isoformat() if due else None,
        "after_deadline": "paid" if pays_at_deadline(conv, bounty) else "team_review",
        "in_team_review": bool(conv.admin_review_at),
    }


def gig_review_deadline(gig: Any) -> Dict[str, Any]:
    if gig.status != "ai_approved":
        return {"review_due_at": None, "after_deadline": None, "in_team_review": False}
    due = review_due(gig, "updated_at")
    return {
        "review_due_at": due.isoformat() if due else None,
        "after_deadline": "team_review",
        "in_team_review": bool(gig.admin_review_at),
    }


def money(amount: float, currency: Optional[str]) -> str:
    cur = (currency or "NGN").upper()
    if cur == "NGN":
        return f"₦{amount:,.0f}"
    return f"{cur} {amount:,.2f}"
