"""
Review deadlines and MoniGrot's review queue for creator work.

- run_review_deadlines(): the scheduled job (every 15 min). Reminds merchants on day
  3, 7 and 12; on day 14 pays tracked sales the merchant agreed to the term for, and
  sends everything else to the team queue. See organism/review_deadline.py.
- /admin/reviews: platform admins (PLATFORM_ADMIN_EMAILS) list and decide queued work.
  Work also lands here when a creator's appeal couldn't be decided automatically.

Merchants can still approve or reject anything in the queue until the team decides.
"""
import json
import logging
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from auth.internal import require_internal_caller
from database.database import get_db
from organism.review_deadline import (
    REVIEW_DEADLINE_DAYS,
    is_tracked_sale,
    money,
    pays_at_deadline,
    reminder_level,
    review_due,
    review_started,
)

logger = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(require_internal_caller)])

OVERDUE_MESSAGE = (
    "You have creator work that has waited more than 14 days for your review. "
    "Please review it first, then you can start new creator work."
)
_DEADLINE_NOTE = "Paid automatically: not reviewed within 14 days."


def _date(d: datetime) -> str:
    return d.strftime("%d %b %Y").lstrip("0")


# ── The scheduled job ────────────────────────────────────────────────────────

def run_review_deadlines(db: Session) -> Dict[str, Any]:
    from routers.marketing_network import (
        BountyClaimDB, BountyConversionDB, CampaignBountyDB, _create_notification, release_conversion,
    )
    from routers.marketing_os import MarketingProjectDB, WorkOrderGigDB

    now = datetime.utcnow()
    deadline = timedelta(days=REVIEW_DEADLINE_DAYS)
    paid = reminded = to_team = 0
    paid_total = 0.0

    waiting = db.query(BountyConversionDB).filter(
        BountyConversionDB.status == "pending_escrow",
        BountyConversionDB.admin_review_at.is_(None),
    ).with_for_update(skip_locked=True).all()

    for conv in waiting:
        conv.auto_release_at = None  # legacy column; the 14-day rule below replaces it
        bounty = db.query(CampaignBountyDB).filter(CampaignBountyDB.id == conv.bounty_id).first()
        if not bounty:
            continue
        claim = db.query(BountyClaimDB).filter(BountyClaimDB.id == conv.claim_id).first()
        start = review_started(conv)
        if not start:
            continue
        age = now - start
        amount = money(conv.payout_amount or 0.0, bounty.currency)

        if age >= deadline:
            if pays_at_deadline(conv, bounty) and (bounty.escrow_remaining or 0.0) >= (conv.payout_amount or 0.0):
                release_conversion(db, conv, bounty, claim, _DEADLINE_NOTE, decided_by="deadline")
                _create_notification(
                    db=db, user_id=bounty.user_id, role="merchant", notif_type="info",
                    title="Sale paid automatically",
                    message=(f"A tracked sale on '{bounty.title}' wasn't reviewed within 14 days, so {amount} "
                             f"was paid to the creator, as agreed when you posted the bounty."),
                )
                paid += 1
                paid_total += conv.payout_amount or 0.0
            else:
                conv.admin_review_at = now
                _create_notification(
                    db=db, user_id=bounty.user_id, role="merchant", notif_type="needs_review",
                    title="Sent to MoniGrot's review team",
                    message=(f"Work on '{bounty.title}' wasn't reviewed within 14 days, so our team will now review it "
                             f"and decide on the {amount} payment. You can still approve or reject it until they do. "
                             f"New creator work is paused until it's settled."),
                )
                if claim:
                    _create_notification(
                        db=db, user_id=claim.marketer_id, role="distributor", notif_type="info",
                        title="Our team is reviewing your work",
                        message=f"The merchant didn't review your work for '{bounty.title}' in time, so MoniGrot's team is reviewing it now.",
                    )
                to_team += 1
            continue

        level = reminder_level(age)
        if level > (conv.reminders_sent or 0):
            due = review_due(conv)
            then = ("it will be paid automatically, as agreed when you posted the bounty"
                    if pays_at_deadline(conv, bounty) else "MoniGrot's team will review it and decide")
            message = f"A creator has been waiting {age.days} days for {amount} on '{bounty.title}'. Please approve or reject it."
            if level >= 3 and due:
                message += f" If you don't respond by {_date(due)}, {then}."
            _create_notification(
                db=db, user_id=bounty.user_id, role="merchant", notif_type="needs_review",
                title="Work waiting for your review", message=message,
            )
            if claim and not conv.reminders_sent:
                _create_notification(
                    db=db, user_id=claim.marketer_id, role="distributor", notif_type="info",
                    title="Still waiting for review",
                    message=f"Your submission for '{bounty.title}' is still waiting for the merchant. We've reminded them.",
                )
            conv.reminders_sent = level
            conv.review_reminded_at = now
            reminded += 1

    gigs = db.query(WorkOrderGigDB).filter(
        WorkOrderGigDB.status == "ai_approved",
        WorkOrderGigDB.admin_review_at.is_(None),
    ).with_for_update(skip_locked=True).all()

    for gig in gigs:
        start = review_started(gig, "updated_at")
        if not start:
            continue
        age = now - start
        project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == gig.project_id).first()
        amount = money(gig.budget or 0.0, project.budget_currency if project else "NGN")
        if age >= deadline:
            gig.admin_review_at = now
            _create_notification(
                db=db, user_id=gig.user_id, role="merchant", notif_type="needs_review",
                title="Sent to MoniGrot's review team",
                message=(f"'{gig.title}' wasn't reviewed within 14 days, so our team will now review it and decide "
                         f"on the {amount} payment. You can still approve it or ask for changes until they do. "
                         f"New creator work is paused until it's settled."),
            )
            to_team += 1
            continue
        level = reminder_level(age)
        if level > (gig.reminders_sent or 0):
            due = review_due(gig, "updated_at")
            message = f"A creator delivered '{gig.title}' {age.days} days ago and is waiting for {amount}. Please approve it or ask for changes."
            if level >= 3 and due:
                message += f" If you don't respond by {_date(due)}, MoniGrot's team will review it and decide."
            _create_notification(
                db=db, user_id=gig.user_id, role="merchant", notif_type="needs_review",
                title="Work waiting for your review", message=message,
            )
            gig.reminders_sent = level
            reminded += 1

    # Jobs a creator took but never delivered go back to Find work.
    from routers.marketing_os import release_stale_claims
    released = release_stale_claims(db, now)

    db.commit()
    return {
        "ok": True, "processed": paid, "reminded": reminded, "sent_to_team": to_team, "jobs_released": released,
        "total_amount_released": round(paid_total, 2), "timestamp": now.isoformat(),
    }


