"""Deterministic consensus math, veto rules and lead routing."""

from executive_service.domain.consensus import (
    VetoContext,
    Vote,
    compute_consensus,
    effective_weight,
    keyword_relevance,
    rank_lead_executive,
)

NO_VETO = VetoContext(commits_spend=False)


def v(agent, stance, confidence=1.0, relevance=1.0, weight=1.0):
    return Vote(agent_id=agent, stance=stance, confidence=confidence, relevance=relevance, weight=weight)


def test_unanimous_support():
    r = compute_consensus([v("strategy", "support"), v("finance", "support"), v("sales", "support")], NO_VETO)
    assert (r.agreement_pct, r.label, r.voters) == (100, "unanimous", 3)


def test_deterministic():
    votes = [v("strategy", "support", 0.7, 0.9), v("finance", "oppose", 0.8, 1), v("doctor", "conditional", 0.5, 0.4)]
    assert compute_consensus(votes, NO_VETO) == compute_consensus(votes, NO_VETO)


def test_abstentions_do_not_vote():
    r = compute_consensus([v("strategy", "support"), v("operations", "abstain")], NO_VETO)
    assert (r.voters, r.abstain_count, r.agreement_pct) == (1, 1, 100)


def test_no_voters_is_divided():
    r = compute_consensus([v("strategy", "abstain")], NO_VETO)
    assert (r.agreement_pct, r.label) == (0, "divided")


def test_conditional_counts_75():
    r = compute_consensus([v("strategy", "conditional")], NO_VETO)
    assert (r.agreement_pct, r.label) == (75, "majority")


def test_even_split_divided():
    r = compute_consensus([v("strategy", "support"), v("finance", "oppose")], NO_VETO)
    assert (r.agreement_pct, r.label) == (50, "divided")


def test_cfo_veto_only_binds_on_spend():
    votes = [v("strategy", "support"), v("sales", "support"), v("marketing", "support"), v("finance", "oppose")]
    holders = {"finance": "spend", "doctor": "risk"}
    assert compute_consensus(votes, VetoContext(False, frozenset(), holders)).label != "blocked"
    spend = compute_consensus(votes, VetoContext(True, frozenset(), holders))
    assert spend.label == "blocked"
    assert spend.vetoes == ["finance"]


def test_doctor_veto_needs_high_risk_flag():
    votes = [v("strategy", "support"), v("doctor", "oppose")]
    holders = {"doctor": "risk"}
    assert compute_consensus(votes, VetoContext(True, frozenset(), holders)).vetoes == []
    assert compute_consensus(votes, VetoContext(False, frozenset({"doctor"}), holders)).vetoes == ["doctor"]


def test_effective_weight_clamps_bad_input():
    assert effective_weight(1, 1, 1) == 1
    assert effective_weight(1, 0, 0) == 0.25
    assert effective_weight(-5, 99, float("nan")) == 0.5


def test_confident_relevant_voice_outweighs_peripheral():
    r = compute_consensus([v("finance", "support", 1, 1), v("operations", "oppose", 0.2, 0.1)], NO_VETO)
    assert r.agreement_pct > 70


def test_keyword_prior_normalised():
    prior = keyword_relevance(
        "Should we cut ad budget to protect margin and CAC?",
        {"finance": ["budget", "margin", "cac"], "marketing": ["ad", "campaign"], "operations": ["delivery"]},
    )
    assert prior["finance"] == 1
    assert prior["operations"] == 0
    assert 0 < prior["marketing"] < 1


def test_lead_ranking_and_stable_ties():
    ranking = rank_lead_executive([("strategy", 0.5, 0.5), ("finance", 0.9, 0.9)], {"finance": 1, "strategy": 0})
    assert ranking[0].agent_id == "finance"
    tie = rank_lead_executive([("sales", 0, 0), ("doctor", 0, 0)], {})
    assert [t.agent_id for t in tie] == ["doctor", "sales"]
