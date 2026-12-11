"""Merchant-facing API (called server-side by Next.js on behalf of a signed-in user)."""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from executive_service.api.background import replay_events, stream_session
from executive_service.api.security import CurrentUser
from executive_service.config import get_settings
from executive_service.data.queries import resolve_scope
from executive_service.db.models import ExecutiveActionItem, ExecutiveAutopilot, ExecutiveSession
from executive_service.db.session import session_scope
from executive_service.domain.public import public_error, public_session, public_session_summary
from executive_service.domain.schemas import CamelModel
from executive_service.ids import utcnow
from executive_service.llm.client import get_llm
from executive_service.services import queries_api as qa
from executive_service.services.boardroom import prepare_boardroom, run_boardroom
from executive_service.services.cmo import run_cmo_cycle
from executive_service.services.execution import decide_action, to_public_view
from executive_service.services.guard import token_usage
from executive_service.services.outcomes import list_outcomes
from executive_service.services.outcomes import scorecard as outcome_scorecard

router = APIRouter(prefix="/v1", tags=["merchant"])


class ConveneBody(CamelModel):
    topic: str = Field(max_length=10_000)


class DecisionBody(CamelModel):
    decision: Literal["approve", "reject", "retry", "complete"]


class AutopilotBody(CamelModel):
    enabled: bool | None = None
    cadence_hours: int | None = Field(None, ge=6, le=168)
    max_actions_per_cycle: int | None = Field(None, ge=1, le=8)
    focus: str | None = Field(None, max_length=1500)


class RunCycleBody(CamelModel):
    focus: str | None = Field(None, max_length=1500)


class GrowthCopyBody(CamelModel):
    surge_term: str = Field(min_length=1, max_length=200)
    pct_change: float
    category: str | None = Field(None, max_length=80)


@router.get("/roster")
async def get_roster(_: CurrentUser) -> dict[str, Any]:
    return await qa.roster(get_settings())


@router.post("/boardroom/sessions", response_model=None)
async def convene(caller: CurrentUser, body: ConveneBody) -> StreamingResponse:
    """Streams a live deliberation as NDJSON. Guard failures return JSON errors before streaming starts."""
    settings = get_settings()
    prep = await prepare_boardroom(settings, user_id=caller.user_id, topic=body.topic, trigger="manual")
    llm = get_llm(settings)
    stream = stream_session(
        prep.session_id, lambda emit: run_boardroom(settings, llm, prep, emit), name=f"boardroom:{prep.session_id}"
    )
    return StreamingResponse(
        stream,
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no", "X-Session-Id": prep.session_id},
    )


@router.post("/boardroom/sessions/sync")
async def convene_sync(caller: CurrentUser, body: ConveneBody) -> JSONResponse:
    """Runs a full deliberation and returns the persisted session (programmatic use)."""
    settings = get_settings()
    prep = await prepare_boardroom(settings, user_id=caller.user_id, topic=body.topic, trigger="api")
    ok = await run_boardroom(settings, get_llm(settings), prep)
    async with session_scope() as db:
        view = await qa.session_view(db, prep.session_id, caller.user_id)
    return JSONResponse({"ok": ok, "session": public_session(view) if view else None}, status_code=200 if ok else 502)


