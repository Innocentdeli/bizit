"""Approval policy: what may run unattended."""

from dataclasses import replace

import pytest

from executive_service.domain.policy import CONSERVATIVE_AUTONOMY, evaluate_action_policy


def auto(**kw):
    return replace(CONSERVATIVE_AUTONOMY, **kw)


def decide(category, risk="low", cost=0.0, autonomy=None, session=False):
    return evaluate_action_policy(
        category=category, risk=risk, estimated_cost=cost, autonomy=autonomy, session_requires_approval=session
    ).disposition


def test_advisory_is_manual():
    assert decide("advisory", session=True) == "manual"


def test_board_requirement_overrides_autonomy():
    assert decide("internal", autonomy=auto(autonomy_level=100), session=True) == "approval"


def test_high_risk_always_needs_approval():
    assert decide("draft", risk="high", autonomy=auto(autonomy_level=100)) == "approval"


def test_drafts_auto_under_conservative_default():
    assert decide("draft") == "auto"


@pytest.mark.parametrize(
    ("category", "level", "expected"),
    [("draft", 10, "approval"), ("internal", 10, "approval"), ("internal", 20, "auto")],
)
def test_autonomy_floors(category, level, expected):
    assert decide(category, autonomy=auto(autonomy_level=level)) == expected


@pytest.mark.parametrize(
    ("risk", "level", "copy", "expected"),
    [
        ("low", None, True, "approval"),
        ("low", 95, True, "approval"),
        ("low", 80, False, "approval"),
        ("medium", 95, False, "approval"),
        ("low", 95, False, "auto"),
    ],
)
def test_outreach_rules(risk, level, copy, expected):
    autonomy = None if level is None else auto(autonomy_level=level, require_copy_approval=copy)
    assert decide("outreach", risk=risk, autonomy=autonomy) == expected


def test_spend_flag_and_threshold():
    open_ = auto(autonomy_level=80, require_ad_spend_approval=False, approval_threshold_amount=100_000)
    assert decide("spend", "medium", 50_000, auto(require_ad_spend_approval=True)) == "approval"
    assert decide("spend", "medium", 150_000, open_) == "approval"
    assert decide("spend", "medium", 50_000, open_) == "auto"
    assert decide("spend", "medium", 50_000, replace(open_, autonomy_level=60)) == "approval"
    assert decide("spend", "medium", float("nan"), open_) == "auto"
