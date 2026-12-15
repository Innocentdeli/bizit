"""The runner's free steps: Grot writes an email or Page post, nothing is sent until the merchant
approves, the web app reports the result, and a promoter deal step ticks itself off."""
import asyncio
import json
import uuid
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

import organism.campaign_runner as runner
from organism.autonomy import Policy, may_auto_approve
from routers.marketing_os import (
    ApprovalGateDB, GateCarriedOutRequest, GateClaimRequest, MarketingProjectDB, PlanStepDB,
    gate_carried_out, gate_claim_send,
)


def _project(db, **over):
    p = MarketingProjectDB(
        id=f"proj_{uuid.uuid4().hex[:8]}", user_id=f"u_{uuid.uuid4().hex[:8]}", title="Leather loafers",
        objective_type="customers", target_count=20, target_unit="customers", budget_total=100000.0,
        budget_currency="NGN", deadline=(datetime.utcnow() + timedelta(days=30)).date().isoformat(),
        status="active", strategy_plan="{}", team_roster="[]", destination_url="https://shop.example/loafers",
    )
    for k, v in over.items():
        setattr(p, k, v)
    db.add(p)
    db.commit()
    return p


def _step(db, project, kind):
    s = PlanStepDB(project_id=project.id, position=1, kind=kind, title=runner.STEP_TITLES[kind], status="pending")
    db.add(s)
    db.commit()
    return s


EMAIL = {"subject": "New loafers are in", "body": "Hi {{first_name}}, our new loafers are in. See them here."}


def _run(db, project, step, kind):
    return asyncio.run(runner._message_step(db, project, step, kind))


def test_no_contacts_skips_and_no_page_skips(db_session, monkeypatch):
    p = _project(db_session)
    monkeypatch.setattr(runner, "email_recipient_count", lambda _db, _u: 0)
    monkeypatch.setattr(runner, "facebook_page_connected", lambda _db, _u: False)
    email, post = _step(db_session, p, "email_customers"), _step(db_session, p, "facebook_post")
    _run(db_session, p, email, "email_customers")
    _run(db_session, p, post, "facebook_post")
    assert email.status == "skipped" and "CRM" in email.note
    assert post.status == "skipped" and "Facebook Page" in post.note
    assert db_session.query(ApprovalGateDB).filter(ApprovalGateDB.project_id == p.id).count() == 0


def test_needs_the_link_before_writing(db_session, monkeypatch):
    p = _project(db_session, destination_url=None)
    monkeypatch.setattr(runner, "email_recipient_count", lambda _db, _u: 12)
    s = _step(db_session, p, "email_customers")
    _run(db_session, p, s, "email_customers")
    assert s.status == "waiting" and s.waiting_on == "merchant" and "link" in s.note


def test_email_written_approved_sent(db_session, monkeypatch):
    p = _project(db_session)
    monkeypatch.setattr(runner, "email_recipient_count", lambda _db, _u: 42)
    monkeypatch.setattr(runner, "_draft_message", AsyncMock(return_value=dict(EMAIL)))
    s = _step(db_session, p, "email_customers")
    _run(db_session, p, s, "email_customers")
    db_session.commit()
    gate = db_session.query(ApprovalGateDB).filter(ApprovalGateDB.project_id == p.id).one()
    assert gate.status == "pending_merchant" and gate.cost_amount == 0
    assert "42 customers" in gate.title and EMAIL["subject"] in gate.description
    assert s.status == "waiting" and s.waiting_on == "merchant"

    # Grot never sends one on its own, whatever the merchant's level and limit.
    assert not may_auto_approve(Policy(True, 100, 10_000_000), "email_customers", 0)

    # Not approved yet: the web app can't claim it.
    with pytest.raises(HTTPException):
        asyncio.run(gate_claim_send(gate.id, GateClaimRequest(requester_user_id=p.user_id), db_session))

    gate.status = "approved"
    gate.reviewed_at = datetime.utcnow()
    db_session.commit()
    with pytest.raises(HTTPException):  # someone else's approval
        asyncio.run(gate_claim_send(gate.id, GateClaimRequest(requester_user_id="other"), db_session))
    claimed = asyncio.run(gate_claim_send(gate.id, GateClaimRequest(requester_user_id=p.user_id), db_session))
    assert claimed["details"]["subject"] == EMAIL["subject"]
    with pytest.raises(HTTPException):  # can't be sent twice at once
        asyncio.run(gate_claim_send(gate.id, GateClaimRequest(requester_user_id=p.user_id), db_session))

    asyncio.run(gate_carried_out(gate.id, GateCarriedOutRequest(requester_user_id=p.user_id, ok=True,
                                                                 summary="Sent to 42 customers."), db_session))
    _run(db_session, p, s, "email_customers")
    assert s.status == "done" and s.note == "Sent to 42 customers."
    with pytest.raises(HTTPException):  # used
        asyncio.run(gate_claim_send(gate.id, GateClaimRequest(requester_user_id=p.user_id), db_session))