@router.get("/sessions")
async def list_sessions(
    caller: CurrentUser,
    kind: Literal["boardroom", "cmo_cycle"] | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    async with session_scope() as db:
        rows = await qa.list_sessions(db, user_id=caller.user_id, kind=kind, status=None, limit=limit)
    return {"sessions": [public_session_summary(r) for r in rows]}


@router.get("/sessions/{session_id}/events", response_model=None)
async def resume_events(
    caller: CurrentUser, session_id: str, after: Annotated[int, Query(ge=0)] = 0
) -> StreamingResponse | JSONResponse:
    """Replays a session's event log after `seq` and tails it live until the session ends (resume after disconnect)."""
    async with session_scope() as db:
        owned = await db.scalar(
            select(ExecutiveSession.id).where(
                ExecutiveSession.id == session_id, ExecutiveSession.user_id == caller.user_id
            )
        )
    if owned is None:
        return JSONResponse({"ok": False, "code": "not_found", "error": "Session not found."}, status_code=404)
    return StreamingResponse(
        replay_events(session_id, after),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no", "X-Session-Id": session_id},
    )


@router.get("/usage")
async def usage(caller: CurrentUser) -> dict[str, Any]:
    """This month's AI token usage and the effective budget (null = unlimited)."""
    async with session_scope() as db:
        usage = await token_usage(db, get_settings(), caller.user_id)
    # Merchants see their allowance as a percentage, never raw token counts.
    budget, used = usage["budgetTokens"], usage["usedTokens"] or 0
    pct = None if not budget else min(100, round(used / budget * 100))
    return {
        "limited": budget is not None,
        "usedPct": pct,
        "limitReached": bool(budget and used >= budget),
        "resetsOn": next_month(),
    }


@router.get("/outcomes")
async def outcomes(
    caller: CurrentUser,
    status: Literal["pending", "hit", "partial", "miss", "unmeasurable"] | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    return {
        "scorecard": await outcome_scorecard(caller.user_id),
        "outcomes": await list_outcomes(caller.user_id, status=status, limit=limit),
    }


@router.get("/sessions/{session_id}")
async def get_session(caller: CurrentUser, session_id: str) -> JSONResponse:
    async with session_scope() as db:
        view = await qa.session_view(db, session_id, caller.user_id)
    if view is None:
        return JSONResponse({"ok": False, "code": "not_found", "error": "Session not found."}, status_code=404)
    return JSONResponse({"ok": True, "session": public_session(view)})


@router.get("/actions")
async def list_actions(
    caller: CurrentUser,
    status: Annotated[str | None, Query(description="Comma-separated statuses")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    stmt = select(ExecutiveActionItem).where(ExecutiveActionItem.user_id == caller.user_id)
    if status:
        stmt = stmt.where(ExecutiveActionItem.status.in_([s.strip() for s in status.split(",") if s.strip()]))
    async with session_scope() as db:
        rows = (await db.scalars(stmt.order_by(ExecutiveActionItem.created_at.desc()).limit(limit))).all()
    return {"actions": [to_public_view(a).wire() for a in rows]}


@router.post("/actions/{action_id}/decision")
async def decide(caller: CurrentUser, action_id: str, body: DecisionBody) -> dict[str, Any]:
    async with session_scope() as db:
        scope = await resolve_scope(db, caller.user_id)
    row = await decide_action(scope=scope, action_id=action_id, decision=body.decision, actor=f"user:{caller.user_id}")
    return {"ok": True, "action": to_public_view(row).wire()}


@router.get("/autopilot")
async def get_autopilot(caller: CurrentUser) -> dict[str, Any]:
    async with session_scope() as db:
        return qa.autopilot_view(await db.get(ExecutiveAutopilot, caller.user_id))


@router.put("/autopilot")
async def put_autopilot(caller: CurrentUser, body: AutopilotBody) -> dict[str, Any]:
    now = utcnow()
    async with session_scope() as db:
        existing = await db.get(ExecutiveAutopilot, caller.user_id)
        turning_on = body.enabled is True and not (existing and existing.enabled)
        focus = body.focus.strip() or None if body.focus is not None else None
        create = {
            "user_id": caller.user_id,
            "enabled": bool(body.enabled),
            "cadence_hours": body.cadence_hours or 24,
            "max_actions_per_cycle": body.max_actions_per_cycle or 5,
            "focus": focus,
            "next_run_at": now if body.enabled else None,
            "consecutive_failures": 0,
            "created_at": now,
            "updated_at": now,
        }
        upd: dict[str, Any] = {"updated_at": now}
        if body.enabled is not None:
            upd["enabled"] = body.enabled
        if body.cadence_hours is not None:
            upd["cadence_hours"] = body.cadence_hours
        if body.max_actions_per_cycle is not None:
            upd["max_actions_per_cycle"] = body.max_actions_per_cycle
        if body.focus is not None:
            upd["focus"] = focus
        if turning_on:  # schedule an immediate first cycle, clear failure streak
            upd |= {"next_run_at": now, "consecutive_failures": 0}
        if body.enabled is False:
            upd["next_run_at"] = None
        await db.execute(
            insert(ExecutiveAutopilot)
            .values(**create)
            .on_conflict_do_update(index_elements=["userId"], set_=_columns(upd))
        )
    async with session_scope() as db:
        return qa.autopilot_view(await db.get(ExecutiveAutopilot, caller.user_id))


def _columns(values: dict[str, Any]) -> dict[str, Any]:
    """Maps ORM attribute names to DB column names for ON CONFLICT DO UPDATE."""
    return {ExecutiveAutopilot.__mapper__.c[k].name: v for k, v in values.items()}


@router.post("/autopilot/run")
async def run_cycle_now(caller: CurrentUser, body: RunCycleBody) -> JSONResponse:
    settings = get_settings()
    async with session_scope() as db:
        ap = await db.get(ExecutiveAutopilot, caller.user_id)
    res = await run_cmo_cycle(
        settings,
        get_llm(settings),
        user_id=caller.user_id,
        trigger="manual",
        focus=body.focus or (ap.focus if ap else None),
        max_actions=ap.max_actions_per_cycle if ap else 5,
    )
    out = res.wire()
    if not res.ok:
        out["code"], out["error"] = public_error(res.code or "internal_error", res.error or "")
    return JSONResponse(out, status_code=200 if res.ok else 502)


@router.post("/growth-loop/copy")
async def growth_loop_copy(caller: CurrentUser, body: GrowthCopyBody) -> dict[str, Any]:
    settings = get_settings()
    if not settings.ai_configured:
        from executive_service.services.guard import GuardError

        raise GuardError("ai_unavailable", 503, "The AI provider is not configured on this server.")
    async with session_scope() as db:
        return await qa.growth_copy(
            settings,
            get_llm(settings),
            db,
            user_id=caller.user_id,
            surge_term=body.surge_term,
            pct_change=body.pct_change,
            category=body.category,
        )


def next_month() -> str:
    now = utcnow()
    first = (now.replace(day=1) + timedelta(days=32)).replace(day=1)
    return first.date().isoformat()
