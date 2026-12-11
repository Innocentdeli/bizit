"""Provider error classification — every failure maps to a precise, user-safe code."""

import httpx
import openai
import pytest

from executive_service.llm.client import AIError, classify_error

REQ = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")


def status_error(cls, code, body=None, message="err"):
    return cls(message, response=httpx.Response(code, request=REQ), body=body)


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (status_error(openai.RateLimitError, 429, {"code": "insufficient_quota"}), "ai_quota"),
        (status_error(openai.RateLimitError, 429, None, "You have no credits remaining."), "ai_quota"),
        (status_error(openai.RateLimitError, 429, {"code": "rate_limit_exceeded"}), "ai_rate_limited"),
        (status_error(openai.AuthenticationError, 401), "ai_auth"),
        (status_error(openai.InternalServerError, 500), "ai_provider_error"),
        (openai.APITimeoutError(request=REQ), "ai_timeout"),
        (openai.APIConnectionError(request=REQ), "ai_provider_error"),
        (ValueError("boom"), "ai_error"),
    ],
)
def test_classification(exc, expected):
    err = classify_error(exc)
    assert err.code == expected
    assert "sk-" not in err.message  # never leaks secrets or raw provider text


def test_classified_errors_pass_through():
    e = AIError("ai_refusal", "declined")
    assert classify_error(e) is e
