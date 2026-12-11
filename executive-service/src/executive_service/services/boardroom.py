"""AI Executive Boardroom — deliberation protocol.

 0. Guard: kill switch, provider configured, one running session per merchant
    (advisory lock), hourly rate limit, monthly token budget, optional credits.
 1. Briefing: a live BusinessSnapshot from the merchant's own data, wrapped in
    ONE shared context that every call reuses (provider prompt cache).
 2. Round 1 (parallel, independent): each executive takes a position, optionally
    drilling into evidence with read-only tools. Independence avoids anchoring.
 3. Lead selection: self-reported relevance × confidence blended with a keyword
    prior — deterministic.
 4. Round 2 (parallel): cross-examination; stance changes need stated reasons.
 5. Chair synthesis: resolution, dissent, measurable metrics, catalog actions.
 6. Deterministic weighted consensus + veto rules (CFO on spend, Systems Doctor
    on high-severity risk) decide whether the mandate needs human sign-off.
 7. Actions persisted through the approval policy; auto-approved ones execute.
 8. Success metrics become outcome reviews, graded on their review date.

Every step is persisted. The event stream is a view, not the source of truth,
so a dropped client connection never loses or corrupts a session.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert

from executive_service.actions.catalog import CATALOG, catalog_for_prompt
from executive_service.config import Settings
from executive_service.data import queries as q
from executive_service.data.snapshot import build_snapshot
from executive_service.db.models import ExecutiveSession, ExecutiveTurn
from executive_service.db.session import session_scope
from executive_service.domain import prompts
from executive_service.domain.agents import EXECUTIVE_ORDER, EXECUTIVES
from executive_service.domain.consensus import (
    VetoContext,
    Vote,
    compute_consensus,
    keyword_relevance,
    rank_lead_executive,
)
from executive_service.domain.metrics import metrics_for_prompt
from executive_service.domain.public import AGENT_UNAVAILABLE, public_error, tool_label
from executive_service.domain.schemas import (
    ActionsCreated,
    AgentFailed,
    AgentPositionEvent,
    AgentRebuttalEvent,
    AgentRef,
    AgentThinking,
    AgentTool,
    BoardEvent,
    ChairResolution,
    ConsensusEvent,
    ExecutiveId,
    ExecutivePosition,
    ExecutiveRebuttal,
    LeadSelected,
    ResolutionEvent,
    SessionCompleted,
    SessionFailed,
    SessionStarted,
    SnapshotReady,
    Usage,
    sanitize_position,
    sanitize_rebuttal,
    sanitize_resolution,
)
from executive_service.ids import new_id, utcnow
from executive_service.llm.client import LLM, AIError, LLMResult, classify_error
from executive_service.logging_setup import get_logger
from executive_service.observability import SESSION_SECONDS, SESSIONS, span
from executive_service.services.execution import (
    execute_approved_for_session,
    persist_proposed_actions,
    to_public_view,
)
from executive_service.services.guard import (
    CreditSplit,
    GuardError,
    RuntimeConfig,
    assert_available,
    charge_session,
    load_runtime_config,
    open_session,
    refund_session,
    validate_topic,
)
from executive_service.services.outcomes import create_reviews

log = get_logger(__name__)
Emit = Callable[[BoardEvent], None]


@dataclass(frozen=True)
class PreparedSession:
    session_id: str
    scope: q.Scope
    topic: str
    cfg: RuntimeConfig
    roster: tuple[ExecutiveId, ...]


class Usage_:
    """Token accounting for a session."""

    def __init__(self) -> None:
        self.input = 0
        self.cached = 0
        self.output = 0

    def track(self, res: LLMResult[Any]) -> None:
        self.input += res.input_tokens
        self.cached += res.cached_input_tokens
        self.output += res.output_tokens

    def wire(self) -> Usage:
        return Usage(input_tokens=self.input, output_tokens=self.output)


async def prepare_boardroom(
    settings: Settings, *, user_id: str, topic: object, trigger: str = "manual"
) -> PreparedSession:
    """Validates and reserves a session. Raises GuardError (with HTTP status) before any streaming starts."""
    clean = validate_topic(topic, settings.max_topic_chars)
    cfg = await load_runtime_config(settings)
    assert_available(settings, cfg)
    roster = tuple(a for a in EXECUTIVE_ORDER if cfg.agent(a).enabled)
    if not roster:
        raise GuardError("disabled", 503, "No executives are enabled.")
    async with session_scope() as db:
        scope = await q.resolve_scope(db, user_id)
    sid = await open_session(
        settings, user_id=user_id, workspace_id=scope.workspace_id, kind="boardroom", trigger=trigger, topic=clean
    )
    return PreparedSession(sid, scope, clean, cfg, roster)


async def save_turn(
    session_id: str,
    agent_id: str,
    round_: int,
    *,
    stance: str,
    confidence: float,
    relevance: float,
    headline: str,
    content: Any,
    res: LLMResult[Any] | None,
    error: str | None = None,
) -> None:
    try:
        async with session_scope() as db:
            await db.execute(
                insert(ExecutiveTurn)
                .values(
                    id=new_id(),
                    session_id=session_id,
                    agent_id=agent_id,
                    round=round_,
                    stance=stance,
                    confidence=confidence,
                    relevance=relevance,
                    headline=headline[:1000],
                    content=content,
                    model=res.model if res else None,
                    input_tokens=res.input_tokens if res else 0,
                    cached_input_tokens=res.cached_input_tokens if res else 0,
                    output_tokens=res.output_tokens if res else 0,
                    tool_calls=res.tool_calls if res else 0,
                    latency_ms=res.latency_ms if res else 0,
                    error=error[:4000] if error else None,
                    created_at=utcnow(),
                )
                .on_conflict_do_nothing(index_elements=["sessionId", "agentId", "round"])
            )
    except Exception as exc:
        log.error(
            "turn persist failed",
            extra={
                "evt": "executive.turn_persist_failed",
                "session_id": session_id,
                "agent_id": agent_id,
                "error": str(exc),
            },
        )


async def fail_session(
    *, kind: str, sid: str, user_id: str, exc: BaseException, usage: Usage_, started: float, credit: CreditSplit | None
) -> tuple[str, str]:
    """Marks a session failed, refunds credits and returns (code, user-safe message)."""
    ctx = {"session_id": sid, "user_id": user_id}
    if isinstance(exc, GuardError | AIError):
        code, message = exc.code, exc.message
    else:
        err = classify_error(exc)
        if err.code != "ai_error":
            code, message = err.code, err.message
        else:
            code, message = "internal_error", "The session failed unexpectedly."
            log.exception("session crashed", extra={"evt": f"executive.{kind}.crashed", **ctx})
    log.warning("session failed", extra={"evt": f"executive.{kind}.failed", **ctx, "code": code})
    try:
        async with session_scope() as db:
            await db.execute(
                update(ExecutiveSession)
                .where(ExecutiveSession.id == sid)
                .values(
                    status="failed",
                    error=f"{code}: {exc.__cause__ or exc}"[:4000],
                    input_tokens=usage.input,
                    cached_input_tokens=usage.cached,
                    output_tokens=usage.output,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    completed_at=utcnow(),
                )
            )
    except Exception:
        log.exception("could not mark session failed", extra=ctx)
    await refund_session(user_id, sid, credit)
    SESSIONS.labels(kind, "failed").inc()
    return code, message


async def run_boardroom(settings: Settings, llm: LLM, prep: PreparedSession, emit_raw: Emit | None = None) -> bool:
    def emit(e: BoardEvent) -> None:
        if emit_raw is None:
            return
        try:
            emit_raw(e)
        except Exception:  # client gone — the session continues and is persisted
            log.debug("emit dropped")

    started = time.monotonic()
    usage = Usage_()
    sid, scope, topic, cfg, roster = prep.session_id, prep.scope, prep.topic, prep.cfg, prep.roster
    credit: CreditSplit | None = None
    ctx = {"session_id": sid, "user_id": scope.user_id}

    try:
        with span("boardroom.session", session_id=sid, user_id=scope.user_id):
            credit = await charge_session(scope.user_id, sid, settings.boardroom_credit_cost, "executive_boardroom")
            emit(
                SessionStarted(
                    session_id=sid, topic=topic, agents=[AgentRef(id=a, title=EXECUTIVES[a].title) for a in roster]
                )
            )
            log.info("boardroom started", extra={"evt": "executive.boardroom.started", **ctx, "roster": list(roster)})

            # 1. Briefing → one shared, cacheable context for every call in this session
            with span("boardroom.snapshot"):
                snapshot = await build_snapshot(scope)
            context = prompts.shared_context(
                business_name=snapshot.business_name, topic=topic, snapshot_json=snapshot.for_prompt()
            )
            async with session_scope() as db:
                await db.execute(
                    update(ExecutiveSession).where(ExecutiveSession.id == sid).values(snapshot=snapshot.to_json())
                )
            emit(SnapshotReady(data_sources=snapshot.data_sources, data_gaps=snapshot.data_gaps))

            # 2. Round 1 — independent positions (streamed in completion order)
            positions: dict[ExecutiveId, ExecutivePosition] = {}
            failures: list[AIError] = []

            async def take_position(aid: ExecutiveId) -> None:
                d, ac = EXECUTIVES[aid], cfg.agent(aid)
                emit(AgentThinking(agent_id=aid, round=1))
                try:
                    res = await llm.structured(
                        model=ac.model or settings.agent_model,
                        temperature=ac.temperature if ac.temperature is not None else 0.4,
                        context=context,
                        system=prompts.executive_system_prompt(d, ac.prompt_addendum),
                        prompt=prompts.position_prompt(tool_names=d.tools),
                        schema=ExecutivePosition,
                        tools=d.tools,
                        scope=scope,
                        on_tool=lambda t: emit(AgentTool(agent_id=aid, tool=tool_label(t))),
                    )
                except Exception as exc:
                    err = classify_error(exc)
                    failures.append(err)
                    log.warning(
                        "agent failed",
                        extra={
                            "evt": "executive.boardroom.agent_failed",
                            **ctx,
                            "agent_id": aid,
                            "round": 1,
                            "code": err.code,
                        },
                    )
                    await save_turn(
                        sid,
                        aid,
                        1,
                        stance="abstain",
                        confidence=0,
                        relevance=0,
                        headline="Did not report (agent error)",
                        content={},
                        res=None,
                        error=f"{err.code}: {exc.__cause__ or exc}",
                    )
                    emit(AgentFailed(agent_id=aid, round=1, error=AGENT_UNAVAILABLE))
                    return
                p = sanitize_position(res.output)
                positions[aid] = p
                usage.track(res)
                await save_turn(
                    sid,
                    aid,
                    1,
                    stance=p.stance,
                    confidence=p.confidence,
                    relevance=p.relevance,
                    headline=p.headline,
                    content=p.wire(),
                    res=res,
                )
                emit(AgentPositionEvent(agent_id=aid, position=p))

            with span("boardroom.round1"):
                await asyncio.gather(*(take_position(a) for a in roster))

            quorum = min(settings.quorum, len(roster))
            if len(positions) < quorum:
                codes = {f.code for f in failures}
                if failures and len(codes) == 1 and failures[0].code != "ai_error":
                    raise GuardError(failures[0].code, 502, failures[0].message)
                raise GuardError(
                    "no_quorum",
                    502,
                    f"Only {len(positions)} of {len(roster)} executives reported (quorum {quorum}). The session was not concluded.",
                )

            # 3. Lead executive
            prior = keyword_relevance(topic, {a: EXECUTIVES[a].keywords for a in roster})
            ranking = rank_lead_executive([(a, p.relevance, p.confidence) for a, p in positions.items()], prior)
            lead = ranking[0].agent_id
            async with session_scope() as db:
                await db.execute(update(ExecutiveSession).where(ExecutiveSession.id == sid).values(lead_agent_id=lead))
            emit(LeadSelected(agent_id=lead, ranking=ranking))

            # 4. Round 2 — cross-examination (failures are non-fatal: round-1 stance stands)
            rebuttals: dict[ExecutiveId, ExecutiveRebuttal] = {}

            async def rebut(aid: ExecutiveId, own: ExecutivePosition) -> None:
                d, ac = EXECUTIVES[aid], cfg.agent(aid)
                emit(AgentThinking(agent_id=aid, round=2))
                try:
                    res = await llm.structured(
                        model=ac.model or settings.agent_model,
                        temperature=ac.temperature if ac.temperature is not None else 0.4,
                        context=context,
                        system=prompts.executive_system_prompt(d, ac.prompt_addendum),
                        prompt=prompts.rebuttal_prompt(
                            own=own, others=[(o, p) for o, p in positions.items() if o != aid]
                        ),
                        schema=ExecutiveRebuttal,
                    )
                except Exception as exc:
                    err = classify_error(exc)
                    log.warning(
                        "agent failed",
                        extra={
                            "evt": "executive.boardroom.agent_failed",
                            **ctx,
                            "agent_id": aid,
                            "round": 2,
                            "code": err.code,
                        },
                    )
                    await save_turn(
                        sid,
                        aid,
                        2,
                        stance=own.stance,
                        confidence=own.confidence,
                        relevance=own.relevance,
                        headline="Round-1 position stands (rebuttal error)",
                        content={},
                        res=None,
                        error=f"{err.code}: {exc.__cause__ or exc}",
                    )
                    emit(AgentFailed(agent_id=aid, round=2, error=AGENT_UNAVAILABLE))
                    return
                r = sanitize_rebuttal(res.output, aid)
                rebuttals[aid] = r
                usage.track(res)
                await save_turn(
                    sid,
                    aid,
                    2,
                    stance=r.final_stance,
                    confidence=r.confidence,
                    relevance=own.relevance,
                    headline=r.updated_recommendation,
                    content=r.wire(),
                    res=res,
                )
                emit(AgentRebuttalEvent(agent_id=aid, rebuttal=r))

            if settings.debate_rounds >= 2 and len(positions) > 1:
                with span("boardroom.round2"):
                    await asyncio.gather(*(rebut(a, p) for a, p in positions.items()))

            # 5. Votes + preliminary consensus (assumes spend so the chair knows a CFO veto would bind)
            votes = [
                Vote(
                    agent_id=a,
                    stance=rebuttals[a].final_stance if a in rebuttals else p.stance,
                    confidence=rebuttals[a].confidence if a in rebuttals else p.confidence,
                    relevance=p.relevance,
                    weight=EXECUTIVES[a].weight * (cfg.agent(a).voting_weight or 1.0),
                )
                for a, p in positions.items()
            ]
            flaggers = frozenset(a for a, p in positions.items() if any(r.severity == "high" for r in p.risks))
            holders: dict[str, Literal["spend", "risk"]] = {
                a: v.domain for a in roster if (v := EXECUTIVES[a].veto) is not None
            }
            preliminary = compute_consensus(
                votes, VetoContext(commits_spend=True, high_risk_flaggers=flaggers, veto_holders=holders)
            )

            # 6. Chair synthesis
            emit(AgentThinking(agent_id="chair", round=3))
            async with session_scope() as db:
                autonomy = await q.autonomy_profile(db, scope.user_id)
            chair = cfg.agent("chair")
            current_metrics = snapshot.metric_values()
            try:
                with span("boardroom.chair"):
                    res = await llm.structured(
                        model=chair.model or settings.chair_model,
                        temperature=chair.temperature if chair.temperature is not None else 0.3,
                        context=context,
                        system=prompts.chair_system_prompt(chair.prompt_addendum),
                        prompt=prompts.chair_prompt(
                            record=[(a, p, rebuttals.get(a)) for a, p in positions.items()],
                            consensus=preliminary,
                            lead_agent_id=lead,
                            autonomy=autonomy,
                            catalog=catalog_for_prompt(),
                            metrics=metrics_for_prompt(current_metrics),
                        ),
                        schema=ChairResolution,
                    )
            except Exception as exc:
                err = classify_error(exc)
                await save_turn(
                    sid,
                    "chair",
                    3,
                    stance="abstain",
                    confidence=0,
                    relevance=0,
                    headline="Chair could not synthesise a resolution",
                    content={},
                    res=None,
                    error=f"{err.code}: {exc.__cause__ or exc}",
                )
                raise err from exc
            resolution = sanitize_resolution(res.output)
            usage.track(res)
            chair_stance = {"reject": "oppose", "approve": "support"}.get(resolution.decision, "conditional")
            await save_turn(
                sid,
                "chair",
                3,
                stance=chair_stance,
                confidence=preliminary.agreement_pct / 100,
                relevance=1,
                headline=resolution.resolution,
                content=resolution.wire(),
                res=res,
            )

            # 7. Final consensus with the resolution's real spend profile
            commits_spend = any(
                a.estimated_cost > 0 or (CATALOG.get(a.type) and CATALOG[a.type].category == "spend")
                for a in resolution.actions
            )
            consensus = compute_consensus(
                votes, VetoContext(commits_spend=commits_spend, high_risk_flaggers=flaggers, veto_holders=holders)
            )
            requires_approval = consensus.label in ("blocked", "divided") or resolution.decision in ("defer", "reject")
            emit(ConsensusEvent(consensus=consensus))
            public_res = resolution.model_copy(
                update={"actions": [a.model_copy(update={"payload_json": "", "type": ""}) for a in resolution.actions]}
            )
            emit(ResolutionEvent(resolution=public_res, requires_approval=requires_approval))

            # 8. Actions — deferred/rejected mandates keep their actions for the record, nothing auto-runs
            created = await persist_proposed_actions(
                session_id=sid,
                scope=scope,
                actions=resolution.actions,
                autonomy=autonomy,
                session_requires_approval=requires_approval,
            )
            emit(ActionsCreated(actions=[to_public_view(a) for a in created]))
            final = await execute_approved_for_session(sid, scope)
            if any(a.status in ("executed", "failed") for a in final):
                emit(ActionsCreated(actions=[to_public_view(a) for a in final]))

            # 9. Outcome reviews (rejected resolutions commit to nothing)
            if resolution.decision != "reject":
                await create_reviews(
                    session_id=sid,
                    user_id=scope.user_id,
                    metrics=resolution.success_metrics,
                    current_values=current_metrics,
                )

            duration = int((time.monotonic() - started) * 1000)
            async with session_scope() as db:
                await db.execute(
                    update(ExecutiveSession)
                    .where(ExecutiveSession.id == sid)
                    .values(
                        status="completed",
                        resolution={**resolution.wire(), "consensus": consensus.wire(), "leadAgentId": lead},
                        consensus_pct=consensus.agreement_pct,
                        consensus_label=consensus.label,
                        requires_approval=requires_approval,
                        input_tokens=usage.input,
                        cached_input_tokens=usage.cached,
                        output_tokens=usage.output,
                        duration_ms=duration,
                        completed_at=utcnow(),
                    )
                )
            SESSIONS.labels("boardroom", "completed").inc()
            SESSION_SECONDS.labels("boardroom").observe(duration / 1000)
            log.info(
                "boardroom completed",
                extra={
                    "evt": "executive.boardroom.completed",
                    **ctx,
                    "duration_ms": duration,
                    "consensus": consensus.label,
                    "actions": len(created),
                    "input_tokens": usage.input,
                    "cached_input_tokens": usage.cached,
                },
            )
            emit(
                SessionCompleted(
                    session_id=sid, duration_ms=duration, credits_charged=(credit.trial + credit.paid) if credit else 0
                )
            )
            return True

    except Exception as exc:
        code, message = await fail_session(
            kind="boardroom", sid=sid, user_id=scope.user_id, exc=exc, usage=usage, started=started, credit=credit
        )
        pub_code, pub_message = public_error(code, message)
        emit(SessionFailed(session_id=sid, error=pub_message, code=pub_code))
        return False
