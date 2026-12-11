"""Deterministic board-consensus math (no randomness — same votes, same result)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from executive_service.domain.schemas import (
    ConsensusBreakdown,
    ConsensusResult,
    ExecutiveId,
    LeadRank,
    Stance,
    clamp01,
)

STANCE_VALUE: dict[str, float] = {"support": 1.0, "conditional": 0.75, "oppose": 0.0, "abstain": 0.0}


@dataclass(frozen=True)
class Vote:
    agent_id: ExecutiveId
    stance: Stance
    confidence: float
    relevance: float
    weight: float = 1.0


@dataclass(frozen=True)
class VetoContext:
    commits_spend: bool
    high_risk_flaggers: frozenset[str] = field(default_factory=frozenset)
    veto_holders: Mapping[str, Literal["spend", "risk"]] = field(default_factory=dict)


def effective_weight(weight: float, relevance: float, confidence: float) -> float:
    base = weight if isinstance(weight, int | float) and weight == weight and weight > 0 else 1.0
    return base * (0.5 + 0.5 * clamp01(relevance)) * (0.5 + 0.5 * clamp01(confidence))


def compute_consensus(votes: Sequence[Vote], veto: VetoContext) -> ConsensusResult:
    breakdown = [
        ConsensusBreakdown(
            agent_id=v.agent_id,
            stance=v.stance,
            effective_weight=0.0
            if v.stance == "abstain"
            else round(effective_weight(v.weight, v.relevance, v.confidence), 4),
        )
        for v in votes
    ]
    voting = [b for b in breakdown if b.stance != "abstain"]
    total = sum(b.effective_weight for b in voting)
    support = sum(b.effective_weight * STANCE_VALUE[b.stance] for b in voting)
    oppose = sum(b.effective_weight for b in voting if b.stance == "oppose")
    pct = round(support / total * 100) if total > 0 else 0

    vetoes: list[ExecutiveId] = []
    for v in votes:
        if v.stance != "oppose":
            continue
        domain = veto.veto_holders.get(v.agent_id)
        if (domain == "spend" and veto.commits_spend) or (domain == "risk" and v.agent_id in veto.high_risk_flaggers):
            vetoes.append(v.agent_id)

    label: Literal["unanimous", "strong", "majority", "divided", "blocked"]
    if vetoes:
        label = "blocked"
    elif not voting:
        label = "divided"
    elif all(b.stance == "support" for b in voting):
        label = "unanimous"
    elif pct >= 80:
        label = "strong"
    elif pct >= 55:
        label = "majority"
    else:
        label = "divided"

    return ConsensusResult(
        agreement_pct=pct,
        label=label,
        support_weight=round(support, 4),
        oppose_weight=round(oppose, 4),
        abstain_count=len(votes) - len(voting),
        voters=len(voting),
        vetoes=vetoes,
        breakdown=breakdown,
    )


def keyword_relevance(topic: str, keywords_by_agent: Mapping[str, Iterable[str]]) -> dict[str, float]:
    """Keyword prior in 0..1, normalised to the best-matching domain."""
    t = topic.lower()
    raw = {agent: sum(1 for k in kws if k in t) for agent, kws in keywords_by_agent.items()}
    top = max(raw.values(), default=0)
    return {agent: (hits / top if top else 0.0) for agent, hits in raw.items()}


def rank_lead_executive(
    positions: Sequence[tuple[ExecutiveId, float, float]],  # (agent_id, relevance, confidence)
    prior: Mapping[str, float],
) -> list[LeadRank]:
    ranked = [
        LeadRank(
            agent_id=agent_id,
            score=round(
                0.6 * clamp01(relevance) * (0.5 + 0.5 * clamp01(confidence)) + 0.4 * clamp01(prior.get(agent_id, 0.0)),
                4,
            ),
        )
        for agent_id, relevance, confidence in positions
    ]
    return sorted(ranked, key=lambda r: (-r.score, r.agent_id))
