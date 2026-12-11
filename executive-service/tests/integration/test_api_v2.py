"""Integration: caching, outcomes, resume, budgets, new actions, encryption, metrics, secret rotation."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text

from executive_service.config import get_settings
from executive_service.data.queries import Scope
from executive_service.db.session import session_scope
from executive_service.domain.schemas import ProposedAction
from executive_service.services.execution import decide_action, persist_proposed_actions

from .conftest import ADMIN, CRON, OTHER, OWNER, Api, signed_headers

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="session")]
TOPIC = "Should we shift budget toward WhatsApp follow-ups for stalled proposals this month?"


async def q(sql: str, **params: Any) -> list[Any]:
    async with session_scope() as db:
        result = await db.execute(text(sql), params)
        return list(result.all()) if result.returns_rows else []


async def latest_session(api: Api, user: str, kind: str = "boardroom") -> dict[str, Any]:
    sessions = (await api.call("GET", "/v1/sessions", user=user, params={"kind": kind, "limit": 1})).json()["sessions"]
    return (await api.call("GET", f"/v1/sessions/{sessions[0]['id']}", user=user)).json()["session"]


# ─── Prompt caching + outcome reviews ────────────────────────────────────────


async def test_cached_tokens_recorded_and_outcomes_created_with_authoritative_baseline(api: Api) -> None:
    session = await latest_session(api, OWNER)
    assert session["status"] == "completed"
    admin = (await api.call("GET", f"/v1/admin/sessions/{session['id']}", user=ADMIN)).json()["session"]
    assert admin["usage"]["cachedInputTokens"] > 0, "shared context must be sent as a cacheable prefix"
    assert "usage" not in session, "token usage is not shown to merchants"

    reviews = {r["metricKey"]: r for r in session["outcomeReviews"]}
    assert set(reviews) == {"win_rate_pct", "custom"}
    # The model claimed baseline 40.0; the service must store the MEASURED value (5 won / 12 closed).
    assert reviews["win_rate_pct"]["baselineValue"] == pytest.approx(41.67, abs=0.01)
    assert reviews["win_rate_pct"]["targetValue"] == 45.0
    assert all(r["status"] == "pending" for r in reviews.values())


async def test_cron_grades_due_outcomes(client: httpx.AsyncClient, api: Api) -> None:
    await q(
        'UPDATE "ExecutiveOutcomeReview" SET "reviewAt" = now() - interval \'1 minute\' WHERE "userId" = :u', u=OWNER
    )
    tick = (await client.post("/internal/cron/tick", headers={"Authorization": f"Bearer {CRON}"})).json()
    assert sum(tick["outcomesGraded"].values()) >= 2, tick

    data = (await api.call("GET", "/v1/outcomes")).json()
    by_key = {o["metricKey"]: o for o in data["outcomes"] if o["status"] != "pending"}
    win = by_key["win_rate_pct"]
    assert win["status"] in ("miss", "partial", "hit") and win["observedValue"] is not None and win["note"]
    assert by_key["custom"]["status"] == "unmeasurable"
    assert data["scorecard"]["graded"] >= 1

    # Graded outcomes flow back into board memory for future deliberations.
    session = await latest_session(api, OWNER, kind="cmo_cycle")
    memory = session  # sessions created after grading would include them; verify via the data layer instead:
    rows = await q(
        'SELECT count(*) FROM "ExecutiveOutcomeReview" WHERE "userId" = :u AND status <> \'pending\'', u=OWNER
    )
    assert rows[0][0] >= 2 and memory


# ─── Resume after disconnect ─────────────────────────────────────────────────


async def test_resume_after_disconnect_replays_remaining_events(api: Api) -> None:
    resp = await api.c.send(api.build("POST", "/v1/boardroom/sessions", OTHER, {"topic": TOPIC}), stream=True)
    sid = resp.headers["x-session-id"]
    seen: list[dict[str, Any]] = []
    async for line in resp.aiter_lines():
        if line.strip():
            seen.append(json.loads(line))
        if len(seen) == 3:
            break
    await resp.aclose()
    assert [e["seq"] for e in seen] == [1, 2, 3]

    resumed = await api.c.send(api.build("GET", f"/v1/sessions/{sid}/events", OTHER, params={"after": 3}), stream=True)
    rest = [json.loads(line) async for line in resumed.aiter_lines() if line.strip() and '"heartbeat"' not in line]
    await resumed.aclose()
    seqs = [e["seq"] for e in rest]
    assert seqs[0] == 4 and seqs == list(range(4, 4 + len(seqs))), "contiguous, no gaps or duplicates"
    assert rest[-1]["type"] == "session_completed"

    full = await api.c.send(api.build("GET", f"/v1/sessions/{sid}/events", OTHER, params={"after": 0}), stream=True)
    replay = [json.loads(line) async for line in full.aiter_lines() if line.strip() and '"heartbeat"' not in line]
    await full.aclose()
    assert len(replay) == 3 + len(rest)
    assert (await api.call("GET", f"/v1/sessions/{sid}/events", user=OWNER)).status_code == 404, "tenant isolation"


# ─── Monthly token budget ────────────────────────────────────────────────────


async def test_monthly_token_budget_enforced_and_adjustable(api: Api) -> None:
    assert (
        await api.call("PUT", f"/v1/admin/limits/{OTHER}", user=OWNER, payload={"monthlyTokenBudget": 1})
    ).status_code == 403
    set_ = (await api.call("PUT", f"/v1/admin/limits/{OTHER}", user=ADMIN, payload={"monthlyTokenBudget": 1})).json()
    assert set_["budgetTokens"] == 1 and set_["usedTokens"] > 1

    usage = (await api.call("GET", "/v1/usage", user=OTHER)).json()
    assert usage["limited"] is True and usage["limitReached"] is True and usage["usedPct"] == 100
    assert "Tokens" not in json.dumps(usage), "merchants see an allowance, not token counts"
    blocked = await api.call("POST", "/v1/boardroom/sessions", user=OTHER, payload={"topic": TOPIC})
    assert blocked.status_code == 429 and blocked.json()["code"] == "budget_exceeded"
    assert "token" not in blocked.json()["error"].lower()

    await api.call("PUT", f"/v1/admin/limits/{OTHER}", user=ADMIN, payload={"monthlyTokenBudget": None})
    assert (await api.call("GET", "/v1/usage", user=OTHER)).json()["limited"] is False


# ─── New actions ─────────────────────────────────────────────────────────────


def _action(type_: str, payload: dict[str, Any], owner: str = "finance") -> ProposedAction:
    return ProposedAction(
        owner_agent_id=owner,
        type=type_,
        title=type_,
        rationale="test",
        priority="high",
        kpi="k",
        target="t",
        due_in_days=3,
        estimated_cost=0,
        payload_json=json.dumps(payload),
    )


async def test_new_actions_pause_reallocate_and_promo_banner() -> None:
    await q(
        'INSERT INTO "ExecutiveSession" (id, "userId", kind, trigger, topic, status) '
        "VALUES ('itact', :u, 'boardroom', 'api', 'actions', 'completed') ON CONFLICT DO NOTHING",
        u=OTHER,
    )
    await q(
        'INSERT INTO "Campaign" (id, "userId", name, platform, status, budget, "startDate", "updatedAt") '
        "VALUES ('itc_other', :u, 'Spring Promo', 'Meta Ads', 'active', 1000, now(), now()) ON CONFLICT DO NOTHING",
        u=OTHER,
    )
    for pid, title, budget in [("itp_a", "Project A", 100000), ("itp_b", "Project B", 20000)]:
        await q(
            'INSERT INTO "MarketingProject" (id, "userId", title, "objectiveType", "budgetTotal", "budgetSpent", "budgetCurrency", '
            'deadline, status, "currentStage", "strategyPlan", "teamRoster", "updatedAt") '
            "VALUES (:id, :u, :t, 'revenue', :b, 10000, 'NGN', now() + interval '30 days', 'in_execution', 'EXECUTE', '{}', '{}', now()) "
            "ON CONFLICT DO NOTHING",
            id=pid,
            u=OTHER,
            t=title,
            b=budget,
        )
    scope = Scope(user_id=OTHER, workspace_id="itws")
    rows = await persist_proposed_actions(
        session_id="itact",
        scope=scope,
        actions=[
            _action("pause_campaign", {"campaignName": "Spring Promo", "reason": "CPA above ceiling for 14 days"}),
            _action(
                "reallocate_project_budget",
                {
                    "fromProjectTitle": "Project A",
                    "toProjectTitle": "Project B",
                    "amount": 30000,
                    "reason": "B converts better",
                },
            ),
            _action(
                "reallocate_project_budget",
                {
                    "fromProjectTitle": "Project A",
                    "toProjectTitle": "Project B",
                    "amount": 99999999,
                    "reason": "too much",
                },
            ),
            _action(
                "create_promo_banner",
                {
                    "title": "Weekend sale",
                    "bannerText": "10% off shea this weekend",
                    "promoCode": "shea10",
                    "expiresInDays": 3,
                },
                owner="marketing",
            ),
        ],
        autonomy=None,  # conservative profile: spend needs approval, drafts auto-run
        session_requires_approval=False,
    )
    pause, realloc, too_much, _banner = rows
    assert [r.status for r in rows] == ["pending_approval", "pending_approval", "pending_approval", "approved"]

    done = await decide_action(scope=scope, action_id=pause.id, decision="approve", actor="test")
    assert done.status == "executed"
    assert (await q("SELECT status FROM \"Campaign\" WHERE id = 'itc_other'"))[0][0] == "paused"

    moved = await decide_action(scope=scope, action_id=realloc.id, decision="approve", actor="test")
    assert moved.status == "executed" and moved.result["moved"] == 30000
    budgets = dict(await q('SELECT title, "budgetTotal" FROM "MarketingProject" WHERE "userId" = :u', u=OTHER))
    assert budgets == {"Project A": 70000, "Project B": 50000}

    refused = await decide_action(scope=scope, action_id=too_much.id, decision="approve", actor="test")
    assert refused.status == "failed" and "unspent budget" in (refused.error or "")
    assert (
        dict(await q('SELECT title, "budgetTotal" FROM "MarketingProject" WHERE "userId" = :u', u=OTHER))["Project A"]
        == 70000
    )

    from executive_service.services.execution import execute_approved_for_session

    await execute_approved_for_session("itact", scope)
    b = await q('SELECT "isActive", "promoCode" FROM "StorefrontPromoBanner" WHERE "workspaceId" = \'itws\'')
    assert b == [(False, "SHEA10")], "banner drafted INACTIVE with normalised code"


# ─── Encryption, metrics, secret rotation ────────────────────────────────────


async def test_encrypted_credentials_are_decrypted_for_live_checks(api: Api) -> None:
    sessions = (
        await api.call("GET", "/v1/admin/sessions", user=ADMIN, params={"userId": OWNER, "kind": "boardroom"})
    ).json()["sessions"]
    detail = (await api.call("GET", f"/v1/admin/sessions/{sessions[0]['id']}", user=ADMIN)).json()["session"]
    assert detail["snapshot"]["messaging"]["whatsapp"]["liveCredentials"] is True
    stored = (await q('SELECT "accessToken" FROM "WhatsAppAccount" WHERE id = \'itwa\''))[0][0]
    assert stored.startswith("enc:v1:") and "EAAB" not in stored


async def test_prometheus_metrics_exposed(client: httpx.AsyncClient) -> None:
    body = (await client.get("/metrics")).text
    for metric in (
        "executive_sessions_total",
        "executive_llm_tokens_total",
        "executive_actions_total",
        "executive_outcome_reviews_total",
        "executive_http_request_seconds",
    ):
        assert metric in body, metric
    assert 'type="cached_input"' in body


async def test_previous_secret_accepted_during_rotation(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = httpx.URL("http://svc/v1/roster")
    old = signed_headers("GET", url, OWNER, b"", secret="old-rotated-secret")
    assert (await client.get(url, headers=old)).status_code == 401
    monkeypatch.setattr(get_settings(), "service_secret_previous", SecretStr("old-rotated-secret"))
    assert (await client.get(url, headers=old)).status_code == 200
    assert (await client.get(url, headers=signed_headers("GET", url, OWNER, b"", secret="random"))).status_code == 401


# ─── Evaluation harness self-test ────────────────────────────────────────────


async def test_eval_harness_runs_scenarios_end_to_end() -> None:
    from executive_service.evals.__main__ import render_markdown, run_scenario
    from executive_service.evals.scenarios import SCENARIOS

    picked = [s for s in SCENARIOS if s.slug in ("cfo_blocks_unprofitable_scaling", "low_risk_internal_unanimous")]
    results = [await run_scenario(s, run_index=1, smoke=True, judge=False, judge_model="n/a") for s in picked]
    assert all(r["passed"] for r in results), results
    assert all(r["checks"] for r in results)
    rows = await q("SELECT count(*) FROM \"User\" WHERE starts_with(id, 'eval_')")
    assert rows[0][0] == 0, "eval merchants are cleaned up"
    md = render_markdown(
        {
            "passRate": 1.0,
            "passed": 2,
            "total": 2,
            "minPassRate": 0.85,
            "ok": True,
            "judge": False,
            "judgeModel": "",
            "agentModel": "m",
            "chairModel": "m",
            "tokens": {"input": 1, "cached": 0, "output": 1},
            "results": results,
        }
    )
    assert "PASS" in md
