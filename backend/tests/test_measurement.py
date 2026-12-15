"""
A campaign's results come only from real sources: lifetime ad-platform reports,
creator sales and work the merchant approved, and approved gigs. Nothing waiting
for approval, rejected or estimated counts, and test ads never produce numbers.
"""
import asyncio
import uuid
from datetime import datetime

import pytest
from fastapi import HTTPException

import routers.ads as ads
from routers.ads import SyncInsightsRequest, sync_ad_insights
from routers.marketing_network import BountyClaimDB, BountyConversionDB, CampaignBountyDB
from routers.marketing_os import (
    AdDeploymentDB,
    AdLaunchRequest,
    MarketingProjectDB,
    WorkOrderGigDB,
    get_project_detail,
    request_ad_launch,
)


def _project(db, budget=200000.0, **over):
    user = f"user_{uuid.uuid4().hex[:8]}"
    p = MarketingProjectDB(id=f"proj_{uuid.uuid4().hex[:8]}", user_id=user, title="Measured", deadline="2027-03-01",
                           status="active", current_stage="EXECUTE", strategy_plan="{}", team_roster="[]",
                           budget_total=budget, budget_currency="NGN", target_count=100, **over)
    db.add(p)
    db.commit()
    return user, p


def _ad(db, user, pid, **metrics):
    metrics.setdefault("gate_id", f"gate_{uuid.uuid4().hex[:6]}")
    d = AdDeploymentDB(user_id=user, project_id=pid, platform="meta",
                       platform_campaign_id=f"c_{uuid.uuid4().hex[:6]}", approved_daily_budget=5000, daily_budget=5000,
                       days=10, **metrics)
    db.add(d)
    db.commit()
    return d


def _creator_work(db, user, pid, status, sale=0.0, payout=2000.0):
    b = CampaignBountyDB(id=f"bounty_{uuid.uuid4().hex[:8]}", user_id=user, project_id=pid, title="Sales",
                         category="media", payout_type="per_sale", payout_amount=payout, is_percentage=False,
                         escrow_total=50000.0, escrow_remaining=50000.0, currency="NGN",
                         destination_url="https://shop.example", status="active")
    c = BountyClaimDB(id=f"claim_{uuid.uuid4().hex[:8]}", bounty_id=b.id, marketer_id="creator_z",
                      tracking_code=f"M-{uuid.uuid4().hex[:6].upper()}")
    db.add_all([b, c, BountyConversionDB(bounty_id=b.id, claim_id=c.id, customer_identifier="x", sale_amount=sale,
                                         payout_amount=payout, platform_fee=0.0, status=status)])
    db.commit()


def _gig(db, user, pid, status, budget):
    db.add(WorkOrderGigDB(id=f"gig_{uuid.uuid4().hex[:8]}", project_id=pid, user_id=user, title="Reel",
                          deliverable_type="video", role_needed="Video Producer", brief="b", budget=budget,
                          deadline="2027-01-01", status=status))
    db.commit()


def _detail(db, user, pid):
    return asyncio.run(get_project_detail(pid, requester_user_id=user, db=db))


def test_results_add_up_from_real_sources_only(db_session):
    user, p = _project(db_session)
    _ad(db_session, user, p.id, spend=30000.0, conversions=12.0, revenue=90000.0, metrics_synced_at=datetime.utcnow())
    _creator_work(db_session, user, p.id, "released", sale=25000.0, payout=3000.0)
    _creator_work(db_session, user, p.id, "pending_escrow", sale=25000.0)  # not approved yet
    _creator_work(db_session, user, p.id, "rejected", sale=25000.0)
    _gig(db_session, user, p.id, "merchant_approved", 15000.0)
    _gig(db_session, user, p.id, "ai_approved", 15000.0)  # waiting for the merchant

    d = _detail(db_session, user, p.id)
    r = d["results"]
    assert r["spent"] == {"ads": 30000.0, "creators": 3000.0, "gigs": 15000.0, "total": 48000.0}
    assert r["customers"] == {"ads": 12, "creators": 1, "promoters": 0, "total": 13}
    assert r["revenue"]["total"] == 115000.0
    assert r["cost_per_customer"] == round(48000 / 13, 2)
    assert d["budget_spent"] == 48000.0 and d["acquired_count"] == 13 and d["progress_pct"] == 13.0


