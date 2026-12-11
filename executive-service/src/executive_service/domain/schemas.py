"""Typed contracts.

1. LLM output models — used as OpenAI strict structured-output schemas. Every
   field is required (nullable where optional) and numeric bounds are NOT in
   the schema; values are clamped by the sanitizers below.
2. Stream events — the NDJSON wire contract consumed by the Next.js UI
   (mirrored in dima/src/lib/executive/types.ts).

All models serialise to camelCase so the wire format matches the TypeScript side.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from executive_service.domain.metric_keys import Direction, MetricKey

ExecutiveId = Literal["strategy", "finance", "sales", "marketing", "operations", "doctor"]
BoardMemberId = Literal["strategy", "finance", "sales", "marketing", "operations", "doctor", "chair"]
Stance = Literal["support", "conditional", "oppose", "abstain"]
Severity = Literal["low", "medium", "high"]
Priority = Literal["critical", "high", "medium", "low"]

EXECUTIVE_IDS: tuple[ExecutiveId, ...] = ("strategy", "finance", "sales", "marketing", "operations", "doctor")


class CamelModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, json_schema_serialization_defaults_required=True
    )

    def wire(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True, mode="json")


# ─── LLM outputs ─────────────────────────────────────────────────────────────


class EvidencePoint(CamelModel):
    metric: str = Field(description="Metric name, e.g. 'Win rate' or 'Meta Ads ROAS (30d)'")
    value: str = Field(description="The value exactly as found in the data, or 'not tracked'")
    source: str = Field(description="Where it came from: briefing section or tool name")
    interpretation: str = Field(description="One sentence on what it means for this decision")


class Risk(CamelModel):
    risk: str
    severity: Severity
    mitigation: str


class ExecutivePosition(CamelModel):
    """An executive's independent round-1 position."""

    stance: Stance = Field(
        description="support = endorse as framed; conditional = endorse only if conditions are met; "
        "oppose = recommend against; abstain = outside your domain or insufficient data"
    )
    headline: str = Field(description="Your position in one sentence (max ~20 words)")
    analysis: str = Field(description="Your reasoning from your domain lens, citing numbers (max ~120 words)")
    evidence: list[EvidencePoint] = Field(description="2-5 data points you relied on")
    risks: list[Risk] = Field(description="0-4 risks from your domain")
    recommendations: list[str] = Field(description="1-4 concrete, specific recommendations")
    conditions: list[str] = Field(description="Conditions that must hold for your support (empty if none)")
    questions_for_board: list[str] = Field(description="0-2 pointed questions for other executives")
    confidence: float = Field(description="0.0-1.0 confidence in your stance given data quality")
    relevance: float = Field(description="0.0-1.0 how central this topic is to your domain")


class RebuttalResponse(CamelModel):
    to_agent_id: ExecutiveId
    point: str = Field(description="Your direct response to their argument")
    agreement: Literal["agree", "partially_agree", "disagree"]


class ExecutiveRebuttal(CamelModel):
    """Round-2 cross-examination."""

    final_stance: Stance
    stance_changed: bool
    change_reason: str = Field(description="Why your stance changed or held, referencing other executives' arguments")
    responses: list[RebuttalResponse] = Field(description="1-3 responses to the most consequential points")
    updated_recommendation: str = Field(description="Your single most important recommendation after debate")
    confidence: float = Field(description="0.0-1.0")


class ProposedAction(CamelModel):
    owner_agent_id: ExecutiveId
    # Internal machine fields: blanked in merchant-facing copies, and then omitted from serialisation entirely.
    type: str = Field(description="An action type from the ACTION CATALOG, or 'advisory'", exclude_if=lambda v: v == "")
    title: str = Field(description="Imperative, specific title (max ~12 words)")
    rationale: str = Field(description="Why this action, tied to the evidence (max ~50 words)")
    priority: Priority
    kpi: str = Field(description="The metric this action moves")
    target: str = Field(description="Target value and timeframe for that metric")
    due_in_days: int
    estimated_cost: float = Field(description="Money committed by this action in the business currency (0 if none)")
    payload_json: str = Field(
        description="JSON-encoded payload matching the catalog contract for this type; '{}' for advisory",
        exclude_if=lambda v: v == "",
    )


