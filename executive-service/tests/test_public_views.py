"""Merchants must never see internal workings — pin the public views down."""

import json

import pytest

from executive_service.domain.public import (
    ACTION_FAILED,
    ADVISORY_REASON,
    AGENT_UNAVAILABLE,
    UNAVAILABLE,
    public_action,
    public_error,
    public_session,
    public_session_summary,
    tool_label,
)

FORBIDDEN = [
    "openai",
    "gpt",
    "python",
    "fastapi",
    "prisma",
    "hmac",
    "executive service",
    "executive_service",
    "OPENAI_API_KEY",
    "gemini",
    "GEMINI_API_KEY",
    "EXECUTIVE_SERVICE_SECRET",
    "TOKEN_ENCRYPTION_KEY",
    "quota",
    "provider",
    "http 4",
    "http 5",
    "traceback",
    "payloadjson",
    "create_sequence_draft",
    "get_unit_economics",
    "mock",
    "quorum",
    "latency",
    "tokens",
]


def assert_clean(obj: object) -> None:
    text = json.dumps(obj).lower()
    leaks = [w for w in FORBIDDEN if w.lower() in text]
    assert not leaks, f"internal detail leaked: {leaks}"


@pytest.mark.parametrize(
    "code",
    [
        "ai_quota",
        "ai_auth",
        "ai_provider_error",
        "ai_timeout",
        "ai_bad_output",
        "ai_error",
        "ai_unavailable",
        "disabled",
        "internal_error",
        "service_unconfigured",
    ],
)
def test_internal_failures_become_generic(code):
    pub_code, msg = public_error(code, f"{code}: OpenAI HTTP 429 insufficient_quota for key sk-123 (quorum 4)")
    assert pub_code == "unavailable" and msg == UNAVAILABLE
    assert_clean({"c": pub_code, "m": msg})


def test_known_states_get_specific_friendly_text():
    code, msg = public_error("no_quorum", "Only 3 of 6 executives reported (quorum 4).")
    assert code == "unavailable" and "quorum" not in msg.lower() and "executives" in msg
    assert "interrupted" in public_error("interrupted", "worker restarted")[1]


def test_business_errors_pass_through_unchanged():
    assert public_error("rate_limited", "Limit reached.") == ("rate_limited", "Limit reached.")
    assert public_error("invalid_topic", "Too short.") == ("invalid_topic", "Too short.")
    assert public_error("ai_rate_limited", "x")[0] == "busy"


def test_tool_names_become_plain_language():
    assert tool_label("get_unit_economics") == "Reviewing unit economics"
    assert tool_label("something_new") == "Reviewing your data"


def _session() -> dict:
    return {
        "id": "s1",
        "userId": "u1",
        "kind": "boardroom",
        "trigger": "manual",
        "topic": "t",
        "status": "failed",
        "error": "ai_quota: Error code: 429 - You exceeded your current quota (OpenAI)",
        "snapshot": {"secret": "x"},
        "usage": {"inputTokens": 10},
        "durationMs": 5,
        "resolution": {"actions": [{"title": "Draft", "type": "create_sequence_draft", "payloadJson": '{"name":"x"}'}]},
        "turns": [
            {
                "agentId": "finance",
                "round": 1,
                "stance": "abstain",
                "headline": "Did not report (agent error)",
                "content": {},
                "model": "gpt-4o-mini",
                "inputTokens": 1,
                "outputTokens": 1,
                "toolCalls": 1,
                "latencyMs": 1,
                "error": "ai_quota: Error code: 429 OpenAI",
            },
        ],
        "actions": [
            {
                "id": "a1",
                "type": "advisory",
                "status": "manual",
                "title": "Do X",
                "policyReason": 'Converted to advisory: proposed "create_internal_memo" could not be executed safely (Invalid payload: payloadJson)',
                "error": "validation: title String should have at least 3 characters",
                "result": None,
            },
            {
                "id": "a2",
                "type": "pause_campaign",
                "status": "failed",
                "title": "Pause",
                "policyReason": "ok",
                "error": 'internal: asyncpg.exceptions.UndefinedColumnError: column "x"',
                "result": None,
            },
            {
                "id": "a3",
                "type": "reallocate_project_budget",
                "status": "failed",
                "title": "Move",
                "policyReason": "ok",
                "error": "user:Only 70,000 NGN of unspent budget is available to move",
                "result": None,
            },
            {
                "id": "a4",
                "type": "create_sequence_draft",
                "status": "executed",
                "title": "Draft",
                "policyReason": "ok",
                "error": None,
                "result": {"sequenceId": "seq_1", "link": "/portal/crm", "internalNote": "via HMAC"},
            },
        ],
    }


def test_public_session_strips_internals():
    pub = public_session(_session())
    assert_clean(pub)
    assert pub["error"] == UNAVAILABLE
    assert pub["turns"][0]["headline"] == AGENT_UNAVAILABLE
    assert "type" not in pub["resolution"]["actions"][0]
    a1, a2, a3, a4 = pub["actions"]
    assert a1["policyReason"] == ADVISORY_REASON and a1["error"] is None
    assert a2["error"] == ACTION_FAILED
    assert a3["error"] == "Only 70,000 NGN of unspent budget is available to move", "business messages stay"
    assert a4["result"] == {"link": "/portal/crm"}


def test_public_summary_strips_internals():
    pub = public_session_summary(
        {
            "id": "s",
            "userId": "u",
            "status": "failed",
            "error": "ai_auth: bad key",
            "inputTokens": 5,
            "outputTokens": 5,
            "durationMs": 1,
            "trigger": "cron",
        }
    )
    assert_clean(pub)
    assert pub["error"] == UNAVAILABLE


def test_successful_actions_have_no_error_text():
    assert public_action({"status": "executed", "type": "x", "error": "stale", "result": None})["error"] is None
