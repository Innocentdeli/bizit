"""Approval policy for agent-proposed actions (pure + deterministic).

Each action has a blast-radius category:
  internal  — only touches the merchant's own workspace (memos, tasks)
  draft     — creates unsent drafts
  outreach  — results in messages reaching customers/leads
  spend     — commits money
  advisory  — no executor; a human must carry it out
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ActionCategory = Literal["internal", "draft", "outreach", "spend", "advisory"]
Disposition = Literal["manual", "auto", "approval"]
RiskLevel = Literal["low", "medium", "high"]


@dataclass(frozen=True)
class AutonomyProfile:
    autonomy_level: int
    approval_threshold_amount: float
    require_copy_approval: bool
    require_ad_spend_approval: bool


CONSERVATIVE_AUTONOMY = AutonomyProfile(
    autonomy_level=50, approval_threshold_amount=0.0, require_copy_approval=True, require_ad_spend_approval=True
)


@dataclass(frozen=True)
class PolicyDecision:
    disposition: Disposition
    reason: str


def _fmt(n: float) -> str:
    return f"{n:,.0f}" if float(n).is_integer() else f"{n:,.2f}"


def evaluate_action_policy(
    *,
    category: ActionCategory,
    risk: RiskLevel,
    estimated_cost: float,
    autonomy: AutonomyProfile | None,
    session_requires_approval: bool,
) -> PolicyDecision:
    a = autonomy or CONSERVATIVE_AUTONOMY
    level = min(100, max(0, int(a.autonomy_level))) if a.autonomy_level == a.autonomy_level else 0
    cost = (
        estimated_cost
        if isinstance(estimated_cost, int | float) and estimated_cost == estimated_cost and estimated_cost > 0
        else 0.0
    )

    if category == "advisory":
        return PolicyDecision("manual", "Advisory action — no automated executor; assigned for a human to carry out.")
    if session_requires_approval:
        return PolicyDecision(
            "approval",
            "The board did not reach an unconditioned mandate (veto, divided vote or deferral) — human sign-off required.",
        )
    if risk == "high":
        return PolicyDecision("approval", "High-risk action — always requires human sign-off.")

    if category == "internal":
        if level >= 20:
            return PolicyDecision("auto", f"Internal-only action within autonomy level {level}%.")
        return PolicyDecision("approval", f"Autonomy level {level}% is below the 20% floor for internal actions.")

    if category == "draft":
        if level >= 30:
            return PolicyDecision(
                "auto",
                f"Unsent draft — safe to create at autonomy level {level}%; nothing reaches customers until approved.",
            )
        return PolicyDecision("approval", f"Autonomy level {level}% is below the 30% floor for creating drafts.")

    if category == "outreach":
        if a.require_copy_approval:
            return PolicyDecision("approval", "Customer-facing messaging and your settings require copy approval.")
        if level < 90:
            return PolicyDecision(
                "approval", f"Customer-facing outreach runs unattended only at autonomy ≥ 90% (current {level}%)."
            )
        if risk != "low":
            return PolicyDecision("approval", "Customer-facing outreach with non-low risk requires sign-off.")
        return PolicyDecision("auto", f"Low-risk outreach within autonomy level {level}% and copy approval disabled.")

    # spend
    if a.require_ad_spend_approval:
        return PolicyDecision("approval", "Your settings require approval for any spend.")
    if cost > a.approval_threshold_amount:
        return PolicyDecision(
            "approval",
            f"Estimated cost {_fmt(cost)} exceeds your auto-approval threshold of {_fmt(a.approval_threshold_amount)}.",
        )
    if level >= 70:
        return PolicyDecision("auto", f"Spend of {_fmt(cost)} is within threshold at autonomy level {level}%.")
    return PolicyDecision("approval", f"Spend runs unattended only at autonomy ≥ 70% (current {level}%).")
