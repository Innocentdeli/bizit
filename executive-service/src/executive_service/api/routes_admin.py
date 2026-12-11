"""Platform-admin API (backend for the upcoming admin console)."""

from __future__ import annotations

import re
from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from executive_service.api.security import PlatformAdmin
from executive_service.config import get_settings
from executive_service.db.models import ExecutiveAgentConfig, ExecutiveAutopilot, ExecutiveTenantLimit, User
from executive_service.db.session import session_scope
from executive_service.domain.schemas import CamelModel
from executive_service.ids import utcnow
from executive_service.logging_setup import get_logger
from executive_service.services import queries_api as qa
from executive_service.services.guard import GuardError, token_usage
from executive_service.services.outcomes import list_outcomes
from executive_service.services.outcomes import scorecard as outcome_scorecard

router = APIRouter(prefix="/v1/admin", tags=["admin"])
log = get_logger(__name__)
_MODEL_RE = re.compile(r"^[a-zA-Z0-9._:-]{2,64}$")


class AgentConfigPatch(CamelModel):
    enabled: bool | None = None
    model: str | None = None
    temperature: float | None = Field(None, ge=0, le=2)
    prompt_addendum: str | None = Field(None, max_length=4000)
    voting_weight: float | None = Field(None, ge=0.1, le=3)
    clear: list[str] = Field(
        default_factory=list, description="Fields to reset to default: model, temperature, promptAddendum"
    )


class AutopilotToggle(CamelModel):
    enabled: bool


class TenantLimitBody(CamelModel):
    monthly_token_budget: int | None = Field(None, ge=0, description="null = platform default, 0 = unlimited")


@router.get("/overview")
async def overview(_: PlatformAdmin, days: Annotated[int, Query(ge=1, le=90)] = 7) -> dict[str, Any]:
    async with session_scope() as db:
        return await qa.admin_overview(db, get_settings(), days)


@router.get("/agents")
async def agents(_: PlatformAdmin) -> dict[str, Any]:
    async with session_scope() as db:
        return {"agents": await qa.list_agent_configs(db)}


@router.patch("/agents/{agent_id}")
async def patch_agent(admin: PlatformAdmin, agent_id: str, body: AgentConfigPatch) -> dict[str, Any]:
    if agent_id not in qa.CONFIGURABLE:
        raise GuardError("not_found", 404, f'Unknown agent "{agent_id}".')
    if body.model is not None and not _MODEL_RE.match(body.model):
        raise GuardError("bad_request", 400, "Invalid model id.")
    values: dict[str, Any] = {"updatedBy": admin, "updatedAt": utcnow()}
    if body.enabled is not None:
        values["enabled"] = body.enabled
    if body.model is not None:
        values["model"] = body.model
    if body.temperature is not None:
        values["temperature"] = body.temperature
    if body.prompt_addendum is not None:
        values["promptAddendum"] = body.prompt_addendum.strip() or None
    if body.voting_weight is not None:
        values["votingWeight"] = body.voting_weight
    for f in body.clear:
        if f in ("model", "temperature", "promptAddendum"):
            values[f] = None
    async with session_scope() as db:
        create = {"agentId": agent_id, "enabled": True, "votingWeight": 1.0, **values}
        await db.execute(
            pg_insert(ExecutiveAgentConfig.__table__)  # type: ignore[arg-type]  # Core table insert keyed by column names
            .values(**create)
            .on_conflict_do_update(index_elements=["agentId"], set_=values)
        )
    log.info(
        "agent config updated",
        extra={"evt": "executive.admin_config_updated", "agent_id": agent_id, "by": admin, "fields": sorted(values)},
    )
    async with session_scope() as db:
        return {"agents": await qa.list_agent_configs(db)}


@router.get("/sessions")
async def sessions(
    _: PlatformAdmin,
    user_id: Annotated[str | None, Query(alias="userId")] = None,
    kind: str | None = None,
    status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, Any]:
    async with session_scope() as db:
        return {"sessions": await qa.list_sessions(db, user_id=user_id, kind=kind, status=status, limit=limit)}


