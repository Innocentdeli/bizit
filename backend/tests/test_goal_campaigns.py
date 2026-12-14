"""
A campaign can belong to one of the merchant's goals. A goal can have several campaigns; together
their budgets may not exceed the goal's budget, and the goal view rolls their spend and results up.
"""
import asyncio
import uuid

import pytest
from fastapi import HTTPException

from routers.marketing_network import GoalCreate, create_goal, get_goal
from routers.marketing_os import (
    CreateProjectRequest,
    LinkProjectGoalRequest,
    MarketingProjectDB,
    create_marketing_project,
    get_project_detail,
    link_project_goal,
)


def _user():
    return f"user_{uuid.uuid4().hex[:8]}"


def _goal(db, user, budget=100000.0, currency="NGN"):
    return create_goal(GoalCreate(user_id=user, title="200 customers by March", goal_type="customer_acquisition",
                                  target_value=200, target_unit="customers", budget_total=budget,
                                  budget_currency=currency, business_category="fashion", deadline="2027-03-01"), db)["goal"]


def _campaign(db, user, budget, goal_id=None, currency="NGN"):
    req = CreateProjectRequest(user_id=user, title=f"Campaign {uuid.uuid4().hex[:4]}", objective_type="customer_acquisition",
                               target_revenue=0, target_count=50, target_unit="customers", budget_total=budget,
                               budget_currency=currency, deadline="2027-03-01", strategy_plan={}, team_roster=[],
                               goal_id=goal_id)
    return asyncio.run(create_marketing_project(req, db))


def _project_id(res):
    return res.get("project_id") or res.get("id") or res["project"]["id"]


def test_campaigns_roll_up_under_their_goal(db_session):
    user = _user()
    goal = _goal(db_session, user)
    a = _project_id(_campaign(db_session, user, 40000, goal["id"]))
    _campaign(db_session, user, 30000, goal["id"])
    _campaign(db_session, user, 5000)  # not under the goal

    # Results come only from real sources: here, an ad the platform reported on.
    from routers.marketing_os import AdDeploymentDB
    db_session.add(AdDeploymentDB(user_id=user, project_id=a, gate_id="gate_x", platform="meta",
                                  platform_campaign_id="c1", approved_daily_budget=1000, daily_budget=1000, days=30,
                                  spend=12000.0, conversions=7.0))
    db_session.commit()

    g = get_goal(goal["id"], requester_user_id=user, db=db_session)
    assert g["campaign_totals"] == {"count": 2, "budget_committed": 70000.0, "budget_spent": 12000.0, "acquired": 7}
    assert g["budget_unassigned"] == 30000.0
    assert {c["id"] for c in g["campaigns"]} >= {a}

    detail = asyncio.run(get_project_detail(a, requester_user_id=user, db=db_session))
    assert detail["goal"] == {"id": goal["id"], "title": "200 customers by March"}


def test_campaign_cannot_exceed_what_the_goal_has_left(db_session):
    user = _user()
    goal = _goal(db_session, user, budget=50000)
    _campaign(db_session, user, 40000, goal["id"])
    with pytest.raises(HTTPException) as e:
        _campaign(db_session, user, 20000, goal["id"])
    assert e.value.status_code == 400 and "has left" in e.value.detail


def test_only_your_own_goal_and_same_currency(db_session):
    owner, other = _user(), _user()
    goal = _goal(db_session, owner)
    with pytest.raises(HTTPException) as e:
        _campaign(db_session, other, 1000, goal["id"])
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        _campaign(db_session, owner, 1000, goal["id"], currency="USD")
    assert e.value.status_code == 400


def test_link_and_unlink_an_existing_campaign(db_session):
    user = _user()
    goal = _goal(db_session, user, budget=60000)
    pid = _project_id(_campaign(db_session, user, 25000))
    link = lambda gid, who=user: asyncio.run(link_project_goal(pid, LinkProjectGoalRequest(requester_user_id=who, goal_id=gid), db_session))

    assert link(goal["id"])["goal"]["id"] == goal["id"]
    assert link(goal["id"])["ok"]  # re-linking doesn't count its own budget twice
    with pytest.raises(HTTPException) as e:
        link(goal["id"], who=_user())
    assert e.value.status_code == 404
    assert link(None)["goal"] is None
    assert get_goal(goal["id"], requester_user_id=user, db=db_session)["campaign_totals"]["count"] == 0


def test_goal_channels_are_owner_only_and_within_budget(db_session):
    from routers.marketing_network import (AllocateRequest, ReallocateAction, ReallocateRequest,
                                           allocate_channel, reallocate)
    user = _user()
    goal = _goal(db_session, user, budget=100000.0)

    with pytest.raises(HTTPException) as e:
        allocate_channel(goal["id"], AllocateRequest(requester_user_id="someone_else", channel_type="meta",
                                                     channel_name="Meta", budget_allocated=1000), db_session)
    assert e.value.status_code == 404

    a = allocate_channel(goal["id"], AllocateRequest(requester_user_id=user, channel_type="meta",
                                                     channel_name="Meta", budget_allocated=60000), db_session)["allocation"]
    with pytest.raises(HTTPException) as e:
        allocate_channel(goal["id"], AllocateRequest(requester_user_id=user, channel_type="tiktok",
                                                     channel_name="TikTok", budget_allocated=50000), db_session)
    assert e.value.status_code == 400

    with pytest.raises(HTTPException) as e:
        reallocate(goal["id"], ReallocateRequest(requester_user_id="someone_else", actions=[
            ReallocateAction(allocation_id=a["id"], action="scale", new_budget=90000)]), db_session)
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        reallocate(goal["id"], ReallocateRequest(requester_user_id=user, actions=[
            ReallocateAction(allocation_id=a["id"], action="scale", new_budget=120000)]), db_session)
    assert e.value.status_code == 400
