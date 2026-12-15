"""
Campaign runner and learning loop: every plan step maps to something real, the
runner prepares ad requests but never approves or spends, nothing is sent without
approval, and the learning loop turns measured results into approvals.
"""
import json
import uuid
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

import organism.campaign_runner as runner
from organism.campaign_learning import verdict
from organism.campaign_runner import advance_project, ensure_plan
from routers.ads import PauseAdRequest, pause_ad
from routers.marketing_network import CampaignBountyDB
from routers.marketing_os import (
    AdDeploymentDB,
    ApprovalGateDB,
    CreateProjectRequest,
    DestinationRequest,
    MarketingProjectDB,
    PlanStepDB,
    RetentionRecipientDB,
    WorkOrderGigDB,
    create_marketing_project,
    set_project_destination,
)

PLAN = {"channel_mix": [
    {"channel": "meta_ads", "budget": 60000},
    {"channel": "google_ads", "budget": 20000},
    {"channel": "whatsapp", "budget": 20000},
]}
NO_AI = patch("routers.marketing_os.gemini.generate_reasoning", new=AsyncMock(return_value={"error": "off"}))


def _user():
    return f"merchant_{uuid.uuid4().hex[:8]}"


def _project(db, user, **over):
    p = MarketingProjectDB(
        id=f"proj_{uuid.uuid4().hex[:8]}", user_id=user, title="Leather loafers",
        objective_type="customers", target_count=20, target_unit="customers",
        budget_total=200000.0, budget_currency="NGN", deadline=(datetime.utcnow() + timedelta(days=40)).date().isoformat(),
        status="active", strategy_plan=json.dumps(PLAN), team_roster="[]", cac_ceiling=10000.0,
    )
    for k, v in over.items():
        setattr(p, k, v)
    db.add(p)
    db.commit()
    return p


def _steps(db, project):
    return {s.kind: s for s in db.query(PlanStepDB).filter(PlanStepDB.project_id == project.id).all()}


def _connected(monkeypatch, platforms):
    monkeypatch.setattr(runner, "connected_ad_platforms", lambda _db, _u: list(platforms))


def test_plan_has_only_real_steps(db_session):
    u = _user()
    p = _project(db_session, u)
    db_session.add(CampaignBountyDB(user_id=u, project_id=p.id, title="b", category="fashion", payout_type="per_sale", payout_amount=1000.0,
                                    destination_url="", status="awaiting_funding"))
    db_session.add(WorkOrderGigDB(project_id=p.id, user_id=u, title="Video", role_needed="Video Producer",
                                  brief="b", budget=10000.0, deadline="2027-01-31", status="open"))
    db_session.commit()
    kinds = [s.kind for s in ensure_plan(db_session, p)]
    assert kinds == ["fund_bounty", "hire_creators", "review_work", "promoter_deal", "email_customers",
                     "facebook_post", "launch_ads", "optimize"]


async def test_ads_step_waits_for_connection_then_link_then_prepares_request(db_session, monkeypatch):
    u = _user()
    p = _project(db_session, u)
    _connected(monkeypatch, [])
    with NO_AI:
        await advance_project(db_session, p)
    step = _steps(db_session, p)["launch_ads"]
    assert step.status == "waiting" and "Connect an ad account" in step.note

    _connected(monkeypatch, ["google", "meta"])
    with NO_AI:
        await advance_project(db_session, p)
    assert "link" in _steps(db_session, p)["launch_ads"].note

    p.destination_url = "https://shop.example/loafers"
    db_session.commit()
    with NO_AI:
        await advance_project(db_session, p)
        await advance_project(db_session, p)  # a second pass must not ask twice
    gates = db_session.query(ApprovalGateDB).filter(ApprovalGateDB.project_id == p.id,
                                                    ApprovalGateDB.action_type == "ad_launch").all()
    assert len(gates) == 1
    g = gates[0]
    assert g.status == "pending_merchant"  # never approved by the runner
    d = json.loads(g.details)
    assert d["platform"] == "meta"  # the connected platform the plan gave most money to
    assert d["destination_url"] == "https://shop.example/loafers"
    assert g.cost_amount <= 80000.0  # within what the plan set aside for ads
    assert _steps(db_session, p)["launch_ads"].waiting_on == "merchant"