def test_a_campaign_with_nothing_measured_shows_zero(db_session):
    user, p = _project(db_session)
    r = _detail(db_session, user, p.id)["results"]
    assert r["spent"]["total"] == 0 and r["customers"]["total"] == 0 and r["cost_per_customer"] is None
    assert r["ads_updated_at"] is None


def test_revenue_campaign_progress_follows_revenue(db_session):
    user, p = _project(db_session, objective_type="revenue", target_revenue=200000.0)
    _ad(db_session, user, p.id, spend=10000.0, conversions=2.0, revenue=50000.0)
    assert _detail(db_session, user, p.id)["progress_pct"] == 25.0


def test_ad_spend_is_not_counted_twice_against_the_budget(db_session):
    user, p = _project(db_session, budget=100000.0)
    first = asyncio.run(request_ad_launch(p.id, AdLaunchRequest(
        requester_user_id=user, platform="meta", daily_budget=5000, days=10, objective="TRAFFIC", target_cac=1000), db_session))
    # The approved launch has spent 40,000 of its 50,000: still 50,000 promised, not 90,000.
    _ad(db_session, user, p.id, gate_id=first["gate_id"], spend=40000.0)
    res = asyncio.run(request_ad_launch(p.id, AdLaunchRequest(
        requester_user_id=user, platform="meta", daily_budget=5000, days=10, objective="TRAFFIC", target_cac=1000), db_session))
    assert res["amount"] == 50000.0


def test_sync_stores_lifetime_platform_numbers_for_the_owner_only(db_session, monkeypatch):
    user, p = _project(db_session)
    dep = _ad(db_session, user, p.id)

    async def platform(*_a, **_k):
        return {"live_spend": 21000.0, "live_impressions": 9000, "live_clicks": 300, "live_conversions": 6.0,
                "live_revenue": 60000.0, "live_cpa": 3500.0, "last_synced_at": "2026-12-14T15:00:00+00:00"}
    monkeypatch.setattr(ads, "_sync_meta_insights", platform)

    req = SyncInsightsRequest(user_id=user, project_id=p.id, platform="meta",
                              platform_campaign_id=dep.platform_campaign_id, access_token="real_token")
    asyncio.run(sync_ad_insights(req, db_session))
    db_session.expire_all()
    stored = db_session.get(AdDeploymentDB, dep.id)
    assert (stored.spend, stored.conversions, stored.revenue, stored.clicks) == (21000.0, 6.0, 60000.0, 300)
    assert db_session.get(MarketingProjectDB, p.id).acquired_count == 6

    with pytest.raises(HTTPException) as e:
        asyncio.run(sync_ad_insights(SyncInsightsRequest(
            user_id="someone_else", project_id=p.id, platform="meta",
            platform_campaign_id=dep.platform_campaign_id, access_token="t"), db_session))
    assert e.value.status_code == 404


def test_a_failed_or_test_sync_never_writes_numbers(db_session, monkeypatch):
    user, p = _project(db_session)
    dep = _ad(db_session, user, p.id, spend=5000.0, conversions=1.0)

    async def no_data(*_a, **_k):
        return ads._empty_insights(p.id)  # no timestamp: nothing real came back
    monkeypatch.setattr(ads, "_sync_meta_insights", no_data)
    asyncio.run(sync_ad_insights(SyncInsightsRequest(
        user_id=user, project_id=p.id, platform="meta",
        platform_campaign_id=dep.platform_campaign_id, access_token="real_token"), db_session))
    db_session.expire_all()
    assert db_session.get(AdDeploymentDB, dep.id).spend == 5000.0  # last real numbers kept


def test_promoter_deal_sales_count_but_are_not_budget_spend(db_session):
    import json as _json
    user, p = _project(db_session)
    p.promoter_sales_json = _json.dumps({"customers": 2, "revenue": 16000, "commission": 1600, "fetched_at": "x"})
    db_session.commit()
    r = _detail(db_session, user, p.id)["results"]
    assert r["customers"]["promoters"] == 2 and r["customers"]["total"] == 2
    assert r["revenue"]["promoters"] == 16000 and r["revenue"]["total"] == 16000
    assert r["spent"]["total"] == 0  # promoters are paid out of the sales, not the budget
    assert r["promoter_commission"] == 1600 and r["cost_per_customer"] == 800
