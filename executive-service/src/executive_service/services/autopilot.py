"""CMO autopilot scheduler, driven by POST /internal/cron/tick (system cron).

Claiming uses a lease (compare-and-set on leaseUntil) so concurrent ticks or
multiple service workers never run the same merchant's cycle twice. Failures
back off exponentially and the autopilot disables itself after
EXECUTIVE_AUTOPILOT_MAX_FAILURES consecutive failures. Platform-level outages
(kill switch, provider missing) and transient "busy" states never count as
merchant failures.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import ColumnElement, or_, select, update

from executive_service.config import Settings
from executive_service.db.models import ExecutiveAutopilot
from executive_service.db.session import session_scope
from executive_service.ids import utcnow
from executive_service.llm.client import LLM
from executive_service.logging_setup import get_logger
from executive_service.services.cmo import run_cmo_cycle
from executive_service.services.guard import GuardError, reap_stale_sessions
from executive_service.services.outcomes import evaluate_due

log = get_logger(__name__)
TRANSIENT = {
    "busy": timedelta(minutes=15),
    "rate_limited": timedelta(minutes=15),
    "disabled": timedelta(hours=1),
    "ai_unavailable": timedelta(hours=1),
}


def _lease_free() -> ColumnElement[bool]:
    return or_(ExecutiveAutopilot.lease_until.is_(None), ExecutiveAutopilot.lease_until < utcnow())


async def run_tick(settings: Settings, llm: LLM) -> dict[str, Any]:
    reaped = await reap_stale_sessions(settings)
    async with session_scope() as db:
        due = (
            await db.scalars(
                select(ExecutiveAutopilot.user_id)
                .where(ExecutiveAutopilot.enabled.is_(True), ExecutiveAutopilot.next_run_at <= utcnow(), _lease_free())
                .order_by(ExecutiveAutopilot.next_run_at)
                .limit(settings.cron_batch_size)
            )
        ).all()

    results: list[dict[str, Any]] = []
    claimed = 0
    for user_id in due:
        async with session_scope() as db:
            lease = await db.execute(
                update(ExecutiveAutopilot)
                .where(ExecutiveAutopilot.user_id == user_id, ExecutiveAutopilot.enabled.is_(True), _lease_free())
                .values(lease_until=utcnow() + timedelta(seconds=settings.cron_lease_s))
            )
            if (lease.rowcount or 0) != 1:  # type: ignore[attr-defined]
                continue  # another worker got it
            ap = await db.get(ExecutiveAutopilot, user_id)
        assert ap is not None
        claimed += 1

        try:
            res = await run_cmo_cycle(
                settings, llm, user_id=user_id, trigger="cron", focus=ap.focus, max_actions=ap.max_actions_per_cycle
            )
            if not res.ok:
                if res.code in TRANSIENT:
                    raise GuardError(res.code or "", 503, res.error or "")
                raise RuntimeError(f"{res.code}: {res.error}")
            next_run = utcnow() + timedelta(hours=ap.cadence_hours)
            async with session_scope() as db:
                await db.execute(
                    update(ExecutiveAutopilot)
                    .where(ExecutiveAutopilot.user_id == user_id)
                    .values(
                        last_run_at=utcnow(),
                        last_session_id=res.session_id,
                        next_run_at=next_run,
                        consecutive_failures=0,
                        lease_until=None,
                        updated_at=utcnow(),
                    )
                )
            results.append(
                {"userId": user_id, "ok": True, "sessionId": res.session_id, "nextRunAt": next_run.isoformat() + "Z"}
            )
        except GuardError as exc:
            if exc.code in TRANSIENT:
                next_run = utcnow() + TRANSIENT[exc.code]
                async with session_scope() as db:
                    await db.execute(
                        update(ExecutiveAutopilot)
                        .where(ExecutiveAutopilot.user_id == user_id)
                        .values(next_run_at=next_run, lease_until=None, updated_at=utcnow())
                    )
                results.append(
                    {"userId": user_id, "ok": False, "error": exc.code, "nextRunAt": next_run.isoformat() + "Z"}
                )
                continue
            results.append(await _record_failure(settings, ap, exc, disable=exc.code == "insufficient_credits"))
        except Exception as exc:
            results.append(await _record_failure(settings, ap, exc, disable=False))

    outcomes = await evaluate_due(settings.outcome_batch_size)
    return {"reapedSessions": reaped, "claimed": claimed, "results": results, "outcomesGraded": outcomes}


async def _record_failure(
    settings: Settings, ap: ExecutiveAutopilot, exc: Exception, *, disable: bool
) -> dict[str, Any]:
    failures = ap.consecutive_failures + 1
    disable = disable or failures >= settings.autopilot_max_failures
    next_run = None if disable else utcnow() + timedelta(hours=min(ap.cadence_hours, 2 ** (failures - 1)))
    values: dict[str, Any] = {
        "consecutive_failures": failures,
        "next_run_at": next_run,
        "lease_until": None,
        "updated_at": utcnow(),
    }
    if disable:
        values["enabled"] = False
    async with session_scope() as db:
        await db.execute(update(ExecutiveAutopilot).where(ExecutiveAutopilot.user_id == ap.user_id).values(**values))
    log.error(
        "autopilot failed",
        extra={
            "evt": "executive.autopilot_failed",
            "user_id": ap.user_id,
            "failures": failures,
            "disabled": disable,
            "error": str(exc),
        },
    )
    return {
        "userId": ap.user_id,
        "ok": False,
        "error": str(exc),
        "nextRunAt": next_run.isoformat() + "Z" if next_run else None,
        "disabled": disable,
    }
