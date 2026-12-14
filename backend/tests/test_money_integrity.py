"""
Money and data integrity: nothing pays out of escrow that wasn't funded, nobody is
paid twice for the same work, no fee is taken from the creator, and no number is
invented and shown as real.
"""
import asyncio
import hashlib
import hmac
import json
import time
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import routers.marketing_network as mn
from routers.marketing_network import (
    BountyClaimDB,
    BountyConversionDB,
    CampaignBountyDB,
    DistributorWalletDB,
    RecordConversionRequest,
    RequesterOnly,
    ReviewConversionRequest,
    SubmitProofRequest,
    process_auto_releases,
    record_conversion,
    review_conversion,
    submit_conversion_proof,
    sync_conversion_views,
)


def _bounty(db, marketer="creator_m", **over):
    b = CampaignBountyDB(
        id=f"bounty_{uuid.uuid4().hex[:8]}", user_id="merchant_m", title="Clips",
        category="media", payout_type="per_sale", payout_amount=2000.0, is_percentage=False,
        escrow_total=20000.0, escrow_remaining=20000.0, currency="NGN",
        destination_url="https://shop.example", status="active",
    )
    for k, v in over.items():
        setattr(b, k, v)
    db.add(b)
    c = BountyClaimDB(id=f"claim_{uuid.uuid4().hex[:8]}", bounty_id=b.id, marketer_id=marketer,
                      tracking_code=f"CLIP-{uuid.uuid4().hex[:6].upper()}")
    db.add(c)
    db.commit()
    return b, c


def _balance(db, user_id):
    db.expire_all()
    w = db.query(DistributorWalletDB).filter(DistributorWalletDB.user_id == user_id).first()
    return (w.cleared_balance or 0.0) if w else 0.0


def _proof(db, claim, url, monkeypatch, audit=None):
    async def fake_audit(*_a, **_k):
        return audit or mn._proof_needs_review()
    monkeypatch.setattr(mn, "_run_proof_audit", fake_audit)
    req = SubmitProofRequest(requester_user_id=claim.marketer_id, tracking_code=claim.tracking_code,
                             customer_identifier="me", proof_url=url)
    return asyncio.run(submit_conversion_proof(req, db))


def test_confirmed_sale_pays_creator_in_full(db_session):
    creator = f"creator_{uuid.uuid4().hex[:6]}"
    b, c = _bounty(db_session, marketer=creator)
    r = record_conversion(RecordConversionRequest(requester_user_id="merchant_m", tracking_code=c.tracking_code,
                                                  customer_identifier="buyer"), db_session)
    assert r["platform_fee"] == 0.0 and r["distributor_net"] == 2000.0
    assert _balance(db_session, creator) == 2000.0


def test_same_work_cannot_be_paid_twice(db_session, monkeypatch):
    _, c = _bounty(db_session)
    url = f"https://tiktok.com/@me/video/{uuid.uuid4().hex}"
    _proof(db_session, c, url, monkeypatch)
    with pytest.raises(HTTPException) as e:
        _proof(db_session, c, url, monkeypatch)
    assert e.value.status_code == 409


def test_waiting_submissions_are_capped(db_session, monkeypatch):
    _, c = _bounty(db_session)
    for _ in range(mn.MAX_PENDING_PROOFS_PER_CLAIM):
        _proof(db_session, c, f"https://x.example/{uuid.uuid4().hex}", monkeypatch)
    with pytest.raises(HTTPException) as e:
        _proof(db_session, c, f"https://x.example/{uuid.uuid4().hex}", monkeypatch)
    assert e.value.status_code == 429


def test_unchecked_work_waits_for_the_merchant(db_session, monkeypatch):
    _, c = _bounty(db_session)
    r = _proof(db_session, c, f"https://x.example/{uuid.uuid4().hex}", monkeypatch)
    assert r["status"] == "pending_escrow" and r["auto_release_at"] is None


def test_checked_work_still_waits_for_the_merchant(db_session, monkeypatch):
    creator = f"creator_{uuid.uuid4().hex[:6]}"
    _, c = _bounty(db_session, marketer=creator)
    mn._get_or_create_reputation(creator, db_session).auto_approval_eligible = True  # top-tier creator
    db_session.commit()
    audit = {"score": 99, "recommendation": "approve", "summary": ""}
    r = _proof(db_session, c, f"https://x.example/{uuid.uuid4().hex}", monkeypatch, audit=audit)
    assert r["status"] == "pending_escrow" and r["auto_approved"] is False and r["auto_release_at"] is None
    assert _balance(db_session, creator) == 0.0


def test_stake_is_returned_without_a_bonus(db_session):
    creator = f"creator_{uuid.uuid4().hex[:6]}"
    b, c = _bounty(db_session, marketer=creator)
    c.stake_locked, c.stake_status = 1000.0, "locked"
    conv = BountyConversionDB(bounty_id=b.id, claim_id=c.id, customer_identifier="x", sale_amount=0.0,
                              payout_amount=2000.0, platform_fee=0.0, status="pending_escrow")
    db_session.add(conv)
    db_session.commit()
    review_conversion(conv.id, ReviewConversionRequest(requester_user_id="merchant_m", action="approve"), db_session)
    assert _balance(db_session, creator) == 3000.0  # 2,000 payout + 1,000 stake back, no +20%