async def test_ads_step_done_once_an_ad_exists(db_session, monkeypatch):
    u = _user()
    p = _project(db_session, u)
    db_session.add(AdDeploymentDB(user_id=u, project_id=p.id, gate_id="gate_x", platform="meta",
                                  approved_daily_budget=1000.0, daily_budget=1000.0, days=10))
    db_session.commit()
    _connected(monkeypatch, ["meta"])
    with NO_AI:
        await advance_project(db_session, p)
    assert _steps(db_session, p)["launch_ads"].status == "done"


async def test_bounty_step_follows_real_money(db_session, monkeypatch):
    u = _user()
    p = _project(db_session, u, strategy_plan="{}")
    b = CampaignBountyDB(user_id=u, project_id=p.id, title="b", category="fashion", payout_type="per_sale", payout_amount=1000.0,
                         destination_url="https://shop.example", status="awaiting_funding")
    db_session.add(b)
    db_session.commit()
    _connected(monkeypatch, [])
    with NO_AI:
        await advance_project(db_session, p)
    assert _steps(db_session, p)["fund_bounty"].status == "waiting"
    b.escrow_total, b.escrow_remaining, b.status = 5000.0, 5000.0, "active"
    db_session.commit()
    with NO_AI:
        await advance_project(db_session, p)
    assert _steps(db_session, p)["fund_bounty"].status == "done"


async def test_runner_never_sends_email_to_contact_lists(db_session, monkeypatch):
    u = _user()
    p = _project(db_session, u, current_stage="EXECUTE")
    db_session.add(RetentionRecipientDB(project_id=p.id, contact="owner@example.com", contact_type="email"))
    db_session.commit()
    _connected(monkeypatch, [])
    with NO_AI, patch("organism.mailer.send_transactional_email", return_value=True) as sent:
        await advance_project(db_session, p)
    sent.assert_not_called()


async def test_campaign_completes_when_target_reached(db_session, monkeypatch):
    u = _user()
    p = _project(db_session, u, target_count=5)
    db_session.add(AdDeploymentDB(user_id=u, project_id=p.id, gate_id="gate_y", platform="meta",
                                  approved_daily_budget=1000.0, daily_budget=1000.0, days=10,
                                  spend=20000.0, conversions=6, metrics_synced_at=datetime.utcnow()))
    db_session.commit()
    _connected(monkeypatch, ["meta"])
    with NO_AI:
        await advance_project(db_session, p)
    db_session.refresh(p)
    assert p.status == "completed"


def test_verdicts():
    assert verdict(5000, 0, 10000) == "too_early"
    assert verdict(25000, 0, 10000) == "no_results"
    assert verdict(40000, 2, 10000) == "poor"
    assert verdict(24000, 4, 10000) == "good"
    assert verdict(25000, 2, 10000) == "ok"


def _launch_gate(db, p, details):
    g = ApprovalGateDB(project_id=p.id, user_id=p.user_id, title="Run ads", action_type="ad_launch",
                       description="d", cost_amount=10000.0, status="approved", consumed_at=datetime.utcnow(),
                       details=json.dumps(details))
    db.add(g)
    db.commit()
    return g


async def test_learning_asks_to_stop_an_ad_that_brings_no_customers(db_session, monkeypatch):
    u = _user()
    p = _project(db_session, u)
    g = _launch_gate(db_session, p, {"platform": "meta", "daily_budget": 1000.0, "days": 10})
    dep = AdDeploymentDB(user_id=u, project_id=p.id, gate_id=g.id, platform="meta", platform_campaign_id="meta_cmp_1",
                         approved_daily_budget=1000.0, daily_budget=1000.0, days=10,
                         spend=25000.0, conversions=0, metrics_synced_at=datetime.utcnow())
    db_session.add(dep)
    db_session.commit()
    _connected(monkeypatch, ["meta"])
    with NO_AI:
        await advance_project(db_session, p)
        p.learning_json = json.dumps({**json.loads(p.learning_json), "updated_at": "2000-01-01T00:00:00"})
        await advance_project(db_session, p)  # learning again must not ask twice
    pauses = db_session.query(ApprovalGateDB).filter(ApprovalGateDB.project_id == p.id,
                                                     ApprovalGateDB.action_type == "ad_pause").all()
    assert len(pauses) == 1, (_steps(db_session, p)["optimize"].note, p.learning_json)
    assert pauses[0].status == "pending_merchant"
    assert json.loads(pauses[0].details)["deployment_id"] == dep.id
    assert "Approvals" in _steps(db_session, p)["optimize"].note

    # Approving it stops the ad (test token: no platform call).
    pauses[0].status = "approved"
    db_session.commit()
    pause_req = PauseAdRequest(user_id=u, project_id=p.id, gate_id=pauses[0].id, access_token="sandbox_x")
    await pause_ad(pause_req, db_session)
    db_session.refresh(dep)
    assert dep.status == "stopped"


