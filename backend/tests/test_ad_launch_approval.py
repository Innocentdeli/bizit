"""
No ad is created on a merchant's ad account without an approved ad_launch gate
for that platform, daily budget and number of days. Each approval launches once,
and budgets can only be lowered afterwards unless the merchant approves again.
"""
import asyncio
import uuid

import pytest
from fastapi import BackgroundTasks, HTTPException

import routers.ads as ads
from routers.ads import DeployMetaRequest, ThrottleRequest, deploy_meta_campaign, throttle_campaign_budget
from routers.marketing_os import (
    AdDeploymentDB,
    AdLaunchRequest,
    ApprovalGateDB,
    AutonomySettingsDB,
    MarketingProjectDB,
    ResolveGateRequest,
    request_ad_launch,
    resolve_approval_gate,
)


def _project(db, budget=100000.0):
    user = f"user_{uuid.uuid4().hex[:8]}"
    p = MarketingProjectDB(
        id=f"proj_{uuid.uuid4().hex[:8]}", user_id=user, title="Ad test", deadline="2027-03-01",
        status="active", current_stage="EXECUTE", strategy_plan="{}", team_roster="[]",
        budget_total=budget, budget_currency="NGN",
    )
    db.add(p)
    db.commit()
    return user, p.id


def _ask(db, user, project_id, daily=5000.0, days=10, platform="meta"):
    return asyncio.run(request_ad_launch(project_id, AdLaunchRequest(
        requester_user_id=user, platform=platform, daily_budget=daily, days=days,
        objective="TRAFFIC", target_cac=2000, headline="Hi", body="Buy", destination_url="https://x.test",
    ), db))


def _approve(db, user, gate_id):
    return asyncio.run(resolve_approval_gate(gate_id, ResolveGateRequest(action="approve", requester_user_id=user), db))


def _deploy(db, user, project_id, gate_id, daily=5000.0):
    req = DeployMetaRequest(
        user_id=user, project_id=project_id, gate_id=gate_id, campaign_name="Ad test", objective="TRAFFIC",
        daily_budget=daily, target_cac=2000, ad_account_id="act_sandbox_1", access_token="sandbox_token",
    )
    return asyncio.run(deploy_meta_campaign(req, BackgroundTasks(), db))


def test_launch_request_is_never_auto_approved(db_session):
    user, pid = _project(db_session)
    db_session.add(AutonomySettingsDB(user_id=user, autonomy_level=100, approval_threshold_amount=10_000_000, require_ad_spend_approval=False))
    db_session.commit()
    res = _ask(db_session, user, pid)
    gate = db_session.query(ApprovalGateDB).filter(ApprovalGateDB.id == res["gate_id"]).first()
    assert res["amount"] == 50000.0
    assert gate.status == "pending_merchant" and gate.action_type == "ad_launch" and gate.cost_amount == 50000.0


def test_launch_must_fit_what_the_campaign_has_left(db_session):
    user, pid = _project(db_session, budget=60000)
    _ask(db_session, user, pid, daily=5000, days=10)  # 50,000 promised, even before approval
    with pytest.raises(HTTPException) as e:
        _ask(db_session, user, pid, daily=2000, days=10)
    assert e.value.status_code == 400 and "left" in e.value.detail


def test_only_the_owner_can_ask(db_session):
    _, pid = _project(db_session)
    with pytest.raises(HTTPException) as e:
        _ask(db_session, "someone_else", pid)
    assert e.value.status_code == 404


def test_deploy_needs_an_approved_unused_matching_gate(db_session):
    user, pid = _project(db_session)
    gate_id = _ask(db_session, user, pid)["gate_id"]

    with pytest.raises(HTTPException) as e:
        _deploy(db_session, user, pid, gate_id)
    assert e.value.status_code == 403  # not approved yet

    _approve(db_session, user, gate_id)
    with pytest.raises(HTTPException) as e:
        _deploy(db_session, user, pid, gate_id, daily=9000)
    assert e.value.status_code == 403  # more per day than approved

    res = _deploy(db_session, user, pid, gate_id)
    assert res["status"] == "success" and res["deployment"]["ends_on"]
    dep = db_session.query(AdDeploymentDB).filter(AdDeploymentDB.gate_id == gate_id).one()
    assert dep.approved_daily_budget == 5000.0 and dep.days == 10

    with pytest.raises(HTTPException) as e:
        _deploy(db_session, user, pid, gate_id)
    assert e.value.status_code == 409  # one launch per approval


def test_failed_launch_gives_the_approval_back(db_session, monkeypatch):
    user, pid = _project(db_session)
    gate_id = _ask(db_session, user, pid)["gate_id"]
    _approve(db_session, user, gate_id)

    async def boom(*_a, **_k):
        raise HTTPException(status_code=400, detail="platform said no")
    monkeypatch.setattr(ads, "_deploy_meta", boom)
    with pytest.raises(HTTPException):
        _deploy(db_session, user, pid, gate_id)
    db_session.expire_all()
    assert db_session.query(ApprovalGateDB).filter(ApprovalGateDB.id == gate_id).one().consumed_at is None


def test_budget_can_only_go_down_without_a_new_approval(db_session):
    user, pid = _project(db_session)
    gate_id = _ask(db_session, user, pid)["gate_id"]
    _approve(db_session, user, gate_id)
    camp = _deploy(db_session, user, pid, gate_id)["deployment"]["platform_campaign_id"]

    def throttle(amount, who=user):
        return asyncio.run(throttle_campaign_budget(ThrottleRequest(
            user_id=who, project_id=pid, platform="meta", platform_campaign_id=camp,
            new_daily_budget=amount, access_token="sandbox_token"), db_session))

    with pytest.raises(HTTPException) as e:
        throttle(8000)
    assert e.value.status_code == 403

    assert throttle(3000)["status"] == "ok"
    dep = db_session.query(AdDeploymentDB).filter(AdDeploymentDB.gate_id == gate_id).one()
    assert dep.daily_budget == 3000 and dep.status == "throttled"

    assert throttle(5000)["status"] == "ok"  # back up to the approved amount is fine

    with pytest.raises(HTTPException) as e:
        throttle(1000, who="someone_else")
    assert e.value.status_code == 404