def test_views_are_never_invented_or_paid(db_session):
    creator = f"creator_{uuid.uuid4().hex[:6]}"
    b, c = _bounty(db_session, marketer=creator, payout_type="per_1k_views")
    conv = BountyConversionDB(bounty_id=b.id, claim_id=c.id, customer_identifier="x", sale_amount=0.0,
                              payout_amount=0.0, platform_fee=0.0, status="pending_escrow",
                              proof_url="https://tiktok.com/@me/video/1")
    db_session.add(conv)
    db_session.commit()
    r = asyncio.run(sync_conversion_views(conv.id, RequesterOnly(requester_user_id=creator), db_session))
    assert r["ok"] is False and r["views_available"] is False
    db_session.refresh(b)
    assert b.escrow_remaining == 20000.0 and _balance(db_session, creator) == 0.0


def test_project_bounty_starts_unfunded():
    import inspect
    import routers.marketing_os as mos
    src = inspect.getsource(mos.create_marketing_project) if hasattr(mos, "create_marketing_project") else inspect.getsource(mos)
    assert "max(50000.0" not in src


def test_cash_on_delivery_code_is_not_accepted_blindly():
    from routers.attribution_capi import CodVerifyOtpRequest, verify_cod_delivery_otp
    with pytest.raises(HTTPException) as e:
        asyncio.run(verify_cod_delivery_otp(CodVerifyOtpRequest(user_id="u", order_id="o1", otp_code="1234")))
    assert e.value.status_code == 501


def test_conversions_api_without_token_is_not_a_success():
    from routers.attribution_capi import CapiDispatchEvent, execute_meta_capi_dispatch
    ev = CapiDispatchEvent(user_id="u", visitor_id="v", event_name="Purchase", event_id="e1", value=1.0)
    r = asyncio.run(execute_meta_capi_dispatch("", "", ev))
    assert r["status"] == "skipped" and r["events_received"] == 0


def test_test_mode_ads_show_no_numbers_and_tokens_stay_private():
    from routers.ads import _generate_sandbox_insights, _public_deployment
    ins = _generate_sandbox_insights("p1", "meta")
    assert ins["live_spend"] == 0 and ins["live_clicks"] == 0 and ins["test_mode"] is True
    assert "access_token" not in _public_deployment({"deploy_id": "d", "access_token": "secret"})


def test_store_sync_never_invents_data():
    from routers.store_connectors import _sync_google_calendar, _sync_hubspot, _sync_lemonsqueezy
    for r in (asyncio.run(_sync_lemonsqueezy("")), asyncio.run(_sync_hubspot("")),
              asyncio.run(_sync_google_calendar("primary", "x"))):
        assert r["success"] is False and r["customers"] == [] and r["total_revenue"] == 0.0


def test_store_webhook_only_updates_the_signing_merchant():
    import routers.store_connectors as sc
    app = FastAPI()
    app.include_router(sc.router, prefix="/store")
    client = TestClient(app)
    sc._store_connections[("m_a", "paystack")] = {"secret_key": "sk_live_aaaa", "order_count": 0, "total_revenue": 0.0}
    sc._store_connections[("m_b", "paystack")] = {"secret_key": "sk_live_bbbb", "order_count": 0, "total_revenue": 0.0}
    try:
        body = json.dumps({"event": "charge.success", "data": {"amount": 500000}}).encode()
        sig = hmac.new(b"sk_live_aaaa", body, hashlib.sha512).hexdigest()
        assert client.post("/store/paystack/webhook", content=body).status_code == 401
        assert client.post("/store/paystack/webhook", content=body,
                           headers={"x-paystack-signature": sig}).status_code == 200
        assert sc._store_connections[("m_a", "paystack")]["order_count"] == 1
        assert sc._store_connections[("m_b", "paystack")]["order_count"] == 0

        sc._store_connections[("m_s", "stripe")] = {"webhook_secret": "whsec_x", "order_count": 0, "total_revenue": 0.0}
        sbody = json.dumps({"type": "charge.succeeded", "data": {"object": {"amount": 1000}}}).encode()
        ts = int(time.time())
        v1 = hmac.new(b"whsec_x", f"{ts}.".encode() + sbody, hashlib.sha256).hexdigest()
        assert client.post("/store/stripe/webhook", content=sbody,
                           headers={"stripe-signature": f"t={ts},v1=bad"}).status_code == 401
        assert client.post("/store/stripe/webhook", content=sbody,
                           headers={"stripe-signature": f"t={ts},v1={v1}"}).status_code == 200
        assert sc._store_connections[("m_s", "stripe")]["order_count"] == 1
    finally:
        for k in [("m_a", "paystack"), ("m_b", "paystack"), ("m_s", "stripe")]:
            sc._store_connections.pop(k, None)
