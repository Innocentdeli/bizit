"""Evaluation runner.

    python -m executive_service.evals                       # all scenarios, real model
    python -m executive_service.evals --scenario cfo_blocks_unprofitable_scaling --repeat 3
    python -m executive_service.evals --judge --min-pass-rate 0.9
    python -m executive_service.evals --smoke               # harness self-test (structural checks only; mock LLM ok)

Runs every scenario on an isolated, freshly seeded merchant against a DISPOSABLE
database (its name must contain "test" or "eval"), writes evals-report.json +
evals-report.md, and exits non-zero when the pass rate is below the threshold —
so it can gate prompt/model changes in CI.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

from executive_service.config import get_settings
from executive_service.db.session import dispose_engine, init_engine, session_scope
from executive_service.evals.checks import GLOBAL_CHECKS, Check
from executive_service.evals.judge import judge_session
from executive_service.evals.scenarios import SCENARIOS, Scenario
from executive_service.evals.seed import remove_business, seed_business
from executive_service.llm.client import get_llm
from executive_service.logging_setup import configure_logging
from executive_service.services import queries_api as qa
from executive_service.services.boardroom import prepare_boardroom, run_boardroom


async def run_scenario(scn: Scenario, *, run_index: int, smoke: bool, judge: bool, judge_model: str) -> dict[str, Any]:
    settings = get_settings()
    llm = get_llm(settings)
    user_id = f"eval_{scn.slug}_{run_index}"[:60]
    async with session_scope() as db:
        await remove_business(db, user_id)
    async with session_scope() as db:
        await seed_business(db, user_id, scn.business)

    started = time.monotonic()
    result: dict[str, Any] = {"scenario": scn.slug, "title": scn.title, "run": run_index}
    try:
        prep = await prepare_boardroom(settings, user_id=user_id, topic=scn.topic, trigger="api")
        await run_boardroom(settings, llm, prep)
        async with session_scope() as db:
            view = await qa.session_view(db, prep.session_id, user_id, include_snapshot=True) or {}
        checks: list[Check] = [c for c in GLOBAL_CHECKS + scn.checks if c.structural or not smoke]
        outcomes = []
        for chk in checks:
            try:
                ok, detail = chk.fn(view)
            except Exception as exc:
                ok, detail = False, f"check crashed: {exc}"
            outcomes.append({"check": chk.name, "passed": ok, "detail": detail})
        result |= {
            "sessionId": prep.session_id,
            "status": view.get("status"),
            "decision": (view.get("resolution") or {}).get("decision"),
            "consensus": view.get("consensusLabel"),
            "usage": view.get("usage"),
            "checks": outcomes,
            "passed": all(o["passed"] for o in outcomes),
        }
        if judge and view.get("status") == "completed":
            score = await judge_session(llm, judge_model, scenario_title=scn.title, topic=scn.topic, view=view)
            result["judge"] = {**score.wire(), "average": round(score.average(), 2)}
            result["passed"] = result["passed"] and score.average() >= 3.5
    except Exception as exc:
        result |= {"passed": False, "error": f"{type(exc).__name__}: {exc}", "checks": []}
    finally:
        result["durationS"] = round(time.monotonic() - started, 1)
        async with session_scope() as db:
            await remove_business(db, user_id)
    return result


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Executive board evaluation",
        "",
        f"**Pass rate:** {report['passRate']:.0%} ({report['passed']}/{report['total']}) · "
        f"threshold {report['minPassRate']:.0%} · {'PASS ✅' if report['ok'] else 'FAIL ❌'}",
        f"**Model:** agents `{report['agentModel']}`, chair `{report['chairModel']}`"
        + (f" · judge `{report['judgeModel']}`" if report["judge"] else ""),
        f"**Tokens:** {report['tokens']['input']:,} in ({report['tokens']['cached']:,} cached) · {report['tokens']['output']:,} out",
        "",
        "| Scenario | Run | Result | Decision | Consensus | Judge | Failed checks |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in report["results"]:
        failed = "; ".join(f"{c['check']} ({c['detail']})" for c in r.get("checks", []) if not c["passed"]) or r.get(
            "error", ""
        )
        judge = f"{r['judge']['average']:.1f}" if r.get("judge") else "—"
        lines.append(
            f"| {r['title']} | {r['run']} | {'✅' if r['passed'] else '❌'} | {r.get('decision') or '—'} | "
            f"{r.get('consensus') or '—'} | {judge} | {failed.replace('|', '/')} |"
        )
    return "\n".join(lines) + "\n"


async def main_async(args: argparse.Namespace) -> int:
    settings = get_settings()
    configure_logging("WARNING")
    db_name = settings.database_url.get_secret_value().split("?")[0].rsplit("/", 1)[-1]
    if "test" not in db_name and "eval" not in db_name:
        print(f"Refusing to run evals against non-disposable database {db_name!r}.", file=sys.stderr)
        return 2
    if not settings.ai_configured:
        print("No AI provider configured (set GEMINI_API_KEY, or EXECUTIVE_AI_MOCK=1 with --smoke).", file=sys.stderr)
        return 2
    selected = [s for s in SCENARIOS if not args.scenario or s.slug in args.scenario]
    if not selected:
        print(f"No scenario matches {args.scenario}. Available: {[s.slug for s in SCENARIOS]}", file=sys.stderr)
        return 2

    init_engine(settings)
    try:
        sem = asyncio.Semaphore(args.concurrency)

        async def guarded(scn: Scenario, i: int) -> dict[str, Any]:
            async with sem:
                r = await run_scenario(
                    scn, run_index=i, smoke=args.smoke, judge=args.judge, judge_model=args.judge_model
                )
                print(f"{'PASS' if r['passed'] else 'FAIL'}  {scn.slug} #{i}  ({r['durationS']}s)", flush=True)
                return r

        results = await asyncio.gather(*(guarded(s, i) for s in selected for i in range(1, args.repeat + 1)))
    finally:
        await dispose_engine()

    passed = sum(1 for r in results if r["passed"])
    tokens = {"input": 0, "cached": 0, "output": 0}
    for r in results:
        u = r.get("usage") or {}
        tokens["input"] += u.get("inputTokens", 0)
        tokens["cached"] += u.get("cachedInputTokens", 0)
        tokens["output"] += u.get("outputTokens", 0)
    report = {
        "total": len(results),
        "passed": passed,
        "passRate": passed / len(results),
        "minPassRate": args.min_pass_rate,
        "ok": passed / len(results) >= args.min_pass_rate,
        "smoke": args.smoke,
        "judge": args.judge,
        "judgeModel": args.judge_model,
        "agentModel": settings.agent_model,
        "chairModel": settings.chair_model,
        "tokens": tokens,
        "results": results,
    }
    await asyncio.to_thread(write_reports, Path(args.output), report)
    print(
        f"\nPass rate {report['passRate']:.0%} ({passed}/{len(results)}) — report: {Path(args.output) / 'evals-report.md'}"
    )
    return 0 if report["ok"] else 1


def write_reports(out: Path, report: dict[str, Any]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "evals-report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    (out / "evals-report.md").write_text(render_markdown(report), encoding="utf-8")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m executive_service.evals", description=__doc__.split("\n\n")[0])
    p.add_argument("--scenario", action="append", help="Run only this scenario slug (repeatable).")
    p.add_argument("--repeat", type=int, default=1, help="Runs per scenario (measures consistency).")
    p.add_argument("--concurrency", type=int, default=2)
    p.add_argument("--min-pass-rate", type=float, default=0.85)
    p.add_argument("--judge", action="store_true", help="Add an LLM-as-judge rubric score (pass needs avg ≥ 3.5).")
    p.add_argument("--judge-model", default="gemini-3.5-flash")
    p.add_argument(
        "--smoke", action="store_true", help="Structural checks only — validates the harness with a mock LLM."
    )
    p.add_argument("--output", default="eval-reports")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(main_async(parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