class Dissent(CamelModel):
    agent_id: ExecutiveId
    summary: str


class SuccessMetric(CamelModel):
    metric_key: MetricKey = Field(description="A measurable metric key from the METRICS list, or 'custom'")
    metric: str = Field(description="Human-readable metric name")
    direction: Direction = Field(description="Which way is better")
    baseline: str = Field(description="Current value as text, from the data, or 'not tracked'")
    baseline_value: float | None = Field(description="Current numeric value from the METRICS list, or null")
    target: str = Field(description="Target as text, with timeframe")
    target_value: float | None = Field(description="Numeric target in the same unit as the metric, or null")
    review_in_days: int


class ChairResolution(CamelModel):
    """The board's binding resolution."""

    decision: Literal["approve", "approve_with_conditions", "defer", "reject"]
    resolution: str = Field(description="The board's mandate in 1-2 decisive sentences")
    rationale: str = Field(description="Why — weighing the executives' arguments (max ~120 words)")
    dissent: list[Dissent] = Field(description="Faithful record of opposing/conditional views")
    conditions: list[str] = Field(description="Binding conditions / guardrails / kill-criteria")
    risks: list[Risk]
    success_metrics: list[SuccessMetric] = Field(description="1-4 metrics with baseline from the data and target")
    actions: list[ProposedAction] = Field(description="2-6 actions, ordered by execution sequence")
    review_in_days: int


class Opportunity(CamelModel):
    title: str
    evidence: str
    expected_impact: str


class CmoPlan(CamelModel):
    """The CMO's growth-cycle plan."""

    diagnosis: str = Field(description="The single biggest growth constraint right now, with numbers (max ~80 words)")
    north_star_metric: str = Field(description="The metric this cycle optimises, with current value")
    opportunities: list[Opportunity] = Field(description="1-3 ranked opportunities")
    actions: list[ProposedAction] = Field(description="Actions for this cycle, ordered by execution sequence")
    success_metrics: list[SuccessMetric] = Field(description="1-3 measurable metrics this cycle should move")
    no_action_reason: str = Field(description="If you propose no actions, explain why; otherwise empty string")


class PlanReview(CamelModel):
    """A reviewer's verdict on the CMO plan."""

    verdict: Literal["approve", "approve_with_changes", "block"]
    summary: str = Field(description="One or two sentences")
    concerns: list[Risk]
    flagged_action_indexes: list[int] = Field(
        description="Zero-based indexes of actions that must NOT run without human approval"
    )


class GrowthLoopCopy(CamelModel):
    email_subject: str
    email_body: str
    whatsapp_body: str
    whatsapp_follow_up: str


# ─── Sanitizers: bound every model-controlled value before it is stored/used ─


def _t(s: str, n: int) -> str:
    s = s.strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def clamp01(v: float) -> float:
    """Pure clamp to [0, 1]; NaN/non-numeric -> 0."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 0.0
    if x != x:  # NaN
        return 0.0
    return min(1.0, max(0.0, x))


def to_fraction(v: float) -> float:
    """LLM boundary: accepts a 0-1 fraction or a 0-100 percentage and returns a clamped fraction."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 0.0
    if 1 < x <= 100:  # model answered in percent
        x /= 100
    return clamp01(x)


def _ci(v: float, lo: int, hi: int) -> int:
    try:
        return min(hi, max(lo, round(float(v))))
    except (TypeError, ValueError):
        return lo


