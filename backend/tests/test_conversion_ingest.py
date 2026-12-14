"""
Sale attribution from store webhooks (/network/conversions/ingest): only the bounty owner's
webhook can attribute, each order counts once, and nothing is paid until the merchant
approves it, or the 14-day rule settles it (see test_review_deadlines.py).
"""
import uuid
from datetime import datetime, timedelta

import pytest

from routers.marketing_network import (
    BountyClaimDB,
    BountyConversionDB,
    CampaignBountyDB,
    DistributorWalletDB,
    IngestConversionRequest,
    ingest_conversion,
    process_auto_releases,
)


def _bounty(db, **over):
    b = CampaignBountyDB(
        id=f"bounty_{uuid.uuid4().hex[:8]}", user_id="merchant_1", title="Sneakers",
        category="fashion", payout_type="per_sale", payout_amount=2500.0, is_percentage=False,
        escrow_total=10000.0, escrow_remaining=10000.0, currency="NGN",
        destination_url="https://shop.example", status="active",
    )
    for k, v in over.items():
        setattr(b, k, v)
    db.add(b)
    code = f"SHOE-{uuid.uuid4().hex[:6].upper()}"
    c = BountyClaimDB(id=f"claim_{uuid.uuid4().hex[:8]}", bounty_id=b.id, marketer_id="creator_1", tracking_code=code)
    db.add(c)
    db.commit()
    return b, c


def _ingest(db, code, order="ORDER-1", merchant="merchant_1", **over):
    req = IngestConversionRequest(
        merchant_user_id=merchant, tracking_code=code, order_reference=order,
        sale_amount=over.pop("sale_amount", 35000.0), customer_identifier="Buyer@Example.com", platform="shopify", **over,
    )
    return ingest_conversion(req, db)


def _wallet_balance(db, user_id):
    w = db.query(DistributorWalletDB).filter(DistributorWalletDB.user_id == user_id).first()
    return (w.cleared_balance or 0.0) if w else 0.0


def test_records_pending_sale_without_paying(db_session):
    b, c = _bounty(db_session)
    before = _wallet_balance(db_session, "creator_1")
    r = _ingest(db_session, c.tracking_code)
    assert r["attributed"] is True and r["status"] == "pending_escrow" and r["duplicate"] is False
    assert r["payout_amount"] == 2500.0 and r["distributor_user_id"] == "creator_1"
    conv = db_session.get(BountyConversionDB, r["conversion_id"])
    assert conv.platform_fee == 0.0  # creator gets 100%; fee was paid on top at deposit
    assert conv.customer_identifier.startswith("sha256:") and "example" not in conv.customer_identifier
    assert conv.auto_release_at is None  # never paid automatically
    db_session.refresh(b)
    assert b.escrow_remaining == 10000.0  # nothing deducted until release
    assert _wallet_balance(db_session, "creator_1") == before


def test_same_order_counts_once(db_session):
    _, c = _bounty(db_session)
    first = _ingest(db_session, c.tracking_code, order="ORD-9")
    again = _ingest(db_session, c.tracking_code, order="ORD-9")
    assert again["duplicate"] is True and again["conversion_id"] == first["conversion_id"]
    assert db_session.query(BountyConversionDB).filter(BountyConversionDB.order_reference == "ORD-9").count() == 1


def test_another_merchants_webhook_cannot_attribute(db_session):
    _, c = _bounty(db_session)
    r = _ingest(db_session, c.tracking_code, merchant="merchant_2")
    assert r == {"ok": True, "attributed": False, "reason": "not_this_merchants_bounty"}


@pytest.mark.parametrize("over,reason", [
    ({"tracking_code": "NOPE"}, "unknown_tracking_code"),
])
def test_unknown_code(db_session, over, reason):
    r = ingest_conversion(IngestConversionRequest(merchant_user_id="merchant_1", order_reference="o", **over), db_session)
    assert r["reason"] == reason


def test_self_referral_and_wrong_type_and_currency(db_session):
    _, c = _bounty(db_session)
    c.marketer_id = "merchant_1"
    db_session.commit()
    assert _ingest(db_session, c.tracking_code)["reason"] == "self_referral"

    _, c2 = _bounty(db_session, payout_type="per_1k_views")
    assert _ingest(db_session, c2.tracking_code)["reason"] == "bounty_not_paid_per_sale"

    _, c3 = _bounty(db_session)
    assert _ingest(db_session, c3.tracking_code, currency="USD")["reason"] == "currency_mismatch"


def test_percentage_payout_needs_a_sale_amount(db_session):
    _, c = _bounty(db_session, is_percentage=True, payout_amount=10.0)
    assert _ingest(db_session, c.tracking_code, sale_amount=0)["reason"] == "sale_amount_required"
    assert _ingest(db_session, c.tracking_code, order="o2", sale_amount=35000)["payout_amount"] == 3500.0


def test_pending_sales_reserve_escrow_and_underfunded_sales_never_auto_pay(db_session):
    b, c = _bounty(db_session, escrow_remaining=5000.0)
    assert _ingest(db_session, c.tracking_code, order="a")["status"] == "pending_escrow"
    assert _ingest(db_session, c.tracking_code, order="b")["status"] == "pending_escrow"
    third = _ingest(db_session, c.tracking_code, order="c")
    assert third["status"] == "insufficient_escrow" and third["auto_release_at"] is None


def test_after_3_days_the_merchant_is_reminded_once_and_nothing_pays(db_session):
    from routers.marketing_network import NetworkNotificationDB as NotificationDB
    b, c = _bounty(db_session)
    r = _ingest(db_session, c.tracking_code, order="late")
    conv = db_session.get(BountyConversionDB, r["conversion_id"])
    conv.created_at = datetime.utcnow() - timedelta(hours=73)
    conv.review_started_at = conv.created_at
    conv.auto_release_at = datetime.utcnow() - timedelta(minutes=1)  # an older row scheduled the old way
    db_session.commit()
    before = _wallet_balance(db_session, "creator_1")

    first = process_auto_releases(db_session)
    second = process_auto_releases(db_session)

    db_session.refresh(conv)
    db_session.refresh(b)
    assert conv.status == "pending_escrow" and conv.auto_release_at is None and conv.review_reminded_at
    assert _wallet_balance(db_session, "creator_1") == before
    assert b.escrow_remaining == 10000.0
    assert first["reminded"] >= 1 and second["reminded"] == 0
    assert db_session.query(NotificationDB).filter(
        NotificationDB.user_id == "merchant_1", NotificationDB.title == "Work waiting for your review").count() >= 1
