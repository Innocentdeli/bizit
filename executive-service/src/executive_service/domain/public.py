"""What merchants are allowed to see.

Everything a merchant can reach — HTTP errors, stream events, session and
action views — passes through this module. Internal detail (provider names,
model ids, token counts, latencies, raw exceptions, validation errors, action
slugs, tool names) stays in logs, the database and the platform-admin API.
"""

from __future__ import annotations

from typing import Any

# Public error codes a merchant (or the browser network tab) may see.
PUBLIC_CODES = {
    "unauthorized",
    "forbidden",
    "not_found",
    "bad_request",
    "invalid_topic",
    "busy",
    "rate_limited",
    "budget_exceeded",
    "insufficient_credits",
    "invalid_transition",
    "unavailable",
}

UNAVAILABLE = "The AI board is temporarily unavailable. Please try again in a few minutes."
BUSY = "The AI board is busy right now. Please try again in a moment."

_MAP: dict[str, tuple[str, str]] = {
    "ai_busy": ("busy", BUSY),
    "ai_rate_limited": ("busy", BUSY),
    "ai_refusal": ("bad_request", "The board couldn't take up this topic. Try rephrasing it as a business decision."),
    "credits_busy": ("busy", BUSY),
    "no_quorum": (
        "unavailable",
        "Not enough executives could respond, so the board couldn't reach a decision. Please try again.",
    ),
    "interrupted": ("unavailable", "This session was interrupted. Please run it again."),
}

AGENT_UNAVAILABLE = "This executive couldn't weigh in this time."
ACTION_FAILED = "This action couldn't be completed. You can retry it, or handle it manually."
ADVISORY_REASON = "Recommended for your team to carry out — it isn't something the board can do automatically."

TOOL_LABELS = {
    "get_pipeline_breakdown": "Reviewing your sales pipeline",
    "get_channel_performance": "Reviewing channel performance",
    "get_unit_economics": "Reviewing unit economics",
    "get_messaging_health": "Reviewing email and WhatsApp activity",
    "get_operational_queue": "Reviewing operations",
    "get_recent_board_decisions": "Reviewing past board decisions",
}


def public_error(code: str, message: str) -> tuple[str, str]:
    """Maps any internal (code, message) to a merchant-safe pair."""
    if code in PUBLIC_CODES:
        return code, message
    return _MAP.get(code, ("unavailable", UNAVAILABLE))


def tool_label(tool: str) -> str:
    return TOOL_LABELS.get(tool, "Reviewing your data")


# ─── Views ───────────────────────────────────────────────────────────────────

_TURN_INTERNAL = ("model", "inputTokens", "cachedInputTokens", "outputTokens", "toolCalls", "latencyMs", "error")


def public_resolution(resolution: Any) -> Any:
    """Drops machine payloads from proposed actions."""
    if not isinstance(resolution, dict):
        return resolution
    out = dict(resolution)
    if isinstance(out.get("actions"), list):
        out["actions"] = [
            {k: v for k, v in a.items() if k not in ("payloadJson", "type")}
            for a in out["actions"]
            if isinstance(a, dict)
        ]
    return out


def public_action(view: dict[str, Any]) -> dict[str, Any]:
    out = dict(view)
    status = out.get("status")
    err = out.get("error")
    out["error"] = (
        (err[len("user:") :] if isinstance(err, str) and err.startswith("user:") else ACTION_FAILED)
        if status == "failed"
        else None
    )
    if out.get("type") == "advisory":
        out["policyReason"] = ADVISORY_REASON
    result = out.get("result")
    if isinstance(result, dict):  # keep only what the UI needs
        out["result"] = {k: result[k] for k in ("link", "note", "enrolled", "tasksCreated", "status") if k in result}
    out.pop("type", None)
    return out


def public_session(view: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in view.items() if k not in ("snapshot", "usage", "durationMs", "trigger", "userId")}
    if out.get("status") == "failed":
        code = str(out.get("error") or "").split(":", 1)[0]
        out["error"] = public_error(code, UNAVAILABLE)[1]
    else:
        out["error"] = None
    out["resolution"] = public_resolution(out.get("resolution"))
    out["turns"] = [
        {
            **{k: v for k, v in t.items() if k not in _TURN_INTERNAL},
            # chair resolutions and CMO plans embed proposed actions — scrub their machine payloads too
            "content": public_resolution(t.get("content")),
            **({"headline": AGENT_UNAVAILABLE} if t.get("error") else {}),
        }
        for t in out.get("turns", [])
    ]
    out["actions"] = [public_action(a) for a in out.get("actions", [])]
    return out


def public_session_summary(row: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in row.items() if k not in ("inputTokens", "outputTokens", "durationMs", "trigger", "userId")}
    if out.get("status") == "failed":
        out["error"] = public_error(str(out.get("error") or "").split(":", 1)[0], UNAVAILABLE)[1]
    else:
        out["error"] = None
    return out
