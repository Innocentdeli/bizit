"""Measurable outcome metrics.

The board may only commit to success metrics it can later re-measure from the
merchant's own data. Each key maps to an extractor over the live data layer, so
outcome reviews are graded on facts — never on the model's say-so.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from executive_service.data import queries as q
from executive_service.domain.metric_keys import Direction, MetricKey

__all__ = [
    "METRICS",
    "Direction",
    "MetricDef",
    "MetricKey",
    "extract",
    "grade",
    "measure",
    "metrics_for_prompt",
    "value_from_snapshot",
]

Source = Callable[[AsyncSession, q.Scope], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class MetricDef:
    key: str
    label: str
    direction: Direction
    source: str  # which data-layer section the value comes from
    path: tuple[str, ...]


METRICS: dict[str, MetricDef] = {
    m.key: m
    for m in (
        MetricDef("win_rate_pct", "Win rate (%)", "increase", "pipeline", ("winRatePct",)),
        MetricDef("new_leads_30d", "New leads (30d)", "increase", "pipeline", ("newLeadsLast30d",)),
        MetricDef("stale_open_leads", "Open leads idle 14d+", "decrease", "pipeline", ("staleOpenLeads14d",)),
        MetricDef("open_pipeline_value", "Open pipeline value", "increase", "pipeline", ("openPipelineValue",)),
        MetricDef("paid_spend_30d", "Paid media spend (30d)", "decrease", "channels", ("paidMedia", "spend")),
        MetricDef("blended_roas_30d", "Blended ROAS (30d)", "increase", "channels", ("paidMedia", "blendedRoas")),
        MetricDef("blended_cpa_30d", "Blended CPA (30d)", "decrease", "channels", ("paidMedia", "blendedCpa")),
        MetricDef(
            "attributed_revenue_30d", "Attributed revenue (30d)", "increase", "channels", ("attribution", "revenue")
        ),
        MetricDef(
            "attributed_net_profit_30d",
            "Attributed net profit (30d)",
            "increase",
            "channels",
            ("attribution", "netProfit"),
        ),
        MetricDef(
            "attributed_orders_30d", "Attributed orders (30d)", "increase", "channels", ("attribution", "conversions")
        ),
        MetricDef(
            "contribution_margin_pct_30d",
            "Contribution margin (%, 30d)",
            "increase",
            "economics",
            ("derived", "contributionMarginPct30d"),
        ),
        MetricDef("cod_failure_rate_pct", "COD failure rate (%)", "decrease", "operations", ("codFailureRatePct",)),
        MetricDef("delivery_success_pct", "Delivery success (%)", "increase", "operations", ("deliverySuccessPct",)),
        MetricDef("email_open_rate_pct", "Email open rate (%)", "increase", "messaging", ("email", "openRatePct")),
        MetricDef(
            "whatsapp_unanswered_threads_7d",
            "Unanswered WhatsApp threads (7d)",
            "decrease",
            "messaging",
            ("whatsapp", "unansweredThreads7d"),
        ),
        MetricDef("overdue_tasks", "Overdue CRM tasks", "decrease", "operations", ("overdueTasks",)),
    )
}

_SOURCES: dict[str, Source] = {
    "pipeline": lambda db, s: q.pipeline(db, s),
    "channels": lambda db, s: q.channel_performance(db, s, days=30),
    "economics": lambda db, s: q.unit_economics(db, s),
    "operations": lambda db, s: q.operational_queue(db, s),
    "messaging": lambda db, s: q.messaging_health(db, s),
}


def extract(section: dict[str, Any] | None, path: tuple[str, ...]) -> float | None:
    cur: Any = section
    for p in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(p)
    return float(cur) if isinstance(cur, int | float) and not isinstance(cur, bool) else None


def value_from_snapshot(snapshot_sections: dict[str, dict[str, Any] | None], key: str) -> float | None:
    m = METRICS.get(key)
    return extract(snapshot_sections.get(m.source), m.path) if m else None


async def measure(db: AsyncSession, scope: q.Scope, key: str) -> float | None:
    m = METRICS.get(key)
    if m is None:
        return None
    return extract(await _SOURCES[m.source](db, scope), m.path)


def metrics_for_prompt(current: dict[str, float | None]) -> str:
    lines = [
        f"- {m.key}: {m.label} — current: {current.get(m.key) if current.get(m.key) is not None else 'not tracked'} "
        f"(better = {m.direction})"
        for m in METRICS.values()
    ]
    lines.append("- custom: anything else (cannot be auto-measured; a human must review it)")
    return "\n".join(lines)


Grade = Literal["hit", "partial", "miss", "unmeasurable"]


def grade(*, direction: str, baseline: float | None, target: float | None, observed: float | None) -> tuple[Grade, str]:
    """Deterministic outcome grading.

    With a target: hit when the target is met; partial when at least half the
    baseline→target distance was covered; otherwise miss.
    Without a target: hit on a ≥5% move in the right direction, partial on any
    favourable move, else miss.
    """
    if observed is None:
        return "unmeasurable", "Metric could not be measured from current data."
    sign = 1 if direction == "increase" else -1
    if target is not None:
        if sign * (observed - target) >= 0:
            return "hit", f"Observed {observed:g} met the target {target:g}."
        if baseline is not None and target != baseline:
            progress = (observed - baseline) / (target - baseline)
            if progress >= 0.5:
                return (
                    "partial",
                    f"Observed {observed:g} covered {progress:.0%} of the way from {baseline:g} to {target:g}.",
                )
        return "miss", f"Observed {observed:g} fell short of the target {target:g}" + (
            f" (baseline {baseline:g})." if baseline is not None else "."
        )
    if baseline is None:
        return "unmeasurable", "No baseline or target to compare against."
    if baseline == 0:
        moved = sign * observed > 0
        return ("hit" if moved else "miss"), f"Observed {observed:g} vs baseline 0."
    change = sign * (observed - baseline) / abs(baseline)
    if change >= 0.05:
        return "hit", f"Improved {change:.0%} vs baseline {baseline:g} (observed {observed:g})."
    if change > 0:
        return "partial", f"Improved {change:.1%} vs baseline {baseline:g} (observed {observed:g})."
    return "miss", f"No improvement vs baseline {baseline:g} (observed {observed:g})."