def has_overdue_reviews(db: Session, user_id: str) -> bool:
    """True while any of this merchant's work is in the team queue because they didn't review it."""
    from routers.marketing_network import BountyConversionDB, CampaignBountyDB
    from routers.marketing_os import WorkOrderGigDB

    conv = db.query(BountyConversionDB.id).join(
        CampaignBountyDB, CampaignBountyDB.id == BountyConversionDB.bounty_id
    ).filter(
        CampaignBountyDB.user_id == user_id,
        BountyConversionDB.status.in_(("pending_escrow", "insufficient_escrow")),
        BountyConversionDB.admin_review_at.isnot(None),
    ).first()
    if conv:
        return True
    gig = db.query(WorkOrderGigDB.id).filter(
        WorkOrderGigDB.user_id == user_id,
        WorkOrderGigDB.status == "ai_approved",
        WorkOrderGigDB.admin_review_at.isnot(None),
    ).first()
    return gig is not None


# ── Platform admin queue ─────────────────────────────────────────────────────

def _admin_emails() -> List[str]:
    return [e.strip().lower() for e in os.getenv("PLATFORM_ADMIN_EMAILS", "").split(",") if e.strip()]


def _user_email(db: Session, user_id: str) -> Optional[str]:
    try:
        with db.begin_nested():
            row = db.execute(text('SELECT email FROM "User" WHERE id = :id'), {"id": user_id}).first()
        return row[0] if row else None
    except Exception:
        return None


def require_platform_admin(db: Session, user_id: str) -> None:
    """Second check (the web app checks first). Fails closed when the list is empty."""
    allowed = _admin_emails()
    email = _user_email(db, user_id) if user_id else None
    if not allowed or not email or email.lower() not in allowed:
        raise HTTPException(status_code=403, detail="Platform admin access required.")


def _summary(raw: Optional[str], *keys: str) -> Optional[str]:
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    for k in keys:
        if data.get(k):
            return str(data[k])[:600]
    return None


