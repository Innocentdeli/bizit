"""The whole Pulse API is private: only callers with the internal secret get in."""
import os
from unittest.mock import patch

from fastapi.testclient import TestClient


def _client():
    # main.py starts the background organism on startup; keep the test hermetic.
    with patch("organism.scheduler.start_organism"), patch("organism.scheduler.stop_organism"):
        import main
    return TestClient(main.app)


def test_every_route_needs_the_secret_except_liveness(monkeypatch):
    monkeypatch.setenv("PULSE_INTERNAL_SECRET", "s3cret-for-tests")
    monkeypatch.delenv("PULSE_ALLOW_UNAUTHENTICATED_INTERNAL", raising=False)
    c = _client()
    assert c.get("/").status_code == 200
    assert c.get("/health").status_code == 200
    for method, path in [("get", "/business/u1/inquiries"), ("get", "/business/u1/appointments"), ("post", "/chat/"),
                         ("get", "/admin/system-health"), ("get", "/openapi.json"), ("get", "/docs"),
                         ("post", "/store/paystack/webhook"), ("get", "/network/leaderboard")]:
        r = getattr(c, method)(path)
        assert r.status_code == 403, (path, r.status_code)
        r = getattr(c, method)(path, headers={"X-Internal-Secret": "nope"})
        assert r.status_code == 403, path
    # Preflight still answered (CORS), never a data response.
    assert c.options("/chat/", headers={"Origin": "https://monigrot.com", "Access-Control-Request-Method": "POST"}).status_code in (200, 400)


def test_secret_holder_passes_and_missing_config_fails_closed(monkeypatch):
    monkeypatch.setenv("PULSE_INTERNAL_SECRET", "s3cret-for-tests")
    c = _client()
    assert c.get("/openapi.json", headers={"X-Internal-Secret": "s3cret-for-tests"}).status_code == 200
    monkeypatch.delenv("PULSE_INTERNAL_SECRET")
    monkeypatch.delenv("PULSE_ALLOW_UNAUTHENTICATED_INTERNAL", raising=False)
    assert c.get("/openapi.json").status_code == 503
