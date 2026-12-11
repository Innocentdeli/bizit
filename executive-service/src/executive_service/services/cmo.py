"""Autonomous CMO growth cycle with built-in checks & balances.

1. CMO inspects live data with tools and diagnoses the binding constraint.
2. CMO proposes a bounded set of catalog actions with production-ready copy,
   and commits to measurable success metrics for the cycle.
3. CFO (capital) and Systems Doctor (risk/compliance) review the plan in
   parallel. Anything either flags is forced to human approval regardless of
   autonomy settings; a "block" verdict forces all. If a reviewer is
   unavailable, nothing runs unattended (fail safe).
4. Actions go through the approval policy; safe ones execute immediately.
5. Success metrics become outcome reviews graded on their review date.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import update

from executive_service.actions.catalog import catalog_for_prompt
from executive_service.config import Settings
from executive_service.data import queries as q
from executive_service.data.snapshot import build_snapshot
from executive_service.db.models import ExecutiveSession
from executive_service.db.session import session_scope
from executive_service.domain import prompts
from executive_service.domain.agents import EXECUTIVES
from executive_service.domain.metrics import metrics_for_prompt
from executive_service.domain.public import AGENT_UNAVAILABLE, public_error, tool_label
from executive_service.domain.schemas import (
    ActionItemView,
    ActionsCreated,
    AgentFailed,
    AgentRef,
    AgentThinking,
    AgentTool,
    CmoPlan,
    ExecutiveId,
    PlanReview,
    SessionCompleted,
    SessionFailed,
    SessionStarted,
    SnapshotReady,
    sanitize_actions,
    sanitize_metrics,
)
from executive_service.ids import utcnow
from executive_service.llm.client import LLM, classify_error
from executive_service.logging_setup import get_logger
from executive_service.observability import SESSION_SECONDS, SESSIONS, span
from executive_service.services.boardroom import Emit, Usage_, fail_session, save_turn
from executive_service.services.execution import (
    execute_approved_for_session,
    persist_proposed_actions,
    to_public_view,
)
from executive_service.services.guard import (
    CreditSplit,
    GuardError,
    assert_available,
    charge_session,
    load_runtime_config,
    open_session,
)
from executive_service.services.outcomes import create_reviews

log = get_logger(__name__)
DEFAULT_BRIEF = "Autonomous growth cycle: find and act on the highest-leverage growth moves available right now."


@dataclass
class CmoCycleResult:
    session_id: str
    ok: bool
    error: str | None = None
    code: str | None = None
    diagnosis: str | None = None
    north_star_metric: str | None = None
    actions: list[ActionItemView] = field(default_factory=list)

    def wire(self) -> dict[str, Any]:
        return {
            "sessionId": self.session_id,
            "ok": self.ok,
            "error": self.error,
            "code": self.code,
            "diagnosis": self.diagnosis,
            "northStarMetric": self.north_star_metric,
            "actions": [a.wire() for a in self.actions],
        }


async def run_cmo_cycle(
    settings: Settings,
    llm: LLM,
    *,
    user_id: str,
    trigger: str,
    focus: str | None = None,
    max_actions: int = 5,
    emit_raw: Emit | None = None,
) -> CmoCycleResult:
    cfg = await load_runtime_config(settings)
    assert_available(settings, cfg)
    if not cfg.agent("marketing").enabled:
        raise GuardError("disabled", 503, "The AI CMO is disabled by the platform administrator.")
    async with session_scope() as db:
        scope = await q.resolve_scope(db, user_id)
    focus = (focus or "").strip()[: settings.max_topic_chars] or None
    max_actions = min(8, max(1, max_actions))
    sid = await open_session(
        settings,
        user_id=user_id,
        workspace_id=scope.workspace_id,
        kind="cmo_cycle",
        trigger=trigger,
        topic=f"CMO growth cycle — {focus}" if focus else "CMO growth cycle",
    )

    def emit(e: Any) -> None:
        if emit_raw is not None:
            try:
                emit_raw(e)
            except Exception:
                log.debug("emit dropped")

    started = time.monotonic()
    usage = Usage_()
    credit: CreditSplit | None = None
    ctx = {"session_id": sid, "user_id": user_id, "trigger": trigger}

    try:
        with span("cmo.cycle", session_id=sid, user_id=user_id, trigger=trigger):
            credit = await charge_session(user_id, sid, settings.cmo_credit_cost, "executive_cmo_cycle")
            emit(
                SessionStarted(
                    session_id=sid,
                    topic=focus or "CMO growth cycle",
                    agents=[AgentRef(id="marketing", title=EXECUTIVES["marketing"].title)],
                )
            )
            snapshot = await build_snapshot(scope)
            context = prompts.shared_context(
                business_name=snapshot.business_name, topic=focus or DEFAULT_BRIEF, snapshot_json=snapshot.for_prompt()
            )
            current_metrics = snapshot.metric_values()
            async with session_scope() as db:
                await db.execute(
                    update(ExecutiveSession).where(ExecutiveSession.id == sid).values(snapshot=snapshot.to_json())
                )
                autonomy = await q.autonomy_profile(db, user_id)
            emit(SnapshotReady(data_sources=snapshot.data_sources, data_gaps=snapshot.data_gaps))

            # 1-2. Plan
            cmo, cmo_cfg = EXECUTIVES["marketing"], cfg.agent("marketing")
            emit(AgentThinking(agent_id="marketing", round=1))
            res = await llm.structured(
                model=cmo_cfg.model or settings.chair_model,
                temperature=cmo_cfg.temperature if cmo_cfg.temperature is not None else 0.5,
                context=context,
                system=prompts.executive_system_prompt(cmo, cmo_cfg.prompt_addendum),
                prompt=prompts.cmo_plan_prompt(
                    max_actions=max_actions,
                    autonomy=autonomy,
                    catalog=catalog_for_prompt(),
                    metrics=metrics_for_prompt(current_metrics),
                ),
                schema=CmoPlan,
                tools=(
                    "get_channel_performance",
                    "get_messaging_health",
                    "get_pipeline_breakdown",
                    "get_unit_economics",
                    "get_recent_board_decisions",
                ),
                scope=scope,
                on_tool=lambda t: emit(AgentTool(agent_id="marketing", tool=tool_label(t))),
                max_tool_steps=settings.max_tool_steps + 1,
            )
            usage.track(res)
            plan = CmoPlan(
                diagnosis=res.output.diagnosis[:1200],
                north_star_metric=res.output.north_star_metric[:300],
                opportunities=res.output.opportunities[:3],
                actions=sanitize_actions(res.output.actions, max_actions),
                success_metrics=sanitize_metrics(res.output.success_metrics, 3),
                no_action_reason=res.output.no_action_reason[:600],
            )
            await save_turn(
                sid,
                "marketing",
                1,
                stance="support" if plan.actions else "abstain",
                confidence=0,
                relevance=1,
                headline=plan.diagnosis[:300],
                content=plan.wire(),
                res=res,
            )

            # 3. Checks & balances
            forced: dict[int, str] = {}
            reviews: list[dict[str, Any]] = []
            if plan.actions:
                plan_doc: dict[str, object] = {
                    "diagnosis": plan.diagnosis,
                    "actions": [{"index": i, **a.wire()} for i, a in enumerate(plan.actions)],
                }
                candidates: tuple[ExecutiveId, ...] = ("finance", "doctor")
                reviewers = [r for r in candidates if cfg.agent(r).enabled]

                async def review(r: ExecutiveId) -> None:
                    emit(AgentThinking(agent_id=r, round=2))
                    rc = cfg.agent(r)
                    try:
                        rres = await llm.structured(
                            model=rc.model or settings.agent_model,
                            temperature=rc.temperature if rc.temperature is not None else 0.2,
                            context=context,
                            system=prompts.executive_system_prompt(EXECUTIVES[r], rc.prompt_addendum),
                            prompt=prompts.plan_review_prompt(reviewer=r, plan=plan_doc),
                            schema=PlanReview,
                        )
                    except Exception as exc:
                        err = classify_error(exc)
                        log.warning(
                            "reviewer failed",
                            extra={"evt": "executive.cmo.reviewer_failed", **ctx, "reviewer": r, "code": err.code},
                        )
                        for i in range(len(plan.actions)):
                            forced[i] = f"{EXECUTIVES[r].title} review unavailable — held for human approval."
                        await save_turn(
                            sid,
                            r,
                            2,
                            stance="abstain",
                            confidence=0,
                            relevance=1,
                            headline="Review unavailable",
                            content={},
                            res=None,
                            error=f"{err.code}: {exc.__cause__ or exc}",
                        )
                        emit(AgentFailed(agent_id=r, round=2, error=AGENT_UNAVAILABLE))
                        return
                    rv = rres.output
                    usage.track(rres)
                    reviews.append({"agentId": r, "review": rv.wire()})
                    flagged = range(len(plan.actions)) if rv.verdict == "block" else rv.flagged_action_indexes
                    for idx in flagged:
                        if 0 <= idx < len(plan.actions):
                            note = f"{EXECUTIVES[r].title} flagged this for review: {rv.summary}"[:600]
                            forced[idx] = f"{forced[idx]} | {note}" if idx in forced else note
                    stance = {"approve": "support", "block": "oppose"}.get(rv.verdict, "conditional")
                    await save_turn(
                        sid,
                        r,
                        2,
                        stance=stance,
                        confidence=0,
                        relevance=1,
                        headline=rv.summary[:300],
                        content=rv.wire(),
                        res=rres,
                    )

                await asyncio.gather(*(review(r) for r in reviewers))

            # 4. Persist + execute
            created = await persist_proposed_actions(
                session_id=sid,
                scope=scope,
                actions=plan.actions,
                autonomy=autonomy,
                session_requires_approval=False,
                forced_approval=forced,
            )
            emit(ActionsCreated(actions=[to_public_view(a) for a in created]))
            final = [to_public_view(a) for a in await execute_approved_for_session(sid, scope)]
            emit(ActionsCreated(actions=final))

            # 5. Outcome reviews
            await create_reviews(
                session_id=sid, user_id=user_id, metrics=plan.success_metrics, current_values=current_metrics
            )

            duration = int((time.monotonic() - started) * 1000)
            async with session_scope() as db:
                await db.execute(
                    update(ExecutiveSession)
                    .where(ExecutiveSession.id == sid)
                    .values(
                        status="completed",
                        lead_agent_id="marketing",
                        resolution={**plan.wire(), "reviews": reviews},
                        requires_approval=any(a.status == "pending_approval" for a in final),
                        input_tokens=usage.input,
                        cached_input_tokens=usage.cached,
                        output_tokens=usage.output,
                        duration_ms=duration,
                        completed_at=utcnow(),
                    )
                )
            SESSIONS.labels("cmo_cycle", "completed").inc()
            SESSION_SECONDS.labels("cmo_cycle").observe(duration / 1000)
            log.info(
                "cmo cycle completed",
                extra={"evt": "executive.cmo.completed", **ctx, "duration_ms": duration, "actions": len(final)},
            )
            emit(
                SessionCompleted(
                    session_id=sid, duration_ms=duration, credits_charged=(credit.trial + credit.paid) if credit else 0
                )
            )
            return CmoCycleResult(
                sid, True, diagnosis=plan.diagnosis, north_star_metric=plan.north_star_metric, actions=final
            )

    except Exception as exc:
        code, message = await fail_session(
            kind="cmo_cycle", sid=sid, user_id=user_id, exc=exc, usage=usage, started=started, credit=credit
        )
        pub_code, pub_message = public_error(code, message)
        emit(SessionFailed(session_id=sid, error=pub_message, code=pub_code))
        return CmoCycleResult(sid, False, error=message, code=code)