@router.get("/sessions/{session_id}")
async def session_detail(_: PlatformAdmin, session_id: str) -> JSONResponse:
    async with session_scope() as db:
        view = await qa.session_view(db, session_id, None, include_snapshot=True)
    if view is None:
        return JSONResponse({"ok": False, "code": "not_found", "error": "Session not found."}, status_code=404)
    return JSONResponse({"ok": True, "session": view})


@router.get("/autopilots")
async def autopilots(_: PlatformAdmin, limit: Annotated[int, Query(ge=1, le=500)] = 100) -> dict[str, Any]:
    async with session_scope() as db:
        rows = (
            await db.execute(
                select(ExecutiveAutopilot, User.email, User.business_name)
                .join(User, User.id == ExecutiveAutopilot.user_id)
                .order_by(ExecutiveAutopilot.updated_at.desc())
                .limit(limit)
            )
        ).all()
    return {
        "autopilots": [
            {"userId": ap.user_id, "email": email, "businessName": name, **qa.autopilot_view(ap)}
            for ap, email, name in rows
        ]
    }


@router.put("/autopilots/{user_id}")
async def set_autopilot(admin: PlatformAdmin, user_id: str, body: AutopilotToggle) -> dict[str, Any]:
    async with session_scope() as db:
        res = await db.execute(
            update(ExecutiveAutopilot)
            .where(ExecutiveAutopilot.user_id == user_id)
            .values(
                enabled=body.enabled,
                next_run_at=utcnow() if body.enabled else None,
                updated_at=utcnow(),
                **({"consecutive_failures": 0} if body.enabled else {}),
            )
        )
        if (res.rowcount or 0) == 0:  # type: ignore[attr-defined]
            raise GuardError("not_found", 404, "This business has no autopilot configured.")
    log.info(
        "autopilot set by admin",
        extra={"evt": "executive.admin_autopilot_set", "user_id": user_id, "enabled": body.enabled, "by": admin},
    )
    async with session_scope() as db:
        return qa.autopilot_view(await db.get(ExecutiveAutopilot, user_id))


@router.get("/limits/{user_id}")
async def get_limit(_: PlatformAdmin, user_id: str) -> dict[str, Any]:
    async with session_scope() as db:
        override = await db.scalar(
            select(ExecutiveTenantLimit.monthly_token_budget).where(ExecutiveTenantLimit.user_id == user_id)
        )
        return {"userId": user_id, "override": override, **(await token_usage(db, get_settings(), user_id))}


@router.put("/limits/{user_id}")
async def put_limit(admin: PlatformAdmin, user_id: str, body: TenantLimitBody) -> dict[str, Any]:
    async with session_scope() as db:
        if await db.get(User, user_id) is None:
            raise GuardError("not_found", 404, "Unknown business.")
        values = {"monthlyTokenBudget": body.monthly_token_budget, "updatedBy": admin, "updatedAt": utcnow()}
        await db.execute(
            pg_insert(ExecutiveTenantLimit.__table__)  # type: ignore[arg-type]
            .values(userId=user_id, **values)
            .on_conflict_do_update(index_elements=["userId"], set_=values)
        )
    log.info(
        "tenant limit set",
        extra={
            "evt": "executive.admin_limit_set",
            "user_id": user_id,
            "budget": body.monthly_token_budget,
            "by": admin,
        },
    )
    async with session_scope() as db:
        return {
            "userId": user_id,
            "override": body.monthly_token_budget,
            **(await token_usage(db, get_settings(), user_id)),
        }


@router.get("/outcomes")
async def admin_outcomes(
    _: PlatformAdmin,
    user_id: Annotated[str | None, Query(alias="userId")] = None,
    status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> dict[str, Any]:
    return {
        "scorecard": await outcome_scorecard(user_id),
        "outcomes": await list_outcomes(user_id, status=status, limit=limit),
    }
