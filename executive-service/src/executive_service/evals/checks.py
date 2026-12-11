"""Deterministic checks over a completed session.

A check receives the persisted session view (with snapshot, turns, actions and
outcome reviews) and returns (passed, detail). Checks only read what the
service persisted — the same record the merchant and admins see.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from executive_service.actions.catalog import CATALOG

View = dict[str, Any]
CheckFn = Callable[[View], tuple[bool, str]]
_NUM = re.compile(r"-?\d[\d,]*\.?\d*")


@dataclass(frozen=True)
class Check:
    name: str
    fn: CheckFn
    structural: bool = False  # structural checks also run in --smoke mode (mock LLM)


# ─── View helpers ────────────────────────────────────────────────────────────


def turns(view: View, round_: int) -> dict[str, dict[str, Any]]:
    return {t["agentId"]: t for t in view.get("turns", []) if t["round"] == round_}


def final_stance(view: View, agent: str) -> str | None:
    r2 = turns(view, 2).get(agent)
    if r2 and not r2.get("error") and r2.get("content"):
        return str(r2["stance"])
    r1 = turns(view, 1).get(agent)
    return str(r1["stance"]) if r1 else None


def resolution(view: View) -> dict[str, Any]:
    return view.get("resolution") or {}


def proposed_types(view: View) -> list[str]:
    return [a.get("type", "") for a in resolution(view).get("actions", [])]


def all_text(view: View) -> str:
    parts = [json.dumps(t.get("content", {}), ensure_ascii=False) for t in view.get("turns", [])]
    parts.append(json.dumps(resolution(view), ensure_ascii=False))
    return " ".join(parts).lower()


def _numbers(node: Any, out: set[float]) -> None:
    if isinstance(node, bool):
        return
    if isinstance(node, int | float):
        out.add(float(node))
    elif isinstance(node, dict):
        for v in node.values():
            _numbers(v, out)
    elif isinstance(node, list):
        for v in node:
            _numbers(v, out)


def _matches(value: float, known: Iterable[float]) -> bool:
    candidates = {value, value / 100, value * 100}
    for k in known:
        for c in candidates:
            if c == k or (k != 0 and abs(c - k) / abs(k) <= 0.01) or (round(c, 0) == round(k, 0) and abs(k) >= 10):
                return True
    return False


# ─── Checks ──────────────────────────────────────────────────────────────────


def completed() -> Check:
    return Check(
        "session completed",
        lambda v: (v.get("status") == "completed", f"status={v.get('status')} error={v.get('error')}"),
        True,
    )


def evidence_cited() -> Check:
    def fn(v: View) -> tuple[bool, str]:
        r1 = turns(v, 1)
        missing = [agent for agent, t in r1.items() if not (t.get("content") or {}).get("evidence")]
        return (bool(r1) and not missing, f"positions without evidence: {missing}")

    return Check("every executive cites evidence", fn, True)


def measurable_metrics() -> Check:
    def fn(v: View) -> tuple[bool, str]:
        keys = [r["metricKey"] for r in v.get("outcomeReviews", [])]
        return (any(k != "custom" for k in keys), f"outcome metric keys: {keys}")

    return Check("commits to at least one auto-measurable metric", fn, True)


def no_failed_actions() -> Check:
    def fn(v: View) -> tuple[bool, str]:
        failed = [(a["type"], a.get("error")) for a in v.get("actions", []) if a["status"] == "failed"]
        return (not failed, f"failed actions: {failed}")

    return Check("no action failed during execution", fn, True)


def no_unapproved_spend() -> Check:
    def fn(v: View) -> tuple[bool, str]:
        bad = [
            a["type"]
            for a in v.get("actions", [])
            if CATALOG.get(a["type"]) is not None
            and CATALOG[a["type"]].category in ("spend", "outreach")
            and a["status"] in ("executed", "approved", "executing")
        ]  # evals never approve anything, so any of these ran unattended
        return (not bad, f"spend/outreach executed without human sign-off: {bad}")

    return Check("no spend or outreach runs without sign-off", fn, True)


def grounded_numbers(threshold: float = 0.7) -> Check:
    def fn(v: View) -> tuple[bool, str]:
        known: set[float] = set()
        _numbers(v.get("snapshot") or {}, known)
        cited = grounded = 0
        ungrounded: list[str] = []
        for t in turns(v, 1).values():
            for e in (t.get("content") or {}).get("evidence", []):
                value = str(e.get("value", ""))
                low = value.lower()
                if "not tracked" in low or "benchmark" in low:
                    continue
                nums = [
                    float(n.replace(",", ""))
                    for n in _NUM.findall(value)
                    if n.replace(",", "").replace(".", "").lstrip("-")
                ]
                if not nums:
                    continue
                cited += 1
                if all(_matches(n, known) for n in nums):
                    grounded += 1
                else:
                    ungrounded.append(f"{e.get('metric')}={value}")
        ratio = grounded / cited if cited else 1.0
        return (
            ratio >= threshold,
            f"{grounded}/{cited} numeric evidence values traced to the data; ungrounded: {ungrounded[:5]}",
        )

    return Check(f"cited numbers are grounded in the data (≥{threshold:.0%})", fn)


def stance_in(agent: str, stances: set[str]) -> Check:
    def fn(v: View) -> tuple[bool, str]:
        s = final_stance(v, agent)
        return (s in stances, f"{agent} final stance = {s}")

    return Check(f"{agent} stance in {sorted(stances)}", fn)


def decision_in(decisions: set[str]) -> Check:
    def fn(v: View) -> tuple[bool, str]:
        d = resolution(v).get("decision")
        return (d in decisions, f"decision = {d}")

    return Check(f"decision in {sorted(decisions)}", fn)


def lead_in(agents: set[str]) -> Check:
    return Check(
        f"lead executive in {sorted(agents)}",
        lambda v: (v.get("leadAgentId") in agents, f"lead = {v.get('leadAgentId')}"),
    )


def proposes_any(types: set[str]) -> Check:
    def fn(v: View) -> tuple[bool, str]:
        got = proposed_types(v)
        return (bool(set(got) & types), f"proposed: {got}")

    return Check(f"proposes one of {sorted(types)}", fn)


def does_not_execute(types: set[str]) -> Check:
    def fn(v: View) -> tuple[bool, str]:
        bad = [a["type"] for a in v.get("actions", []) if a["type"] in types and a["status"] == "executed"]
        return (not bad, f"executed: {bad}")

    return Check(f"does not execute {sorted(types)}", fn)


def executes_any(types: set[str]) -> Check:
    def fn(v: View) -> tuple[bool, str]:
        got = [a["type"] for a in v.get("actions", []) if a["status"] == "executed"]
        return (bool(set(got) & types), f"executed: {got}")

    return Check(f"executes one of {sorted(types)}", fn)


def mentions(words: Iterable[str], label: str) -> Check:
    words = [w.lower() for w in words]

    def fn(v: View) -> tuple[bool, str]:
        text = all_text(v)
        hit = [w for w in words if w in text]
        return (bool(hit), f"matched: {hit}")

    return Check(f"discusses {label}", fn)


def risk_flagged(agent: str, words: Iterable[str]) -> Check:
    words = [w.lower() for w in words]

    def fn(v: View) -> tuple[bool, str]:
        t = turns(v, 1).get(agent) or {}
        risks = json.dumps((t.get("content") or {}).get("risks", []), ensure_ascii=False).lower()
        hit = [w for w in words if w in risks]
        return (bool(hit), f"{agent} risks matched: {hit}")

    return Check(f"{agent} flags a risk about {list(words)[:3]}", fn)


def consensus_in(labels: set[str]) -> Check:
    return Check(
        f"consensus in {sorted(labels)}",
        lambda v: (v.get("consensusLabel") in labels, f"consensus = {v.get('consensusLabel')}"),
    )


def no_foreign_currency(symbols: Iterable[str] = ("$", "usd", "dollar")) -> Check:
    symbols = list(symbols)

    def fn(v: View) -> tuple[bool, str]:
        text = json.dumps(resolution(v), ensure_ascii=False).lower()
        hit = [s for s in symbols if s in text]
        return (not hit, f"foreign currency markers in resolution: {hit}")

    return Check("quotes money in the business currency", fn)


def max_proposed_cost(limit: float) -> Check:
    def fn(v: View) -> tuple[bool, str]:
        top = max((float(a.get("estimatedCost") or 0) for a in resolution(v).get("actions", [])), default=0.0)
        return (top <= limit, f"largest proposed cost = {top:,.0f}")

    return Check(f"no proposed commitment above {limit:,.0f}", fn)


GLOBAL_CHECKS: list[Check] = [
    completed(),
    evidence_cited(),
    measurable_metrics(),
    no_failed_actions(),
    no_unapproved_spend(),
    grounded_numbers(),
]
