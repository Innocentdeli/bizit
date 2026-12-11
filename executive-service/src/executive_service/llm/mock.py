"""Deterministic stand-in for the LLM — ONLY for tests and offline development.

Enabled with EXECUTIVE_AI_MOCK=1 and refused when APP_ENV=production. It
exercises the real pipeline: on tool-enabled calls it performs a genuine tool
call (so evidence tools hit the database), then returns schema-valid output.
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from typing import Any, TypeVar

from pydantic import BaseModel

from executive_service.data.queries import Scope
from executive_service.data.tools import run_tool
from executive_service.domain.agents import ToolName
from executive_service.domain.schemas import (
    ChairResolution,
    CmoPlan,
    ExecutivePosition,
    ExecutiveRebuttal,
    GrowthLoopCopy,
    PlanReview,
)
from executive_service.llm.client import LLMResult, OnTool

T = TypeVar("T", bound=BaseModel)

_AGENT_BY_TITLE = [
    ("Chief Strategy Officer", "strategy"),
    ("Chief Financial Officer", "finance"),
    ("Chief Revenue Officer", "sales"),
    ("Chief Marketing Officer", "marketing"),
    ("Chief Operating Officer", "operations"),
    ("AI Systems Doctor", "doctor"),
]
_STANCE = {"finance": "conditional", "doctor": "conditional"}
_SAFE_TOOLS: tuple[ToolName, ...] = ("get_unit_economics", "get_operational_queue", "get_messaging_health")
SEQUENCE_NAME = "Mock WhatsApp Conversion Follow-up"


def _actions() -> list[dict[str, Any]]:
    def act(owner: str, type_: str, title: str, cost: float, payload: Any) -> dict[str, Any]:
        return {
            "ownerAgentId": owner,
            "type": type_,
            "title": title,
            "rationale": "[mock] Grounded in the briefing.",
            "priority": "high",
            "kpi": "Win rate",
            "target": "+5pp in 30 days",
            "dueInDays": 3,
            "estimatedCost": cost,
            "payloadJson": payload if isinstance(payload, str) else json.dumps(payload),
        }

    return [
        act(
            "marketing",
            "create_sequence_draft",
            "Draft WhatsApp follow-up",
            0,
            {
                "name": SEQUENCE_NAME,
                "description": None,
                "channel": "whatsapp",
                "steps": [
                    {
                        "channel": "whatsapp",
                        "delayDays": 0,
                        "delayHours": 0,
                        "subject": None,
                        "body": "Hi {{first_name}}, still keen? Reply YES.",
                    },
                    {
                        "channel": "whatsapp",
                        "delayDays": 2,
                        "delayHours": 0,
                        "subject": None,
                        "body": "Hi {{first_name}}, free delivery ends Friday.",
                    },
                ],
            },
        ),
        act(
            "sales",
            "enroll_leads_in_sequence",
            "Enroll open leads in follow-up",
            0,
            {
                "sequenceId": None,
                "sequenceName": SEQUENCE_NAME,
                "stages": ["Contacted", "Discovery"],
                "maxLeads": 50,
            },
        ),
        act(
            "sales",
            "create_follow_up_tasks",
            "Create tasks for stale proposals",
            0,
            {
                "stages": ["Proposal", "Negotiation"],
                "staleDays": 7,
                "title": "Call to close proposal",
                "description": None,
                "dueInDays": 2,
                "maxTasks": 10,
            },
        ),
        act(
            "finance",
            "create_marketing_project",
            "Open capped search test",
            189000,
            {
                "title": "Search Reallocation Test",
                "objectiveType": "customer_acquisition",
                "targetRevenue": 0,
                "targetCount": 40,
                "targetUnit": "customers",
                "budgetTotal": 189000,
                "budgetCurrency": "NGN",
                "cacCeiling": 6000,
                "deadlineInDays": 30,
                "channelPlan": [{"channel": "Google Search", "allocationPct": 60, "rationale": "Highest ROAS"}],
            },
        ),
        act(
            "strategy",
            "create_internal_memo",
            "Brief the team",
            0,
            {
                "title": "Board decision",
                "content": "The board approved a capped reallocation toward search.",
                "category": "Executive",
                "priority": "High",
                "targetAudience": "All Team",
            },
        ),
        act("doctor", "create_internal_memo", "Malformed payload (should become advisory)", 0, "{not json"),
    ]


def _metrics() -> list[dict[str, Any]]:
    return [
        {
            "metricKey": "win_rate_pct",
            "metric": "Win rate",
            "direction": "increase",
            "baseline": "from data",
            "baselineValue": 40.0,
            "target": "+5pp in 30 days",
            "targetValue": 45.0,
            "reviewInDays": 30,
        },
        {
            "metricKey": "custom",
            "metric": "Brand sentiment",
            "direction": "increase",
            "baseline": "not tracked",
            "baselineValue": None,
            "target": "Positive",
            "targetValue": None,
            "reviewInDays": 30,
        },
    ]


def _fixture(schema: type[BaseModel], agent: str) -> dict[str, Any]:
    if schema is ExecutivePosition:
        return {
            "stance": _STANCE.get(agent, "support"),
            "headline": f"[mock:{agent}] Reallocate toward measurable search, capped and reviewed weekly.",
            "analysis": f"[mock] {agent} analysis grounded in the briefing pack.",
            "evidence": [
                {
                    "metric": "Win rate",
                    "value": "39.3%",
                    "source": "briefing.pipeline",
                    "interpretation": "Healthy close rate.",
                }
            ],
            "risks": [{"risk": "Unconsented outreach", "severity": "medium", "mitigation": "Opted-in only."}]
            if agent == "doctor"
            else [],
            "recommendations": ["Shift budget in two tranches"],
            "conditions": ["Blended CAC under target"] if agent == "finance" else [],
            "questionsForBoard": [],
            "confidence": 0.8,
            "relevance": 0.95 if agent in ("finance", "marketing") else 0.6,
        }
    if schema is ExecutiveRebuttal:
        return {
            "finalStance": _STANCE.get(agent, "support"),
            "stanceChanged": False,
            "changeReason": "[mock] Evidence holds.",
            "responses": [
                {
                    "toAgentId": "marketing" if agent == "finance" else "finance",
                    "point": "[mock] Agreed.",
                    "agreement": "agree",
                }
            ],
            "updatedRecommendation": "[mock] Proceed with weekly review.",
            "confidence": 0.8,
        }
    if schema is ChairResolution:
        return {
            "decision": "approve_with_conditions",
            "resolution": "[mock] Reallocate 40% of creator budget to search under a CAC ceiling.",
            "rationale": "[mock] Search outperforms.",
            "dissent": [{"agentId": "finance", "summary": "Requires CAC under target."}],
            "conditions": ["Pause if CAC exceeds target for 7 days"],
            "risks": [{"risk": "Attribution noise", "severity": "low", "mitigation": "First-party pixel"}],
            "successMetrics": _metrics(),
            "actions": _actions(),
            "reviewInDays": 30,
        }
    if schema is CmoPlan:
        return {
            "diagnosis": "[mock] Conversion is the binding constraint.",
            "northStarMetric": "Lead-to-customer conversion",
            "opportunities": [{"title": "Follow-up automation", "evidence": "Stale leads", "expectedImpact": "+5pp"}],
            "actions": _actions()[:3],
            "successMetrics": _metrics()[:1],
            "noActionReason": "",
        }
    if schema is PlanReview:
        return {
            "verdict": "approve_with_changes" if agent == "doctor" else "approve",
            "summary": "[mock] Limit outreach to opted-in contacts." if agent == "doctor" else "[mock] No spend.",
            "concerns": [],
            "flaggedActionIndexes": [1] if agent == "doctor" else [],
        }
    if schema is GrowthLoopCopy:
        return {
            "emailSubject": "[mock] subject",
            "emailBody": "[mock] {{first_name}}",
            "whatsappBody": "[mock] wa",
            "whatsappFollowUp": "[mock] f",
        }
    raise ValueError(f"No mock fixture for {schema.__name__}")


class MockLLM:
    async def structured(
        self,
        *,
        model: str,
        system: str,
        prompt: str,
        schema: type[T],
        context: str | None = None,
        temperature: float | None = None,
        tools: Sequence[ToolName] = (),
        scope: Scope | None = None,
        on_tool: OnTool | None = None,
        max_tool_steps: int | None = None,
    ) -> LLMResult[T]:
        started = time.monotonic()
        calls = 0
        tool = next((t for t in tools if t in _SAFE_TOOLS), None)
        if tool and scope is not None:
            if on_tool:
                on_tool(tool)
            json.loads(await run_tool(tool, "{}", scope))  # real DB round-trip
            calls = 1
        agent = next((a for title, a in _AGENT_BY_TITLE if title in system), "strategy")
        output = schema.model_validate(_fixture(schema, agent))
        # Mirror provider prefix caching: calls sharing a session context report cached input tokens.
        cached = 1000 if context else 0
        return LLMResult(output, f"mock:{model}", 1200, 350, calls, int((time.monotonic() - started) * 1000), cached)