def sanitize_position(p: ExecutivePosition) -> ExecutivePosition:
    return ExecutivePosition(
        stance=p.stance,
        headline=_t(p.headline, 240),
        analysis=_t(p.analysis, 1600),
        evidence=[
            EvidencePoint(
                metric=_t(e.metric, 120),
                value=_t(e.value, 120),
                source=_t(e.source, 80),
                interpretation=_t(e.interpretation, 300),
            )
            for e in p.evidence[:6]
        ],
        risks=[Risk(risk=_t(r.risk, 300), severity=r.severity, mitigation=_t(r.mitigation, 300)) for r in p.risks[:5]],
        recommendations=[_t(r, 400) for r in p.recommendations[:5]],
        conditions=[_t(c, 300) for c in p.conditions[:5]],
        questions_for_board=[_t(q, 300) for q in p.questions_for_board[:3]],
        confidence=to_fraction(p.confidence),
        relevance=to_fraction(p.relevance),
    )


def sanitize_rebuttal(r: ExecutiveRebuttal, self_id: str) -> ExecutiveRebuttal:
    return ExecutiveRebuttal(
        final_stance=r.final_stance,
        stance_changed=bool(r.stance_changed),
        change_reason=_t(r.change_reason, 600),
        responses=[
            RebuttalResponse(to_agent_id=x.to_agent_id, point=_t(x.point, 500), agreement=x.agreement)
            for x in r.responses
            if x.to_agent_id != self_id
        ][:4],
        updated_recommendation=_t(r.updated_recommendation, 500),
        confidence=to_fraction(r.confidence),
    )


def sanitize_actions(actions: list[ProposedAction], limit: int) -> list[ProposedAction]:
    out: list[ProposedAction] = []
    for a in actions[:limit]:
        cost = a.estimated_cost if isinstance(a.estimated_cost, int | float) and a.estimated_cost > 0 else 0.0
        out.append(
            ProposedAction(
                owner_agent_id=a.owner_agent_id,
                type=_t(a.type, 60),
                title=_t(a.title, 160),
                rationale=_t(a.rationale, 800),
                priority=a.priority,
                kpi=_t(a.kpi, 160),
                target=_t(a.target, 200),
                due_in_days=_ci(a.due_in_days, 0, 365),
                estimated_cost=float(cost) if cost == cost else 0.0,
                payload_json=a.payload_json if len(a.payload_json) <= 20_000 else "{}",
            )
        )
    return out


def _finite(v: float | None) -> float | None:
    try:
        return float(v) if v is not None and float(v) == float(v) and abs(float(v)) != float("inf") else None
    except (TypeError, ValueError):
        return None


def sanitize_metrics(metrics: list[SuccessMetric], limit: int) -> list[SuccessMetric]:
    return [
        SuccessMetric(
            metric_key=m.metric_key,
            metric=_t(m.metric, 120),
            direction=m.direction,
            baseline=_t(m.baseline, 80),
            baseline_value=_finite(m.baseline_value),
            target=_t(m.target, 120),
            target_value=_finite(m.target_value),
            review_in_days=_ci(m.review_in_days, 1, 365),
        )
        for m in metrics[:limit]
    ]


def sanitize_resolution(r: ChairResolution) -> ChairResolution:
    return ChairResolution(
        decision=r.decision,
        resolution=_t(r.resolution, 800),
        rationale=_t(r.rationale, 1600),
        dissent=[Dissent(agent_id=d.agent_id, summary=_t(d.summary, 400)) for d in r.dissent[:6]],
        conditions=[_t(c, 300) for c in r.conditions[:6]],
        risks=[Risk(risk=_t(x.risk, 300), severity=x.severity, mitigation=_t(x.mitigation, 300)) for x in r.risks[:6]],
        success_metrics=sanitize_metrics(r.success_metrics, 5),
        actions=sanitize_actions(r.actions, 6),
        review_in_days=_ci(r.review_in_days, 1, 365),
    )


# ─── Consensus + action views ────────────────────────────────────────────────


