"""
An AI appeal review can side with a creator, but it can't pay on the merchant's
behalf: the work goes back to the merchant, who decides again. One appeal each.
"""
import asyncio
import uuid

import pytest
from fastapi import HTTPException

import routers.marketing_network as mn
import routers.marketing_os as mos
from routers.marketing_network import (
    AppealConversionRequest,
    BountyClaimDB,
    BountyConversionDB,
    CampaignBountyDB,
    DistributorWalletDB,
    ReviewConversionRequest,
    appeal_conversion,
    review_conversion,
)
from routers.marketing_os import (
    AppealGigRequest,
    ApprovalGateDB,
    MarketingProjectDB,
    WorkforceTalentDB,
    WorkOrderGigDB,
    appeal_gig_deliverable,
)

OVERRULE = {"decision": "overrule_merchant", "verdict_summary": "The video follows the brief.", "rationale": "ok"}


def _balance(db, user_id):
    db.expire_all()
    w = db.query(DistributorWalletDB).filter(DistributorWalletDB.user_id == user_id).first()
    return (w.cleared_balance or 0.0) if w else 0.0


def _rejected_work(db, creator):
    b = CampaignBountyDB(
        id=f"bounty_{uuid.uuid4().hex[:8]}", user_id="merchant_a", title="Clips", category="media",
        payout_type="per_sale", payout_amount=2000.0, is_percentage=False, escrow_total=10000.0,
        escrow_remaining=10000.0, currency="NGN", destination_url="https://shop.example", status="active",
    )
    c = BountyClaimDB(id=f"claim_{uuid.uuid4().hex[:8]}", bounty_id=b.id, marketer_id=creator,
                      tracking_code=f"AP-{uuid.uuid4().hex[:6].upper()}", stake_locked=500.0, stake_status="slashed")
    conv = BountyConversionDB(bounty_id=b.id, claim_id=c.id, customer_identifier="x", payout_amount=2000.0,
                              platform_fee=0.0, status="rejected")
    db.add_all([b, c, conv])
    db.commit()
    return b, c, conv


def test_bounty_appeal_win_goes_back_to_the_merchant(db_session, monkeypatch):
    creator = f"creator_{uuid.uuid4().hex[:6]}"
    b, c, conv = _rejected_work(db_session, creator)

    async def verdict(*_a, **_k):
        return OVERRULE
    monkeypatch.setattr(mn, "_run_dispute_arbitration", verdict)
    asyncio.run(appeal_conversion(conv.id, AppealConversionRequest(requester_user_id=creator, appeal_reason="It matches"), db_session))

    db_session.expire_all()
    conv = db_session.get(BountyConversionDB, conv.id)
    assert conv.status == "pending_escrow" and conv.dispute_status == "arbitrated_approved"
    assert db_session.get(BountyClaimDB, c.id).stake_status == "locked"
    assert db_session.get(CampaignBountyDB, b.id).escrow_remaining == 10000.0
    assert _balance(db_session, creator) == 0.0

    # The merchant decides; approving now pays the work and returns the stake.
    review_conversion(conv.id, ReviewConversionRequest(requester_user_id="merchant_a", action="approve"), db_session)
    assert _balance(db_session, creator) == 2500.0

    with pytest.raises(HTTPException):  # one appeal per submission
        asyncio.run(appeal_conversion(conv.id, AppealConversionRequest(requester_user_id=creator, appeal_reason="again"), db_session))


def test_gig_appeal_win_opens_an_approval_instead_of_paying(db_session, monkeypatch):
    email = f"{uuid.uuid4().hex[:6]}@creator.test"
    t = WorkforceTalentDB(name="Ada", email=email, role="Video Producer")
    p = MarketingProjectDB(id=f"proj_{uuid.uuid4().hex[:8]}", user_id="merchant_g", title="P", deadline="2027-01-01",
                           status="active", current_stage="CREATE", strategy_plan="{}", team_roster="[]")
    db_session.add_all([t, p])
    db_session.flush()
    gig = WorkOrderGigDB(id=f"gig_{uuid.uuid4().hex[:8]}", project_id=p.id, user_id="merchant_g", title="Reel",
                         deliverable_type="video", role_needed="Video Producer", brief="b", budget=15000.0,
                         deadline="2027-01-01", status="revision_requested", assigned_talent_id=t.id)
    db_session.add(gig)
    db_session.commit()

    async def verdict(*_a, **_k):
        return OVERRULE
    monkeypatch.setattr(mos, "_run_creator_gig_arbitration", verdict)
    asyncio.run(appeal_gig_deliverable(gig.id, AppealGigRequest(appeal_reason="Done as asked", requester_email=email), db_session))

    db_session.expire_all()
    gig = db_session.get(WorkOrderGigDB, gig.id)
    assert gig.status == "ai_approved"  # waiting for the merchant, not cleared for payout
    gate = db_session.query(ApprovalGateDB).filter(ApprovalGateDB.gig_id == gig.id).one()
    assert gate.status == "pending_merchant" and gate.cost_amount == 15000.0
    assert db_session.get(MarketingProjectDB, p.id).budget_spent in (0, 0.0, None)