@router.get("/reviews")
def list_review_queue(requester_user_id: str, db: Session = Depends(get_db)):
    from routers.marketing_network import BountyClaimDB, BountyConversionDB, CampaignBountyDB
    from routers.marketing_os import MarketingProjectDB, WorkforceTalentDB, WorkOrderGigDB

    require_platform_admin(db, requester_user_id)
    items: List[Dict[str, Any]] = []

    convs = db.query(BountyConversionDB).filter(or_(
        (BountyConversionDB.status.in_(("pending_escrow", "insufficient_escrow")))
        & BountyConversionDB.admin_review_at.isnot(None),
        BountyConversionDB.dispute_status == "pending_review",
    )).all()
    for c in convs:
        b = db.query(CampaignBountyDB).filter(CampaignBountyDB.id == c.bounty_id).first()
        claim = db.query(BountyClaimDB).filter(BountyClaimDB.id == c.claim_id).first()
        appeal = c.dispute_status == "pending_review"
        items.append({
            "kind": "conversion", "id": c.id,
            "reason": "appeal" if appeal else "not_reviewed",
            "title": b.title if b else "Bounty",
            "work_type": "Tracked sale" if is_tracked_sale(c) else "Submitted work",
            "amount": c.payout_amount or 0.0, "currency": (b.currency if b else None) or "NGN",
            "sale_amount": c.sale_amount or 0.0,
            "merchant_user_id": b.user_id if b else None,
            "creator": claim.marketer_id if claim else None,
            "link": c.proof_url,
            "creator_notes": c.submission_notes,
            "brief": b.requirements if b else None,
            "check_score": c.ai_audit_score,
            "check_summary": _summary(c.ai_audit_result, "summary", "verdict", "rationale"),
            "merchant_notes": c.review_notes,
            "appeal_reason": c.dispute_reason if appeal else None,
            "appeal_summary": _summary(c.arbitration_verdict, "verdict_summary", "rationale") if appeal else None,
            "waiting_since": (c.admin_review_at or c.created_at).isoformat() if (c.admin_review_at or c.created_at) else None,
        })

    gigs = db.query(WorkOrderGigDB).filter(or_(
        (WorkOrderGigDB.status == "ai_approved") & WorkOrderGigDB.admin_review_at.isnot(None),
        WorkOrderGigDB.dispute_status == "pending_review",
    )).all()
    for g in gigs:
        project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == g.project_id).first()
        talent = db.query(WorkforceTalentDB).filter(WorkforceTalentDB.id == g.assigned_talent_id).first() if g.assigned_talent_id else None
        appeal = g.dispute_status == "pending_review"
        audit = {}
        try:
            audit = json.loads(g.ai_quality_audit) if g.ai_quality_audit else {}
        except Exception:
            audit = {}
        items.append({
            "kind": "gig", "id": g.id,
            "reason": "appeal" if appeal else "not_reviewed",
            "title": g.title, "work_type": f"Gig: {g.role_needed}",
            "amount": g.budget or 0.0, "currency": (project.budget_currency if project else None) or "NGN",
            "sale_amount": None,
            "merchant_user_id": g.user_id,
            "creator": (talent.name if talent else None),
            "link": g.deliverable_url,
            "creator_notes": None,
            "brief": g.brief,
            "check_score": audit.get("score") if isinstance(audit, dict) else None,
            "check_summary": (str(audit.get("summary") or audit.get("feedback") or "")[:600] or None) if isinstance(audit, dict) else None,
            "merchant_notes": audit.get("merchant_revision_notes") if isinstance(audit, dict) else None,
            "appeal_reason": g.dispute_reason if appeal else None,
            "appeal_summary": _summary(g.arbitration_verdict, "verdict_summary", "rationale") if appeal else None,
            "waiting_since": (g.admin_review_at or g.updated_at).isoformat() if (g.admin_review_at or g.updated_at) else None,
        })

    items.sort(key=lambda i: i["waiting_since"] or "")
    return {"items": items}


class DecideReviewRequest(BaseModel):
    requester_user_id: str
    action: str  # approve | reject
    notes: Optional[str] = None


@router.post("/reviews/{kind}/{item_id}")
def decide_review(kind: str, item_id: str, req: DecideReviewRequest, db: Session = Depends(get_db)):
    require_platform_admin(db, req.requester_user_id)
    if req.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="Choose approve or reject.")
    notes = (req.notes or "").strip()
    if req.action == "reject" and not notes:
        raise HTTPException(status_code=400, detail="Say why, so the creator knows.")
    decided_by = f"admin:{req.requester_user_id}"
    if kind == "conversion":
        return _decide_conversion(db, item_id, req.action, notes, decided_by)
    if kind == "gig":
        return _decide_gig(db, item_id, req.action, notes, decided_by)
    raise HTTPException(status_code=404, detail="Not found")


