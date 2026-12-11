"""Read-only evidence tools executives may call before taking a position.

Tools never mutate state and never return customer contact details. Each call
runs in its own DB session; failures are returned to the model as data
("Data unavailable: …") rather than crashing the agent.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from executive_service.data import queries as q
from executive_service.db.session import session_scope
from executive_service.domain.agents import ToolName

MAX_TOOL_RESULT_CHARS = 12_000


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PipelineArgs(_Args):
    """CRM pipeline detail: counts and value by stage, lead-source conversion, and the largest open deals
    (company, stage, value, days since last update)."""

    stage: Literal["New Lead", "Contacted", "Discovery", "Proposal", "Negotiation"] | None = Field(
        description="Restrict the deal list to one stage, or null for all open stages."
    )


class ChannelArgs(_Args):
    """Per-campaign and per-platform paid media (spend, revenue, ROAS, CPA, CTR, CVR), first-party attribution
    by channel, and live ad deployments for a time window."""

    days: Literal[7, 30, 90] = Field(description="Look-back window in days.")


class NoArgs(_Args):
    pass


class BoardMemoryArgs(_Args):
    """Previous board resolutions and the status of their action items — use to stay consistent with or
    explicitly revisit past decisions."""

    limit: Literal[3, 5, 10]


ToolFn = Callable[[AsyncSession, q.Scope, Any], Awaitable[Any]]


class ToolSpec:
    def __init__(self, name: ToolName, description: str, args: type[BaseModel], fn: ToolFn) -> None:
        self.name = name
        self.description = description
        self.args = args
        self.fn = fn


TOOLS: dict[ToolName, ToolSpec] = {
    "get_pipeline_breakdown": ToolSpec(
        "get_pipeline_breakdown",
        PipelineArgs.__doc__ or "",
        PipelineArgs,
        lambda db, s, a: q.pipeline(db, s, detail=True, stage=a.stage),
    ),
    "get_channel_performance": ToolSpec(
        "get_channel_performance",
        ChannelArgs.__doc__ or "",
        ChannelArgs,
        lambda db, s, a: q.channel_performance(db, s, days=int(a.days), detail=True),
    ),
    "get_unit_economics": ToolSpec(
        "get_unit_economics",
        "Declared and derived unit economics: margin, AOV, target CAC, LTV, LTV:CAC, contribution margin, store metrics "
        "(MRR, churn, orders), marketing project budgets vs CAC ceilings, bounty escrow and affiliate payouts.",
        NoArgs,
        lambda db, s, a: q.unit_economics(db, s),
    ),
    "get_messaging_health": ToolSpec(
        "get_messaging_health",
        "Email campaigns (status, sent/open/click), nurture sequences and enrollments, WhatsApp volumes, AI reply share, "
        "failures and unanswered threads.",
        NoArgs,
        lambda db, s, a: q.messaging_health(db, s, detail=True),
    ),
    "get_operational_queue": ToolSpec(
        "get_operational_queue",
        "Operational load: pending approvals, work orders by status, overdue tasks, delivery outcomes, COD failure rate, "
        "low/out-of-stock products, open board action items.",
        NoArgs,
        lambda db, s, a: q.operational_queue(db, s),
    ),
    "get_recent_board_decisions": ToolSpec(
        "get_recent_board_decisions",
        BoardMemoryArgs.__doc__ or "",
        BoardMemoryArgs,
        lambda db, s, a: q.recent_board_decisions(db, s, int(a.limit)),
    ),
}


async def run_tool(name: str, raw_args: str, scope: q.Scope) -> str:
    spec = TOOLS.get(name)  # type: ignore[call-overload]
    if spec is None:
        return json.dumps({"error": f"Unknown tool {name!r}"})
    try:
        args = spec.args.model_validate_json(raw_args or "{}")
    except ValueError as exc:
        return json.dumps({"error": f"Invalid arguments: {exc}"})
    try:
        async with session_scope() as db:
            out = await spec.fn(db, scope, args)
    except Exception as exc:
        return json.dumps({"error": f"Data unavailable: {exc}"})
    text = json.dumps(out, default=str, separators=(",", ":"))
    return (
        text
        if len(text) <= MAX_TOOL_RESULT_CHARS
        else json.dumps({"truncated": True, "data": text[:MAX_TOOL_RESULT_CHARS]})
    )
