"""Every /network route is server-to-server only: no internal secret, no data."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import marketing_network


def _client():
    app = FastAPI()
    app.include_router(marketing_network.router, prefix="/network")
    return TestClient(app)


def test_previously_open_routes_now_refuse_anonymous_callers(monkeypatch):
    monkeypatch.setenv("PULSE_INTERNAL_SECRET", "s3cret-for-tests")
    monkeypatch.delenv("PULSE_ALLOW_UNAUTHENTICATED_INTERNAL", raising=False)
    c = _client()
    for path in ["/network/leaderboard", "/network/distributor/u1/wallet", "/network/distributor/u1/claims", "/network/bounties", "/network/goals/u1"]:
        assert c.get(path).status_code == 403, path
        assert c.get(path, headers={"X-Internal-Secret": "wrong"}).status_code == 403, path
    assert c.post("/network/goal/create", json={}).status_code == 403


def test_web_server_with_secret_gets_through(monkeypatch):
    monkeypatch.setenv("PULSE_INTERNAL_SECRET", "s3cret-for-tests")
    r = _client().get("/network/leaderboard", headers={"X-Internal-Secret": "s3cret-for-tests"})
    assert r.status_code != 403


def test_talent_smtp_and_probe_routes_refuse_anonymous_callers(monkeypatch):
    from routers import data_sovereignty, federated_intelligence, marketing_os

    monkeypatch.setenv("PULSE_INTERNAL_SECRET", "s3cret-for-tests")
    app = FastAPI()
    app.include_router(marketing_os.router, prefix="/marketing-os")
    app.include_router(data_sovereignty.router, prefix="/sovereignty")
    app.include_router(federated_intelligence.router, prefix="/federated")
    c = TestClient(app)
    assert c.get("/marketing-os/talent").status_code == 403
    assert c.get("/marketing-os/talent/t1/payout-account").status_code == 403
    assert c.get("/sovereignty/smtp/u1").status_code == 403
    assert c.post("/sovereignty/smtp/test-probe", json={}).status_code == 403
    assert c.post("/federated/node/test-ollama", json={}).status_code == 403