def test_failed_send_goes_back_to_the_merchant_with_the_reason(db_session, monkeypatch):
    p = _project(db_session)
    monkeypatch.setattr(runner, "facebook_page_connected", lambda _db, _u: True)
    monkeypatch.setattr(runner, "_draft_message", AsyncMock(return_value={"text": "New loafers are in."}))
    s = _step(db_session, p, "facebook_post")
    _run(db_session, p, s, "facebook_post")
    db_session.commit()
    gate = db_session.query(ApprovalGateDB).filter(ApprovalGateDB.project_id == p.id).one()
    gate.status = "approved"
    gate.reviewed_at = datetime.utcnow()
    db_session.commit()
    asyncio.run(gate_claim_send(gate.id, GateClaimRequest(requester_user_id=p.user_id), db_session))
    asyncio.run(gate_carried_out(gate.id, GateCarriedOutRequest(
        requester_user_id=p.user_id, ok=False, summary="Facebook didn't accept the post. Try reconnecting your Page."),
        db_session))
    db_session.refresh(gate)
    assert gate.status == "pending_merchant" and gate.consumed_at is None
    _run(db_session, p, s, "facebook_post")
    assert s.status == "waiting" and "reconnecting your Page" in s.note
    # Approving again lets it be claimed again.
    gate.status = "approved"
    gate.reviewed_at = datetime.utcnow()
    db_session.commit()
    assert asyncio.run(gate_claim_send(gate.id, GateClaimRequest(requester_user_id=p.user_id), db_session))["ok"]


def test_send_that_never_reports_back_is_handed_back(db_session, monkeypatch):
    p = _project(db_session)
    s = _step(db_session, p, "facebook_post")
    gate = ApprovalGateDB(project_id=p.id, user_id=p.user_id, title="Post", action_type="facebook_post", description="x",
                          cost_amount=0.0, status="approved", reviewed_at=datetime.utcnow() - timedelta(hours=1),
                          details=json.dumps({"text": "x", "sending_at": datetime.utcnow().isoformat()}))
    db_session.add(gate)
    db_session.commit()
    _run(db_session, p, s, "facebook_post")
    assert gate.status == "pending_merchant" and s.waiting_on == "merchant"


def test_declined_stays_declined(db_session, monkeypatch):
    p = _project(db_session)
    monkeypatch.setattr(runner, "email_recipient_count", lambda _db, _u: 5)
    draft = AsyncMock(return_value=dict(EMAIL))
    monkeypatch.setattr(runner, "_draft_message", draft)
    s = _step(db_session, p, "email_customers")
    db_session.add(ApprovalGateDB(project_id=p.id, user_id=p.user_id, title="Email", action_type="email_customers",
                                  description="x", cost_amount=0.0, status="rejected"))
    db_session.commit()
    _run(db_session, p, s, "email_customers")
    assert s.status == "skipped" and draft.await_count == 0


def test_promoter_deal_step(db_session, monkeypatch):
    p = _project(db_session)
    s = _step(db_session, p, "promoter_deal")
    monkeypatch.setattr("organism.promoter_deal_results._merchant_link", lambda _db, _u: None)
    asyncio.run(runner._promoter_deal(db_session, p, s))
    assert s.status == "waiting" and "Connect BizitPay" in s.note

    monkeypatch.setattr("organism.promoter_deal_results._merchant_link", lambda _db, _u: "link_1")
    monkeypatch.setattr("organism.bizitpay.configured", lambda: True)
    with patch("organism.bizitpay.list_merchant_deals", new=AsyncMock(return_value=[{"id": "d1", "isActive": False}])):
        asyncio.run(runner._promoter_deal(db_session, p, s))
    assert s.status == "waiting" and "Create a promoter deal" in s.note
    with patch("organism.bizitpay.list_merchant_deals", new=AsyncMock(return_value=[{"id": "d2", "isActive": True}])):
        asyncio.run(runner._promoter_deal(db_session, p, s))
    assert s.status == "done"


def test_google_needs_the_developer_token(db_session, monkeypatch):
    monkeypatch.delenv("GOOGLE_ADS_DEVELOPER_TOKEN", raising=False)
    from contextlib import contextmanager

    class FakeResult:
        def fetchall(self):
            return [("google",), ("meta",)]

    class FakeDb:
        @contextmanager
        def begin_nested(self):
            yield

        def execute(self, *_a, **_k):
            return FakeResult()

    assert runner.connected_ad_platforms(FakeDb(), "u") == ["meta"]
    monkeypatch.setenv("GOOGLE_ADS_DEVELOPER_TOKEN", "tok")
    assert runner.connected_ad_platforms(FakeDb(), "u") == ["google", "meta"]
    assert runner.ad_budget_in_plan(MarketingProjectDB(strategy_plan=json.dumps(
        {"channel_mix": [{"channel": "google_search", "budget": 5000}, {"channel": "meta_ads", "budget": 1000}]}))) == 6000
