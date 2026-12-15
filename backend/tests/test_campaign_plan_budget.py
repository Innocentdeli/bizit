"""A campaign plan must fit the merchant's budget: hires + ads == budget, nothing negative."""
import asyncio
from unittest.mock import patch

import pytest

import routers.marketing_os as mos
from routers.marketing_os import (
    DEFAULT_CHANNEL_PCTS, MIN_CREATOR_PCT, MIN_GIG_BUDGET, SynthesizeStrategyRequest,
    SPENDING_CHANNELS, _build_team, _spending_only, _with_min_creator_share, promoter_deal_suggestion,
    synthesize_strategy,
)


async def _fixed_mix(req):
    return dict(DEFAULT_CHANNEL_PCTS), {}, False


async def _low_creator_mix(req):
    pcts = {k: 0.0 for k in DEFAULT_CHANNEL_PCTS}
    pcts.update({"meta_ads": 60.0, "google_search": 30.0, "influencer_partnerships": 5.0, "field_marketing": 5.0})
    return pcts, {}, True


def _plan(db_session, budget, objective="customers", mix=_fixed_mix):
    req = SynthesizeStrategyRequest(objective_type=objective, target_value=30, target_unit="customers",
                                    budget_total=budget, budget_currency="NGN", timeline_days=30,
                                    business_category="food", user_id="u_plan_test")
    with patch.object(mos, "_analyze_channel_mix", mix):
        return asyncio.run(synthesize_strategy(req, db_session))


@pytest.mark.parametrize("budget", [3000, 10000, 20000, 50000, 148000, 500000, 3_000_000])
@pytest.mark.parametrize("objective", ["customers", "video_views", "software_testing"])
def test_plan_never_exceeds_budget(db_session, budget, objective):
    plan = _plan(db_session, budget, objective)
    assert plan["talent_budget"] <= budget
    assert plan["media_budget"] >= 0
    assert plan["talent_budget"] + plan["media_budget"] == pytest.approx(budget, abs=1)
    assert sum(c["budget"] for c in plan["channel_mix"]) == pytest.approx(budget, abs=1)
    assert all(c["budget"] > 0 for c in plan["channel_mix"])
    for t in plan["team_roster"]:
        assert t["est_cost"] >= MIN_GIG_BUDGET
        assert t["talent_id"] is None  # jobs are posted for creators to take, never auto-assigned
    assert "CAC" not in plan["summary"] and "deploy" not in plan["summary"]


def test_small_budget_hires_nobody(db_session):
    plan = _plan(db_session, 10000)
    assert plan["team_roster"] == []
    assert plan["media_budget"] == 10000
    assert "small for hiring" in plan["summary"]


def test_fifty_thousand_hires_a_creator(db_session):
    plan = _plan(db_session, 50000)
    roles = [t["role"] for t in plan["team_roster"]]
    assert "Video creator" in roles
    # The default split's creator share (30 of the 65 points that go to spending channels) of 50k
    assert plan["talent_budget"] == pytest.approx(50000 * 30 / 65, abs=500)


def test_creators_get_at_least_minimum_share(db_session):
    plan = _plan(db_session, 200000, mix=_low_creator_mix)
    creators = next(c for c in plan["channel_mix"] if c["channel"] == "influencer_partnerships")
    assert creators["budget"] >= 200000 * MIN_CREATOR_PCT / 100 - 1000


def test_budget_only_goes_to_channels_that_spend_it(db_session):
    plan = _plan(db_session, 500000)
    assert {c["channel"] for c in plan["channel_mix"]} <= set(SPENDING_CHANNELS)
    titles = [s["title"] for s in plan["execution_steps"]]
    assert "Email your customers" in titles and "Post on your Facebook Page" in titles


def test_spending_only_moves_free_channels_share():
    out = _spending_only({"meta_ads": 20.0, "influencer_partnerships": 30.0, "email_sms_retention": 50.0,
                          "google_search": 0.0, "field_marketing": 0.0})
    assert out["email_sms_retention"] == 0.0
    assert out["meta_ads"] == pytest.approx(40.0) and out["influencer_partnerships"] == pytest.approx(60.0)
    assert _spending_only({"email_sms_retention": 100.0})["meta_ads"] == 100.0


def test_min_creator_share_keeps_total_100():
    out = _with_min_creator_share({"meta_ads": 90.0, "influencer_partnerships": 10.0})
    assert out["influencer_partnerships"] == MIN_CREATOR_PCT
    assert sum(out.values()) == pytest.approx(100.0, abs=0.1)


def test_build_team_drops_jobs_too_small_to_offer():
    roster, spent = _build_team("customers", 20000, {"influencer_partnerships": 30.0, "field_marketing": 5.0})
    # 6,000 for creators: the 40% designer share (2,400) is too small, so the video creator gets it all
    assert [t["role"] for t in roster] == ["Video creator"]
    assert spent["field_marketing"] == 0


def test_promoter_deal_only_for_naira_sales():
    assert promoter_deal_suggestion("video_views", "NGN", 20000, 2000, False) is None
    assert promoter_deal_suggestion("software_testing", "NGN", 20000, 2000, False) is None
    assert promoter_deal_suggestion("customers", "USD", 20000, 2000, False) is None
    deal = promoter_deal_suggestion("customers", "NGN", 20000, 2000, True)
    assert deal["commission_percent"] == 10 and deal["price"] == 20000 and deal["linked"] is True
    assert "nothing unless a sale" in deal["why"]


def test_promoter_deal_share_is_kept_between_5_and_30():
    assert promoter_deal_suggestion("customers", "NGN", 20000, 100, False)["commission_percent"] == 5
    assert promoter_deal_suggestion("revenue", "NGN", 20000, 50000, False)["commission_percent"] == 30
    assert promoter_deal_suggestion("customers", "NGN", 0, 0, False)["commission_percent"] == 10


def test_plan_includes_promoter_deal_for_sales(db_session):
    assert _plan(db_session, 50000)["promoter_deal"]["commission_percent"] >= 5
    assert _plan(db_session, 50000, "video_views")["promoter_deal"] is None