class ConsensusBreakdown(CamelModel):
    agent_id: ExecutiveId
    stance: Stance
    effective_weight: float


class ConsensusResult(CamelModel):
    agreement_pct: int
    label: Literal["unanimous", "strong", "majority", "divided", "blocked"]
    support_weight: float
    oppose_weight: float
    abstain_count: int
    voters: int
    vetoes: list[ExecutiveId]
    breakdown: list[ConsensusBreakdown]


class ActionItemView(CamelModel):
    id: str
    session_id: str
    owner_agent_id: str
    type: str
    title: str
    rationale: str
    priority: str
    kpi: str | None
    estimated_cost: float
    risk_level: str
    status: str
    requires_approval: bool
    policy_reason: str | None
    due_at: str | None
    created_at: str
    result: Any = None
    error: str | None


class OutcomeReviewView(CamelModel):
    id: str
    session_id: str
    metric_key: str
    metric_label: str
    direction: str
    baseline_value: float | None
    target_value: float | None
    observed_value: float | None
    review_at: str
    status: str
    evaluated_at: str | None
    note: str | None


# ─── Stream events (NDJSON) ──────────────────────────────────────────────────


class AgentRef(CamelModel):
    id: ExecutiveId
    title: str


class LeadRank(CamelModel):
    agent_id: ExecutiveId
    score: float


class Usage(CamelModel):
    input_tokens: int
    output_tokens: int


class SessionStarted(CamelModel):
    type: Literal["session_started"] = "session_started"
    session_id: str
    topic: str
    agents: list[AgentRef]


class SnapshotReady(CamelModel):
    type: Literal["snapshot_ready"] = "snapshot_ready"
    data_sources: list[str]
    data_gaps: list[str]


class AgentThinking(CamelModel):
    type: Literal["agent_thinking"] = "agent_thinking"
    agent_id: BoardMemberId
    round: int


class AgentTool(CamelModel):
    type: Literal["agent_tool"] = "agent_tool"
    agent_id: BoardMemberId
    tool: str


class AgentPositionEvent(CamelModel):
    type: Literal["agent_position"] = "agent_position"
    agent_id: ExecutiveId
    round: Literal[1] = 1
    position: ExecutivePosition
    degraded: bool = False


class AgentRebuttalEvent(CamelModel):
    type: Literal["agent_rebuttal"] = "agent_rebuttal"
    agent_id: ExecutiveId
    round: Literal[2] = 2
    rebuttal: ExecutiveRebuttal


class AgentFailed(CamelModel):
    type: Literal["agent_failed"] = "agent_failed"
    agent_id: BoardMemberId
    round: int
    error: str


class LeadSelected(CamelModel):
    type: Literal["lead_selected"] = "lead_selected"
    agent_id: ExecutiveId
    ranking: list[LeadRank]


class ConsensusEvent(CamelModel):
    type: Literal["consensus"] = "consensus"
    consensus: ConsensusResult


class ResolutionEvent(CamelModel):
    type: Literal["resolution"] = "resolution"
    resolution: ChairResolution
    requires_approval: bool


class ActionsCreated(CamelModel):
    type: Literal["actions_created"] = "actions_created"
    actions: list[ActionItemView]


class SessionCompleted(CamelModel):
    type: Literal["session_completed"] = "session_completed"
    session_id: str
    duration_ms: int
    credits_charged: int


class SessionFailed(CamelModel):
    type: Literal["session_failed"] = "session_failed"
    session_id: str | None
    error: str
    code: str


BoardEvent = (
    SessionStarted
    | SnapshotReady
    | AgentThinking
    | AgentTool
    | AgentPositionEvent
    | AgentRebuttalEvent
    | AgentFailed
    | LeadSelected
    | ConsensusEvent
    | ResolutionEvent
    | ActionsCreated
    | SessionCompleted
    | SessionFailed
)
