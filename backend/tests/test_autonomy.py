"""Grot approves things on its own only when the merchant chose that, and only under their limit."""
import uuid
from datetime import datetime
from unittest.mock import AsyncMock, patch

from organism.autonomy import ASK_EVERYTHING, Policy, may_auto_approve, maybe_auto_approve
from routers.marketing_os import (
    ApprovalGateDB, AutonomySettingsDB, MarketingProjectDB, SubmitGigRequest, WorkOrderGigDB,
    autonomy_action_failed, autonomy_pending_actions, AutonomyActionFailed, submit_gig_deliverable,
)


def test_nothing_is_automatic_until_the_merchant_chooses():
    assert not may_auto_approve(ASK_EVERYTHING, "approve_gig_payout", 1)
    assert not may_auto_approve(ASK_EVERYTHING, "ad_pause", 0)
    assert not may_auto_approve(Policy(False, 95, 1_000_000), "ad_launch", 10)


def test_levels_and_limit():
    creators = Policy(True, 80, 50_000)
    both = Policy(True, 90, 50_000)
    ask = Policy(True, 50, 50_000)
    assert may_auto_approve(creators, "approve_gig_payout", 50_000)
    assert not may_auto_approve(creators, "approve_gig_payout", 50_001)   # above the limit
    assert not may_auto_approve(creators, "ad_launch", 10_000)            # ads need level 90
    assert may_auto_approve(both, "ad_launch", 10_000)
    assert not may_auto_approve(both, "ad_launch", 60_000)
    assert may_auto_approve(creators, "ad_pause", 0)                      # stopping a failing ad saves money
    assert not may_auto_approve(ask, "ad_pause", 0)
    assert not may_auto_approve(ask, "approve_gig_payout", 1)
    assert not may_auto_approve(both, "spend_budget", 1)                  # unknown kinds always ask


def _settings(db, user, level, limit, confirmed=True):
    db.add(AutonomySettingsDB(user_id=user, autonomy_level=level, approval_threshold_amount=limit,
                              confirmed_at=datetime.utcnow() if confirmed else None))
    db.commit()


def _gate(db, user, action_type="ad_launch", cost=10_000):
    g = ApprovalGateDB(project_id=f"proj_{uuid.uuid4().hex[:8]}", user_id=user, title="Run ads on Facebook and Instagram",
                       action_type=action_type, description="x", cost_amount=cost, status="pending_merchant")
    db.add(g)
    db.commit()
    return g


def test_default_settings_never_approve(db_session):
    user = f"u_{uuid.uuid4().hex[:8]}"
    _settings(db_session, user, 90, 1_000_000, confirmed=False)  # row created with defaults, never saved
    g = _gate(db_session, user)
    assert maybe_auto_approve(db_session, g) is False
    assert g.status == "pending_merchant"


def test_grot_approves_under_limit_and_it_is_queued_for_the_web_app(db_session):
    user = f"u_{uuid.uuid4().hex[:8]}"
    _settings(db_session, user, 90, 20_000)
    small, big = _gate(db_session, user, cost=15_000), _gate(db_session, user, cost=25_000)
    assert maybe_auto_approve(db_session, small) and small.status == "approved" and small.decided_by == "grot"
    assert not maybe_auto_approve(db_session, big) and big.status == "pending_merchant"
    db_session.commit()

    import asyncio
    queued = asyncio.run(autonomy_pending_actions(db_session))["actions"]
    assert any(a["gate_id"] == small.id for a in queued)
    assert not any(a["gate_id"] == big.id for a in queued)

    # three failed tries hand it back to the merchant
    for _ in range(3):
        out = asyncio.run(autonomy_action_failed(small.id, AutonomyActionFailed(reason="token expired"), db_session))
    db_session.refresh(small)
    assert out["handed_back"] and small.status == "pending_merchant" and small.decided_by is None


def _gig(db, user, budget):
    project = MarketingProjectDB(id=f"proj_{uuid.uuid4().hex[:8]}", user_id=user, title="T", deadline="2026-12-31",
                                 status="active", current_stage="CREATE", budget_currency="NGN")
    db.add(project)
    db.flush()
    gig = WorkOrderGigDB(id=f"gig_{uuid.uuid4().hex[:8]}", project_id=project.id, user_id=user, title="Banner",
                         deliverable_type="design", role_needed="Designer", brief="b", budget=budget,
                         deadline="2026-12-31", status="in_progress")
    db.add(gig)
    db.commit()
    return gig


GOOD_AUDIT = {"score": 92, "recommendation": "approve", "dimensions_check": "PASSED", "brand_alignment": "HIGH",
              "policy_check": "CLEAN", "issues": []}


def _submit(db, gig):
    import asyncio
    with patch("routers.marketing_os.gemini.generate_reasoning", new=AsyncMock(return_value=dict(GOOD_AUDIT))):
        return asyncio.run(submit_gig_deliverable(gig.id, SubmitGigRequest(deliverable_url="https://example.com/a.png"), db))


def test_creator_work_under_limit_is_approved_by_grot(db_session):
    user = f"u_{uuid.uuid4().hex[:8]}"
    _settings(db_session, user, 80, 30_000)
    gig = _gig(db_session, user, 20_000)
    _submit(db_session, gig)
    db_session.refresh(gig)
    assert gig.status == "merchant_approved" and gig.decided_by == "grot"
    gate = db_session.query(ApprovalGateDB).filter(ApprovalGateDB.gig_id == gig.id).one()
    assert gate.status == "approved" and gate.decided_by == "grot"


def test_creator_work_above_limit_waits_for_the_merchant(db_session):
    user = f"u_{uuid.uuid4().hex[:8]}"
    _settings(db_session, user, 80, 10_000)
    gig = _gig(db_session, user, 20_000)
    _submit(db_session, gig)
    db_session.refresh(gig)
    assert gig.status == "ai_approved"
    gate = db_session.query(ApprovalGateDB).filter(ApprovalGateDB.gig_id == gig.id).one()
    assert gate.status == "pending_merchant" and gate.decided_by is None
