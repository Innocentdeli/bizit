"""End-to-end behaviour of the executive service against a real Postgres (mock LLM)."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from executive_service.config import get_settings
from executive_service.db.session import session_scope
from executive_service.llm import client as llm_client
from executive_service.llm.client import AIError

from .conftest import ADMIN, CRON, OTHER, OWNER, Api, signed_headers

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="session")]
INTERNAL_MARKERS = [
    "openai",
    "gpt-",
    "python",
    "fastapi",
    "prisma",
    "hmac",
    "executive service",
    "quota",
    "provider",
    "inputtokens",
    "latencyms",
    "payloadjson",
    "create_sequence_draft",
    "enroll_leads_in_sequence",
    "get_unit_economics",
    "get_messaging_health",
    "get_operational_queue",
    "quorum",
    "traceback",
]


def assert_no_internals(obj: Any) -> None:
    text = json.dumps(obj).lower()
    leaks = [m for m in INTERNAL_MARKERS if m in text]
    assert not leaks, f"internal detail visible to merchant: {leaks}"


TOPIC = "Should we move 40% of TikTok creator budget into Google search and use WhatsApp follow-ups to lift conversion?"


async def q(sql: str, **params: Any) -> list[Any]:
    async with session_scope() as db:
        result = await db.execute(text(sql), params)
        return list(result.all()) if result.returns_rows else []


# ─── Ops & auth ──────────────────────────────────────────────────────────────


async def test_health_and_ready(client: httpx.AsyncClient) -> None:
    assert (await client.get("/healthz")).json()["ok"] is True
    ready = (await client.get("/readyz")).json()
    assert ready["ok"] is True and ready["db"] == "ok" and ready["aiConfigured"] is True


async def test_rejects_unsigned_tampered_and_expired(client: httpx.AsyncClient, api: Api) -> None:
    assert (await client.get("/v1/roster")).status_code == 401
    url = httpx.URL("http://svc/v1/boardroom/sessions")
    body = json.dumps({"topic": TOPIC}).encode()
    headers = signed_headers("POST", url, OWNER, body)
    tampered = await client.post(url, content=json.dumps({"topic": TOPIC + "!"}).encode(), headers=headers)
    assert tampered.status_code == 401
    other_user = {**headers, "X-Exec-User": OTHER}
    assert (await client.post(url, content=body, headers=other_user)).status_code == 401
    old = signed_headers("POST", url, OWNER, body, ts=int(time.time()) - 3600)
    expired = await client.post(url, content=body, headers=old)
    assert expired.status_code == 401 and "expired" in expired.json()["error"]
    wrong_key = signed_headers("POST", url, OWNER, body, secret="nope")
    assert (await client.post(url, content=body, headers=wrong_key)).status_code == 401


async def test_invalid_topic(api: Api) -> None:
    r = await api.call("POST", "/v1/boardroom/sessions", payload={"topic": "hi"})
    assert r.status_code == 400 and r.json()["code"] == "invalid_topic"


# ─── Boardroom ───────────────────────────────────────────────────────────────


async def test_boardroom_full_pipeline(api: Api) -> None:
    resp, events = await api.stream_events("/v1/boardroom/sessions", {"topic": TOPIC})
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("application/x-ndjson")
    sid = resp.headers["x-session-id"]
    types = [e["type"] for e in events]
    assert types[0] == "session_started" and types[-1] == "session_completed", types
    assert (
        types.index("snapshot_ready")
        < types.index("lead_selected")
        < types.index("consensus")
        < types.index("resolution")
    )

    snapshot = next(e for e in events if e["type"] == "snapshot_ready")
    assert any("CRM" in s for s in snapshot["dataSources"])
    positions = [e for e in events if e["type"] == "agent_position"]
    assert len(positions) == 6 and all(p["position"]["evidence"] for p in positions)
    assert len([e for e in events if e["type"] == "agent_rebuttal"]) == 6
    assert any(e["type"] == "agent_tool" for e in events), "agents should drill into evidence via tools"
    consensus = next(e for e in events if e["type"] == "consensus")["consensus"]
    assert consensus["label"] in ("strong", "majority", "unanimous") and consensus["vetoes"] == []

    # Merchants never see internals in the stream…
    assert_no_internals(events)
    public_actions = [e for e in events if e["type"] == "actions_created"][-1]["actions"]
    assert all(a["type"] == "" for a in public_actions)
    # …while the platform-admin view keeps full detail for operators.
    admin_view = (await api.call("GET", f"/v1/admin/sessions/{resp.headers['x-session-id']}", user=ADMIN)).json()[
        "session"
    ]
    by_type = {a["type"]: a for a in admin_view["actions"]}
    assert by_type["create_sequence_draft"]["status"] == "executed"
    assert by_type["create_follow_up_tasks"]["status"] == "executed"
    assert by_type["create_internal_memo"]["status"] == "executed"
    assert by_type["enroll_leads_in_sequence"]["status"] == "pending_approval", (
        "outreach needs approval (copy approval on)"
    )
    assert by_type["create_marketing_project"]["status"] == "pending_approval", "spend needs approval"
    assert by_type["advisory"]["status"] == "manual" and "not valid JSON" in by_type["advisory"]["error"]
    pub_advisory = next(a for a in public_actions if a["status"] == "manual")
    assert "JSON" not in pub_advisory["policyReason"] and pub_advisory["error"] is None

    # Real side effects, scoped to the owner only.
    seq = await q(
        'SELECT s.status, count(st.id) FROM "Sequence" s JOIN "SequenceStep" st ON st."sequenceId" = s.id WHERE s."userId" = :u GROUP BY s.id',
        u=OWNER,
    )
    assert seq == [("draft", 2)]
    assert (await q('SELECT count(*) FROM "Task" WHERE "assigneeId" = :u', u=OWNER))[0][0] > 0
    assert (await q('SELECT "authorName" FROM "InternalMemo" WHERE "userId" = :u', u=OWNER))[0][0].startswith("AI ")
    assert (await q('SELECT count(*) FROM "MarketingProject" WHERE "userId" = :u', u=OWNER))[0][0] == 0
    assert (await q('SELECT count(*) FROM "SequenceEnrollment"'))[0][0] == 0
    assert (await q('SELECT count(*) FROM "Task" WHERE "leadId" = \'itlead_other\''))[0][0] == 0

    view = (await api.call("GET", f"/v1/sessions/{sid}")).json()["session"]
    assert view["status"] == "completed" and len(view["turns"]) == 13
    assert "usage" not in view and "snapshot" not in view and "userId" not in view
    assert all("model" not in t and "inputTokens" not in t and "latencyMs" not in t for t in view["turns"])
    assert_no_internals(view)
    assert admin_view["usage"]["inputTokens"] > 0
    assert (await api.call("GET", f"/v1/sessions/{sid}", user=OTHER)).status_code == 404, "tenant isolation"


async def test_busy_and_rate_limit_guards(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    await q(
        "INSERT INTO \"ExecutiveSession\" (id, \"userId\", kind, trigger, topic, status) VALUES ('itbusy', :u, 'boardroom', 'manual', 'x', 'running')",
        u=OWNER,
    )
    try:
        r = await api.call("POST", "/v1/boardroom/sessions", payload={"topic": TOPIC})
        assert r.status_code == 409 and r.json()["code"] == "busy"
    finally:
        await q("DELETE FROM \"ExecutiveSession\" WHERE id = 'itbusy'")
    monkeypatch.setattr(get_settings(), "max_sessions_per_hour", 1)
    r = await api.call("POST", "/v1/boardroom/sessions", payload={"topic": TOPIC})
    assert r.status_code == 429 and r.json()["code"] == "rate_limited"


async def test_client_disconnect_does_not_kill_session(api: Api) -> None:
    resp = await api.c.send(api.build("POST", "/v1/boardroom/sessions", OTHER, {"topic": TOPIC}), stream=True)
    sid = resp.headers["x-session-id"]
    async for _ in resp.aiter_lines():
        break  # read one event, then hang up
    await resp.aclose()
    for _ in range(100):
        status = (await q('SELECT status FROM "ExecutiveSession" WHERE id = :s', s=sid))[0][0]
        if status != "running":
            break
        await asyncio.sleep(0.1)
    assert status == "completed"


# ─── Approval flow ───────────────────────────────────────────────────────────


async def test_approval_executes_exactly_once_and_binds_own_sequence(api: Api) -> None:
    # A later CMO cycle drafts an identically-named sequence — the boardroom action must not bind to it.
    cmo = (await api.call("POST", "/v1/autopilot/run", payload={})).json()
    assert cmo["ok"] is True

    rows = await q(
        """SELECT a.id, s.id FROM "ExecutiveActionItem" a JOIN "ExecutiveSession" s ON s.id = a."sessionId"
           WHERE a.type = 'enroll_leads_in_sequence' AND s.kind = 'boardroom' AND a."userId" = :u""",
        u=OWNER,
    )
    action_id, session_id = rows[0]
    own_seq = (
        await q(
            """SELECT result->>'sequenceId' FROM "ExecutiveActionItem" WHERE "sessionId" = :s AND type = 'create_sequence_draft'""",
            s=session_id,
        )
    )[0][0]

    r1, r2 = await asyncio.gather(
        api.call("POST", f"/v1/actions/{action_id}/decision", payload={"decision": "approve"}),
        api.call("POST", f"/v1/actions/{action_id}/decision", payload={"decision": "approve"}),
    )
    codes = sorted([r1.status_code, r2.status_code])
    assert codes == [200, 409], codes
    ok = r1 if r1.status_code == 200 else r2
    assert ok.json()["action"]["status"] == "executed"
    assert_no_internals(ok.json())
    result = (await q('SELECT result FROM "ExecutiveActionItem" WHERE id = :a', a=action_id))[0][0]
    assert result["sequenceId"] == own_seq, "must bind to the sequence drafted in its own session"

    eligible = (
        await q(
            "SELECT count(*) FROM \"Lead\" WHERE \"assigneeId\" = :u AND stage IN ('Contacted', 'Discovery')", u=OWNER
        )
    )[0][0]
    enrolled = await q(
        'SELECT count(*), min("currentStep"), bool_and("nextRunAt" IS NOT NULL) FROM "SequenceEnrollment" WHERE "sequenceId" = :s',
        s=own_seq,
    )
    assert enrolled[0] == (eligible, 1, True) and result["enrolled"] == eligible
    assert (await q('SELECT status FROM "Sequence" WHERE id = :s', s=own_seq))[0][0] == "active"
    assert (await q('SELECT count(*) FROM "SequenceEnrollment" WHERE "leadId" = \'itlead_other\''))[0][0] == 0

    again = await api.call("POST", f"/v1/actions/{action_id}/decision", payload={"decision": "approve"})
    assert again.status_code == 409 and again.json()["code"] == "invalid_transition"
    foreign = await api.call("POST", f"/v1/actions/{action_id}/decision", user=OTHER, payload={"decision": "reject"})
    assert foreign.status_code == 404, "another merchant cannot decide this action"


# ─── CMO autopilot via cron ──────────────────────────────────────────────────


async def test_autopilot_via_cron(client: httpx.AsyncClient, api: Api) -> None:
    assert (await client.post("/internal/cron/tick")).status_code == 401
    assert (await client.post("/internal/cron/tick", headers={"Authorization": "Bearer wrong"})).status_code == 401

    settings = (
        await api.call(
            "PUT", "/v1/autopilot", payload={"enabled": True, "cadenceHours": 24, "focus": "Lift repeat purchases"}
        )
    ).json()
    assert settings["enabled"] is True and settings["nextRunAt"] is not None

    tick = (await client.post("/internal/cron/tick", headers={"Authorization": f"Bearer {CRON}"})).json()
    assert tick["claimed"] == 1 and tick["results"][0]["ok"] is True, tick
    sid = tick["results"][0]["sessionId"]
    session = (await q('SELECT status, trigger, topic FROM "ExecutiveSession" WHERE id = :s', s=sid))[0]
    assert session[0] == "completed" and session[1] == "cron" and "Lift repeat purchases" in session[2]
    acts = dict(await q('SELECT type, status FROM "ExecutiveActionItem" WHERE "sessionId" = :s', s=sid))
    assert acts["enroll_leads_in_sequence"] == "pending_approval", "Systems Doctor flagged outreach"
    reviewers = {
        r[0] for r in await q('SELECT "agentId" FROM "ExecutiveTurn" WHERE "sessionId" = :s AND round = 2', s=sid)
    }
    assert reviewers == {"finance", "doctor"}

    ap = (await api.call("GET", "/v1/autopilot")).json()
    assert ap["consecutiveFailures"] == 0 and ap["lastSessionId"] == sid
    again = (await client.post("/internal/cron/tick", headers={"Authorization": f"Bearer {CRON}"})).json()
    assert again["claimed"] == 0, "not due again until next cadence"


# ─── Failure honesty ─────────────────────────────────────────────────────────


class QuotaLLM:
    async def structured(self, **_: Any) -> Any:
        raise AIError("ai_quota", "The AI provider account has run out of credits.")


async def test_provider_quota_failure_is_reported_honestly(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_client, "_llm", QuotaLLM())
    resp, events = await api.stream_events("/v1/boardroom/sessions", {"topic": TOPIC}, user=ADMIN)
    failed = events[-1]
    # Merchant sees a calm, generic message — no provider, billing or quota detail.
    assert failed["type"] == "session_failed" and failed["code"] == "unavailable", failed
    assert_no_internals(events)
    assert all(
        e["error"] == "This executive couldn't weigh in this time." for e in events if e["type"] == "agent_failed"
    )
    assert not any(e["type"] == "resolution" for e in events), "no fabricated resolution"
    row = (await q('SELECT status, error FROM "ExecutiveSession" WHERE id = :s', s=resp.headers["x-session-id"]))[0]
    assert row[0] == "failed" and row[1].startswith("ai_quota")


# ─── Admin ───────────────────────────────────────────────────────────────────


async def test_admin_console_api(api: Api) -> None:
    assert (await api.call("GET", "/v1/admin/overview", user=OWNER)).status_code == 403
    overview = (await api.call("GET", "/v1/admin/overview", user=ADMIN, params={"days": 7})).json()
    assert overview["sessions"]["total"] >= 3 and overview["usage"]["inputTokens"] > 0

    r = await api.call(
        "PATCH",
        "/v1/admin/agents/sales",
        user=ADMIN,
        payload={"enabled": False, "promptAddendum": "Focus on WhatsApp."},
    )
    assert next(a for a in r.json()["agents"] if a["agentId"] == "sales")["enabled"] is False
    roster = (await api.call("GET", "/v1/roster", user=OTHER)).json()
    assert next(a for a in roster["agents"] if a["id"] == "sales")["enabled"] is False

    await api.call("PATCH", "/v1/admin/agents/platform", user=ADMIN, payload={"enabled": False})
    blocked = await api.call("POST", "/v1/boardroom/sessions", user=OTHER, payload={"topic": TOPIC})
    assert blocked.status_code == 503 and blocked.json()["code"] == "unavailable"
    assert_no_internals(blocked.json())
    await api.call("PATCH", "/v1/admin/agents/platform", user=ADMIN, payload={"enabled": True})
    await api.call(
        "PATCH", "/v1/admin/agents/sales", user=ADMIN, payload={"enabled": True, "clear": ["promptAddendum"]}
    )

    bad = await api.call("PATCH", "/v1/admin/agents/sales", user=ADMIN, payload={"model": "bad model!"})
    assert bad.status_code == 400
    sessions = (await api.call("GET", "/v1/admin/sessions", user=ADMIN, params={"userId": OWNER})).json()["sessions"]
    assert sessions and all(s["userId"] == OWNER for s in sessions)
    detail = (await api.call("GET", f"/v1/admin/sessions/{sessions[0]['id']}", user=ADMIN)).json()["session"]
    assert "snapshot" in detail
    assert (await api.call("GET", "/v1/admin/autopilots", user=ADMIN)).json()["autopilots"]


async def test_growth_loop_copy(api: Api) -> None:
    r = await api.call("POST", "/v1/growth-loop/copy", payload={"surgeTerm": "shea butter", "pctChange": 28})
    assert r.status_code == 200 and r.json()["emailSubject"]