async def test_pause_needs_the_merchants_approval(db_session):
    u = _user()
    p = _project(db_session, u)
    g = ApprovalGateDB(project_id=p.id, user_id=u, title="Stop", action_type="ad_pause", description="d",
                       status="pending_merchant", details=json.dumps({"deployment_id": "dep_none"}))
    db_session.add(g)
    db_session.commit()
    with pytest.raises(HTTPException) as e:
        await pause_ad(PauseAdRequest(user_id=u, project_id=p.id, gate_id=g.id, access_token="sandbox_x"), db_session)
    assert e.value.status_code == 403


async def test_learning_offers_more_of_a_winning_ad_within_budget(db_session, monkeypatch):
    u = _user()
    p = _project(db_session, u)
    g = _launch_gate(db_session, p, {"platform": "meta", "daily_budget": 1000.0, "days": 10,
                                     "headline": "Loafers", "destination_url": "https://shop.example"})
    db_session.add(AdDeploymentDB(user_id=u, project_id=p.id, gate_id=g.id, platform="meta", platform_campaign_id="meta_cmp_2",
                                  approved_daily_budget=1000.0, daily_budget=1000.0, days=10,
                                  spend=24000.0, conversions=5, metrics_synced_at=datetime.utcnow()))
    db_session.commit()
    _connected(monkeypatch, ["meta"])
    with NO_AI:
        await advance_project(db_session, p)
    more = db_session.query(ApprovalGateDB).filter(ApprovalGateDB.project_id == p.id,
                                                   ApprovalGateDB.action_type == "ad_launch",
                                                   ApprovalGateDB.status == "pending_merchant").all()
    assert len(more) == 1
    d = json.loads(more[0].details)
    assert d["headline"] == "Loafers" and d["daily_budget"] <= 1000.0
    assert more[0].cost_amount <= p.budget_total


async def test_new_campaign_gets_a_plan_and_no_blanket_spend_approvals(db_session):
    u = _user()
    req = CreateProjectRequest(
        user_id=u, title="Loafers", objective_type="customers", target_revenue=0, target_count=10,
        target_unit="customers", budget_total=100000, budget_currency="NGN", deadline="2027-02-01",
        strategy_plan=PLAN, team_roster=[], destination_url="https://shop.example/loafers",
    )
    r = await create_marketing_project(req, db_session)
    pid = r["project_id"]
    assert db_session.query(ApprovalGateDB).filter(ApprovalGateDB.project_id == pid).count() == 0
    assert db_session.query(PlanStepDB).filter(PlanStepDB.project_id == pid).count() >= 2
    bounty = db_session.query(CampaignBountyDB).filter(CampaignBountyDB.project_id == pid).first()
    assert bounty.destination_url == "https://shop.example/loafers" and bounty.product_price == 0.0


async def test_destination_link_must_be_a_real_url(db_session):
    u = _user()
    p = _project(db_session, u)
    with pytest.raises(HTTPException):
        await set_project_destination(p.id, DestinationRequest(requester_user_id=u, destination_url="shop"), db_session)
    with pytest.raises(HTTPException):
        await set_project_destination(p.id, DestinationRequest(requester_user_id="someone_else",
                                                               destination_url="https://x.example"), db_session)
    await set_project_destination(p.id, DestinationRequest(requester_user_id=u, destination_url="https://wa.me/2348000000000"), db_session)
    db_session.refresh(p)
    assert p.destination_url == "https://wa.me/2348000000000"
