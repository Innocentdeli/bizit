"""The BusinessSnapshot: the shared, factual briefing pack every executive receives.

Persisted with each session so any decision can be audited against exactly
what the board knew. Probes run concurrently, each in its own DB session, so
one failing source degrades to a declared data gap instead of failing the run.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from sqlalchemy.ext.asyncio import AsyncSession

from executive_service.data import queries as q
from executive_service.db.session import session_scope
from executive_service.ids import utcnow
from executive_service.logging_setup import get_logger

log = get_logger(__name__)
T = TypeVar("T")


@dataclass
class BusinessSnapshot:
    generated_at: str
    currency: str | None
    profile: dict[str, Any] | None
    pipeline: dict[str, Any] | None
    channels: dict[str, Any] | None
    economics: dict[str, Any] | None
    messaging: dict[str, Any] | None
    operations: dict[str, Any] | None
    board_memory: list[dict[str, Any]] | None
    data_sources: list[str] = field(default_factory=list)
    data_gaps: list[str] = field(default_factory=list)

    @property
    def business_name(self) -> str:
        return str((self.profile or {}).get("businessName") or "the business")

    def metric_values(self) -> dict[str, float | None]:
        from executive_service.domain.metrics import METRICS, value_from_snapshot

        sections = {
            "pipeline": self.pipeline,
            "channels": self.channels,
            "economics": self.economics,
            "operations": self.operations,
            "messaging": self.messaging,
        }
        return {k: value_from_snapshot(sections, k) for k in METRICS}

    def to_json(self) -> dict[str, Any]:
        return {
            "generatedAt": self.generated_at,
            "currency": self.currency,
            "profile": self.profile,
            "pipeline": self.pipeline,
            "channels": self.channels,
            "economics": self.economics,
            "messaging": self.messaging,
            "operations": self.operations,
            "boardMemory": self.board_memory,
            "dataSources": self.data_sources,
            "dataGaps": self.data_gaps,
        }

    def for_prompt(self) -> str:
        """Compact serialisation: drops null/empty values to save tokens."""

        def prune(v: Any) -> Any:
            if isinstance(v, dict):
                return {k: prune(x) for k, x in v.items() if x is not None and x != [] and x != {}}
            if isinstance(v, list):
                return [prune(x) for x in v]
            return v

        return json.dumps(
            prune(
                {
                    "currency": self.currency or "unknown — do not assume a currency; quote raw numbers",
                    "profile": self.profile,
                    "pipeline": self.pipeline,
                    "channels": self.channels,
                    "economics": self.economics,
                    "messaging": self.messaging,
                    "operations": self.operations,
                    "recentBoardDecisions": self.board_memory,
                    "dataGaps": self.data_gaps,
                }
            ),
            separators=(",", ":"),
            default=str,
        )


async def _probe(label: str, fn: Callable[[AsyncSession], Awaitable[T]], gaps: list[str]) -> T | None:
    try:
        async with session_scope() as db:
            return await fn(db)
    except Exception as exc:  # fault isolation is the point
        log.error("data probe failed", extra={"evt": "executive.data_probe_failed", "probe": label, "error": str(exc)})
        gaps.append(f"{label}: data source unavailable")
        return None


async def build_snapshot(scope: q.Scope) -> BusinessSnapshot:
    gaps: list[str] = []
    # Individually-typed tasks (asyncio.gather's typing stops at 6 positional awaitables).
    t_profile = asyncio.create_task(_probe("Business profile", lambda db: q.business_profile(db, scope), gaps))
    t_pipeline = asyncio.create_task(_probe("CRM pipeline", lambda db: q.pipeline(db, scope), gaps))
    t_channels = asyncio.create_task(
        _probe("Channel performance", lambda db: q.channel_performance(db, scope, days=30), gaps)
    )
    t_economics = asyncio.create_task(_probe("Unit economics", lambda db: q.unit_economics(db, scope), gaps))
    t_messaging = asyncio.create_task(_probe("Messaging", lambda db: q.messaging_health(db, scope), gaps))
    t_operations = asyncio.create_task(_probe("Operations", lambda db: q.operational_queue(db, scope), gaps))
    t_memory = asyncio.create_task(_probe("Board memory", lambda db: q.recent_board_decisions(db, scope, 3), gaps))
    t_currency = asyncio.create_task(_probe("Currency", lambda db: q.currency_hint(db, scope.user_id), gaps))
    await asyncio.gather(
        t_profile, t_pipeline, t_channels, t_economics, t_messaging, t_operations, t_memory, t_currency
    )
    profile, pipeline, channels, economics = (
        t_profile.result(),
        t_pipeline.result(),
        t_channels.result(),
        t_economics.result(),
    )
    messaging, operations, memory, currency = (
        t_messaging.result(),
        t_operations.result(),
        t_memory.result(),
        t_currency.result(),
    )

    sources: list[str] = []
    if pipeline and pipeline["totalLeads"] > 0:
        sources.append(f"CRM ({pipeline['totalLeads']} leads)")
    else:
        gaps.append("CRM pipeline is empty — no lead or deal history to reason from.")
    if channels and channels["paidMedia"]["campaigns"] > 0:
        sources.append(f"Paid campaigns ({channels['paidMedia']['campaigns']})")
    else:
        gaps.append("No paid-media campaigns or spend recorded — channel ROAS/CPA are unknown.")
    if channels and channels["attribution"]["conversions"] > 0:
        sources.append(f"First-party attribution ({channels['attribution']['conversions']} conversions/30d)")
    else:
        gaps.append("No attributed conversions in the last 30 days — revenue cannot be tied to channels.")
    if economics and economics["declared"]:
        sources.append("Declared unit economics")
    else:
        gaps.append("Unit economics (margin, AOV, target CAC, LTV) have not been configured.")
    if economics and economics["stores"]:
        sources.append("Store connections (" + ", ".join(s["platform"] for s in economics["stores"]) + ")")
    else:
        gaps.append("No store/payment platform connected — orders, MRR and AOV are unverified.")
    if messaging and messaging["whatsapp"]["connected"]:
        sources.append("WhatsApp inbox")
    if messaging and messaging["sequences"]["total"] > 0:
        sources.append(f"Sequences ({messaging['sequences']['total']})")
    if profile and profile.get("selfReportedMetrics"):
        sources.append("Self-reported Growth DNA metrics (unverified)")

    return BusinessSnapshot(
        generated_at=utcnow().isoformat() + "Z",
        currency=currency,
        profile=profile,
        pipeline=pipeline,
        channels=channels,
        economics=economics,
        messaging=messaging,
        operations=operations,
        board_memory=memory,
        data_sources=sources,
        data_gaps=gaps,
    )
