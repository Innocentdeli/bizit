"""Closed-loop outcome tracking.

When a session completes, every success metric becomes an ExecutiveOutcomeReview
with an authoritative baseline measured from live data (never the model's
number). On the review date the cron re-measures the metric and grades it
deterministically (hit / partial / miss / unmeasurable). Graded outcomes flow
back into board memory, so future deliberations see what worked.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from executive_service.data import queries as q
from executive_service.db.models import ExecutiveOutcomeReview, ExecutiveSession
from executive_service.db.session import session_scope
from executive_service.domain.metrics import METRICS, grade, measure
from executive_service.domain.schemas import OutcomeReviewView, SuccessMetric
from executive_service.ids import new_id, utcnow
from executive_service.logging_setup import get_logger
from executive_service.observability import OUTCOMES

log = get_logger(__name__)


def _iso(d: Any) -> str | None:
    return d.isoformat() + "Z" if d else None


def to_view(r: ExecutiveOutcomeReview) -> OutcomeReviewView:
    return OutcomeReviewView(
        id=r.id,
        session_id=r.session_id,
        metric_key=r.metric_key,
        metric_label=r.metric_label,
        direction=r.direction,
        baseline_value=r.baseline_value,
        target_value=r.target_value,
        observed_value=r.observed_value,
        review_at=_iso(r.review_at) or "",
        status=r.status,
        evaluated_at=_iso(r.evaluated_at),
        note=r.note,
    )


async def create_reviews(
    *, session_id: str, user_id: str, metrics: Sequence[SuccessMetric], current_values: Mapping[str, float | None]
) -> list[ExecutiveOutcomeReview]:
    rows: list[ExecutiveOutcomeReview] = []
    now = utcnow()
    seen: set[str] = set()
    async with session_scope() as db:
        for m in metrics:
            known = METRICS.get(m.metric_key)
            dedupe = m.metric_key if known else f"custom:{m.metric}"
            if dedupe in seen:
                continue
            seen.add(dedupe)
            baseline = current_values.get(m.metric_key) if known else m.baseline_value
            row = ExecutiveOutcomeReview(
                id=new_id(),
                session_id=session_id,
                user_id=user_id,
                metric_key=m.metric_key if known else "custom",
                metric_label=known.label if known else m.metric,
                direction=known.direction if known else m.direction,
                baseline_value=baseline,
                target_value=m.target_value,
                review_at=now + timedelta(days=max(1, m.review_in_days)),
                status="pending",
                created_at=now,
            )
            db.add(row)
            rows.append(row)
    return rows


async def evaluate_due(limit: int) -> dict[str, int]:
    """Grades due reviews. Safe to run concurrently (FOR UPDATE SKIP LOCKED)."""
    counts: dict[str, int] = {}
    async with session_scope() as db:
        due = (
            await db.scalars(
                select(ExecutiveOutcomeReview)
                .where(ExecutiveOutcomeReview.status == "pending", ExecutiveOutcomeReview.review_at <= utcnow())
                .order_by(ExecutiveOutcomeReview.review_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        scopes: dict[str, q.Scope] = {}
        for r in due:
            if r.metric_key == "custom":
                status, note, observed = "unmeasurable", "Custom metric — needs a human review.", None
            else:
                try:
                    scope = scopes.get(r.user_id) or await q.resolve_scope(db, r.user_id)
                    scopes[r.user_id] = scope
                    observed = await measure(db, scope, r.metric_key)
                    status, note = grade(
                        direction=r.direction, baseline=r.baseline_value, target=r.target_value, observed=observed
                    )
                except Exception as exc:
                    log.error(
                        "outcome measure failed",
                        extra={"evt": "executive.outcome_failed", "review_id": r.id, "error": str(exc)},
                    )
                    status, note, observed = "unmeasurable", f"Measurement failed: {exc}"[:500], None
            r.status, r.note, r.observed_value, r.evaluated_at = status, note, observed, utcnow()
            counts[status] = counts.get(status, 0) + 1
            OUTCOMES.labels(status).inc()
    return counts


async def list_outcomes(user_id: str | None, *, status: str | None, limit: int) -> list[dict[str, Any]]:
    stmt = select(ExecutiveOutcomeReview, ExecutiveSession.topic).join(
        ExecutiveSession, ExecutiveSession.id == ExecutiveOutcomeReview.session_id
    )
    if user_id:
        stmt = stmt.where(ExecutiveOutcomeReview.user_id == user_id)
    if status:
        stmt = stmt.where(ExecutiveOutcomeReview.status == status)
    async with session_scope() as db:
        rows = (
            await db.execute(stmt.order_by(ExecutiveOutcomeReview.created_at.desc()).limit(min(200, max(1, limit))))
        ).all()
    return [{**to_view(r).wire(), "sessionTopic": topic} for r, topic in rows]


async def scorecard(user_id: str | None) -> dict[str, Any]:
    """Hit-rate summary — the board's track record."""
    stmt = select(ExecutiveOutcomeReview.status)
    if user_id:
        stmt = stmt.where(ExecutiveOutcomeReview.user_id == user_id)
    async with session_scope() as db:
        statuses = list((await db.scalars(stmt)).all())
    counts = {k: statuses.count(k) for k in ("pending", "hit", "partial", "miss", "unmeasurable")}
    graded = counts["hit"] + counts["partial"] + counts["miss"]
    return {
        **counts,
        "graded": graded,
        "hitRatePct": round((counts["hit"] + 0.5 * counts["partial"]) / graded * 100, 1) if graded else None,
    }
