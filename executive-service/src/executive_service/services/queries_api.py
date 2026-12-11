"""Read models + merchant/admin services exposed over the API."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from executive_service.config import Settings
from executive_service.db.models import (
    ExecutiveActionItem,
    ExecutiveAgentConfig,
    ExecutiveAutopilot,
    ExecutiveOutcomeReview,
    ExecutiveSession,
    ExecutiveTurn,
    User,
)
from executive_service.domain import prompts
from executive_service.domain.agents import EXECUTIVE_ORDER, EXECUTIVES
from executive_service.domain.schemas import ExecutiveId, GrowthLoopCopy
from executive_service.ids import utcnow
from executive_service.llm.client import LLM
from executive_service.services.execution import to_view
from executive_service.services.guard import load_runtime_config
from executive_service.services.outcomes import to_view as outcome_view


def _iso(d: Any) -> str | None:
    return d.isoformat() + "Z" if d else None


async def session_view(
    db: AsyncSession, session_id: str, user_id: str | None, *, include_snapshot: bool = False
) -> dict[str, Any] | None:
    stmt = select(ExecutiveSession).where(ExecutiveSession.id == session_id)
    if user_id is not None:
        stmt = stmt.where(ExecutiveSession.user_id == user_id)
    s = await db.scalar(stmt)
    if s is None:
        return None
    turns = (
        await db.scalars(
            select(ExecutiveTurn)
            .where(ExecutiveTurn.session_id == s.id)
            .order_by(ExecutiveTurn.round, ExecutiveTurn.created_at)
        )
    ).all()
    actions = (
        await db.scalars(
            select(ExecutiveActionItem)
            .where(ExecutiveActionItem.session_id == s.id)
            .order_by(ExecutiveActionItem.created_at)
        )
    ).all()
    view: dict[str, Any] = {
        "id": s.id,
        "userId": s.user_id,
        "kind": s.kind,
        "trigger": s.trigger,
        "topic": s.topic,
        "status": s.status,
        "leadAgentId": s.lead_agent_id,
        "consensusPct": s.consensus_pct,
        "consensusLabel": s.consensus_label,
        "requiresApproval": s.requires_approval,
        "resolution": s.resolution,
        "error": s.error,
        "usage": {
            "inputTokens": s.input_tokens,
            "cachedInputTokens": s.cached_input_tokens,
            "outputTokens": s.output_tokens,
            "creditsCharged": s.credits_charged,
        },
        "durationMs": s.duration_ms,
        "createdAt": _iso(s.created_at),
        "completedAt": _iso(s.completed_at),
        "turns": [
            {
                "agentId": t.agent_id,
                "round": t.round,
                "stance": t.stance,
                "confidence": t.confidence,
                "relevance": t.relevance,
                "headline": t.headline,
                "content": t.content,
                "model": t.model,
                "inputTokens": t.input_tokens,
                "outputTokens": t.output_tokens,
                "toolCalls": t.tool_calls,
                "latencyMs": t.latency_ms,
                "error": t.error,
            }
            for t in turns
        ],
        "actions": [to_view(a).wire() for a in actions],
        "outcomeReviews": [
            outcome_view(r).wire()
            for r in (
                await db.scalars(
                    select(ExecutiveOutcomeReview)
                    .where(ExecutiveOutcomeReview.session_id == s.id)
                    .order_by(ExecutiveOutcomeReview.created_at)
                )
            ).all()
        ],
    }
    if include_snapshot:
        view["snapshot"] = s.snapshot
    return view


async def list_sessions(
    db: AsyncSession, *, user_id: str | None, kind: str | None, status: str | None, limit: int
) -> list[dict[str, Any]]:
    stmt = select(ExecutiveSession, func.count(ExecutiveActionItem.id)).outerjoin(
        ExecutiveActionItem, ExecutiveActionItem.session_id == ExecutiveSession.id
    )
    if user_id:
        stmt = stmt.where(ExecutiveSession.user_id == user_id)
    if kind:
        stmt = stmt.where(ExecutiveSession.kind == kind)
    if status:
        stmt = stmt.where(ExecutiveSession.status == status)
    rows = (
        await db.execute(
            stmt.group_by(ExecutiveSession.id)
            .order_by(ExecutiveSession.created_at.desc())
            .limit(min(100, max(1, limit)))
        )
    ).all()
    return [
        {
            "id": s.id,
            "userId": s.user_id,
            "kind": s.kind,
            "trigger": s.trigger,
            "topic": s.topic,
            "status": s.status,
            "leadAgentId": s.lead_agent_id,
            "consensusPct": s.consensus_pct,
            "consensusLabel": s.consensus_label,
            "requiresApproval": s.requires_approval,
            "inputTokens": s.input_tokens,
            "outputTokens": s.output_tokens,
            "durationMs": s.duration_ms,
            "error": s.error,
            "createdAt": _iso(s.created_at),
            "actionCount": int(n),
        }
        for s, n in rows
    ]


async def roster(settings: Settings) -> dict[str, Any]:
    cfg = await load_runtime_config(settings)
    return {
        "available": cfg.platform_enabled and settings.ai_configured,
        "agents": [
            {
                "id": a,
                "title": EXECUTIVES[a].title,
                "shortTitle": EXECUTIVES[a].short_title,
                "domain": EXECUTIVES[a].domain,
                "mandate": EXECUTIVES[a].mandate,
                "kpis": list(EXECUTIVES[a].kpis),
                "enabled": cfg.agent(a).enabled,
            }
            for a in EXECUTIVE_ORDER
        ],
    }


def autopilot_view(ap: ExecutiveAutopilot | None) -> dict[str, Any]:
    return {
        "enabled": bool(ap and ap.enabled),
        "cadenceHours": ap.cadence_hours if ap else 24,
        "maxActionsPerCycle": ap.max_actions_per_cycle if ap else 5,
        "focus": (ap.focus or "") if ap else "",
        "nextRunAt": _iso(ap.next_run_at) if ap else None,
        "lastRunAt": _iso(ap.last_run_at) if ap else None,
        "lastSessionId": ap.last_session_id if ap else None,
        "consecutiveFailures": ap.consecutive_failures if ap else 0,
    }


async def growth_copy(
    settings: Settings,
    llm: LLM,
    db: AsyncSession,
    *,
    user_id: str,
    surge_term: str,
    pct_change: float,
    category: str | None,
) -> dict[str, Any]:
    user = await db.get(User, user_id)
    name = (user.business_name if user else None) or "My Business"
    system, prompt = prompts.growth_copy_prompts(
        business_name=name,
        category=category or (user.business_category if user else None) or "General",
        brand_tone=(user.brand_tone if user else None) or "Professional",
        value_proposition=(user.value_proposition if user else None) or "",
        surge_term=surge_term[:200],
        pct_change=pct_change,
    )
    res = await llm.structured(
        model=settings.agent_model, temperature=0.7, system=system, prompt=prompt, schema=GrowthLoopCopy
    )
    out = res.output
    return {
        "emailSubject": out.email_subject[:160],
        "emailBody": out.email_body[:6000],
        "whatsappBody": out.whatsapp_body[:1000],
        "whatsappFollowUp": out.whatsapp_follow_up[:1000],
    }


# ─── Admin ───────────────────────────────────────────────────────────────────

CONFIGURABLE = (*EXECUTIVE_ORDER, "chair", "platform")


async def admin_overview(db: AsyncSession, settings: Settings, days: int) -> dict[str, Any]:
    days = min(90, max(1, days))
    since = utcnow() - timedelta(days=days)
    by_status = dict(
        (
            await db.execute(
                select(ExecutiveSession.status, func.count())
                .where(ExecutiveSession.created_at >= since)
                .group_by(ExecutiveSession.status)
            )
        )
        .tuples()
        .all()
    )
    by_kind = dict(
        (
            await db.execute(
                select(ExecutiveSession.kind, func.count())
                .where(ExecutiveSession.created_at >= since)
                .group_by(ExecutiveSession.kind)
            )
        )
        .tuples()
        .all()
    )
    tin, tout, credits, avg_ms, avg_cons = (
        await db.execute(
            select(
                func.coalesce(func.sum(ExecutiveSession.input_tokens), 0),
                func.coalesce(func.sum(ExecutiveSession.output_tokens), 0),
                func.coalesce(func.sum(ExecutiveSession.credits_charged), 0),
                func.avg(ExecutiveSession.duration_ms),
                func.avg(ExecutiveSession.consensus_pct),
            ).where(ExecutiveSession.created_at >= since)
        )
    ).one()
    actions = dict(
        (
            await db.execute(
                select(ExecutiveActionItem.status, func.count())
                .where(ExecutiveActionItem.created_at >= since)
                .group_by(ExecutiveActionItem.status)
            )
        )
        .tuples()
        .all()
    )
    autopilot = dict(
        (await db.execute(select(ExecutiveAutopilot.enabled, func.count()).group_by(ExecutiveAutopilot.enabled)))
        .tuples()
        .all()
    )
    agents = (
        await db.execute(
            select(
                ExecutiveTurn.agent_id,
                func.count(),
                func.count(ExecutiveTurn.error),
                func.avg(ExecutiveTurn.latency_ms),
                func.avg(ExecutiveTurn.tool_calls),
                func.coalesce(func.sum(ExecutiveTurn.input_tokens), 0),
                func.coalesce(func.sum(ExecutiveTurn.output_tokens), 0),
            )
            .where(ExecutiveTurn.created_at >= since)
            .group_by(ExecutiveTurn.agent_id)
        )
    ).all()
    failures = (
        await db.scalars(
            select(ExecutiveSession)
            .where(ExecutiveSession.created_at >= since, ExecutiveSession.status == "failed")
            .order_by(ExecutiveSession.created_at.desc())
            .limit(10)
        )
    ).all()
    total = sum(int(v) for v in by_status.values())
    cfg = await load_runtime_config(settings)
    return {
        "windowDays": days,
        "aiConfigured": settings.ai_configured,
        "platformEnabled": cfg.platform_enabled,
        "sessions": {
            "total": total,
            "byStatus": {k: int(v) for k, v in by_status.items()},
            "byKind": {k: int(v) for k, v in by_kind.items()},
            "failureRatePct": round(int(by_status.get("failed", 0)) / total * 100, 1) if total else 0,
            "avgDurationMs": round(float(avg_ms or 0)),
            "avgConsensusPct": round(float(avg_cons or 0)),
        },
        "usage": {"inputTokens": int(tin), "outputTokens": int(tout), "creditsCharged": int(credits)},
        "actions": {k: int(v) for k, v in actions.items()},
        "autopilot": {"enabled": int(autopilot.get(True, 0)), "disabled": int(autopilot.get(False, 0))},
        "agents": [
            {
                "agentId": a,
                "turns": int(n),
                "errors": int(e),
                "avgLatencyMs": round(float(lat or 0)),
                "avgToolCalls": round(float(tc or 0), 1),
                "inputTokens": int(i),
                "outputTokens": int(o),
            }
            for a, n, e, lat, tc, i, o in agents
        ],
        "recentFailures": [
            {"id": f.id, "userId": f.user_id, "kind": f.kind, "error": f.error, "createdAt": _iso(f.created_at)}
            for f in failures
        ],
    }


async def list_agent_configs(db: AsyncSession) -> list[dict[str, Any]]:
    rows = {r.agent_id: r for r in (await db.scalars(select(ExecutiveAgentConfig))).all()}
    out = []
    for aid in CONFIGURABLE:
        r = rows.get(aid)
        if aid == "platform":
            title = "Platform kill switch"
        elif aid == "chair":
            title = "Board Chair"
        else:
            title = EXECUTIVES[cast(ExecutiveId, aid)].title
        out.append(
            {
                "agentId": aid,
                "title": title,
                "enabled": r.enabled if r else True,
                "model": r.model if r else None,
                "temperature": r.temperature if r else None,
                "promptAddendum": r.prompt_addendum if r else None,
                "votingWeight": r.voting_weight if r else 1.0,
                "updatedBy": r.updated_by if r else None,
                "updatedAt": _iso(r.updated_at) if r else None,
            }
        )
    return out