def _decide_conversion(db: Session, conv_id: str, action: str, notes: str, decided_by: str):
    from routers.marketing_network import (
        BountyClaimDB, BountyConversionDB, CampaignBountyDB, _create_notification,
        reject_conversion, release_conversion,
    )
    conv = db.query(BountyConversionDB).filter(BountyConversionDB.id == conv_id).with_for_update().first()
    if not conv:
        raise HTTPException(status_code=404, detail="Not found")
    appeal = conv.dispute_status == "pending_review"
    queued = conv.status in ("pending_escrow", "insufficient_escrow") and conv.admin_review_at is not None
    if not (appeal or queued):
        raise HTTPException(status_code=409, detail="This has already been decided.")
    bounty = db.query(CampaignBountyDB).filter(CampaignBountyDB.id == conv.bounty_id).with_for_update().first()
    if not bounty:
        raise HTTPException(status_code=404, detail="Bounty not found")
    claim = db.query(BountyClaimDB).filter(BountyClaimDB.id == conv.claim_id).first()
    amount = money(conv.payout_amount or 0.0, bounty.currency)

    if action == "approve":
        if claim and claim.stake_status == "slashed":
            claim.stake_status = "locked"  # the rejection is overturned, so the stake is returned with the payment
        release_conversion(db, conv, bounty, claim, notes or "Approved by MoniGrot's review team.", decided_by=decided_by)
        verdict = f"approved the {amount} payment"
    elif appeal:
        # Already rejected by the merchant; the team upholds it.
        conv.review_notes = notes
        conv.decided_by = decided_by
        if claim:
            _create_notification(
                db=db, user_id=claim.marketer_id, role="distributor", notif_type="appeal_resolved",
                title="Your appeal was reviewed",
                message=f"MoniGrot's team reviewed your appeal for '{bounty.title}' and the rejection stands: {notes}",
            )
        verdict = "upheld your rejection"
    else:
        reject_conversion(db, conv, bounty, claim, notes, decided_by=decided_by, can_appeal=False)
        verdict = "turned down the payment"

    conv.dispute_status = "admin_decided"  # final: no further appeal
    _create_notification(
        db=db, user_id=bounty.user_id, role="merchant", notif_type="info",
        title="Our team made a decision",
        message=f"MoniGrot's team reviewed work on '{bounty.title}' and {verdict}.",
    )
    db.commit()
    return {"ok": True, "status": conv.status}


def _decide_gig(db: Session, gig_id: str, action: str, notes: str, decided_by: str):
    from routers.marketing_network import _create_notification
    from routers.marketing_os import ApprovalGateDB, WorkOrderGigDB, _clear_gig_for_payout

    gig = db.query(WorkOrderGigDB).filter(WorkOrderGigDB.id == gig_id).with_for_update().first()
    if not gig:
        raise HTTPException(status_code=404, detail="Not found")
    appeal = gig.dispute_status == "pending_review"
    queued = gig.status == "ai_approved" and gig.admin_review_at is not None
    if not (appeal or queued):
        raise HTTPException(status_code=409, detail="This has already been decided.")

    if action == "approve":
        _clear_gig_for_payout(db, gig, decided_by=decided_by)
        verdict = "approved the payment"
    else:
        gig.status = "revision_requested"
        gig.decided_by = decided_by
        try:
            audit = json.loads(gig.ai_quality_audit) if gig.ai_quality_audit else {}
        except Exception:
            audit = {}
        if not isinstance(audit, dict):
            audit = {}
        audit["merchant_revision_notes"] = notes
        gig.ai_quality_audit = json.dumps(audit)
        for gate in db.query(ApprovalGateDB).filter(
            ApprovalGateDB.gig_id == gig.id, ApprovalGateDB.status == "pending_merchant"
        ).all():
            gate.status = "rejected"
            gate.reviewed_at = datetime.utcnow()
        verdict = "asked the creator for changes"

    gig.dispute_status = "admin_decided"  # final: no further appeal
    _create_notification(
        db=db, user_id=gig.user_id, role="merchant", notif_type="info",
        title="Our team made a decision",
        message=f"MoniGrot's team reviewed '{gig.title}' and {verdict}.",
    )
    db.commit()
    return {"ok": True, "status": gig.status}
