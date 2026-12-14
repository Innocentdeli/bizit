"""
The 14-day review rule: reminders on day 3, 7 and 12; on day 14 a tracked sale the
merchant agreed to the term for is paid, anything else goes to MoniGrot's review team,
and the merchant can't start new creator work until the team has decided.
"""
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

import routers.review_queue as rq
from routers.marketing_network import (
    BountyClaimDB,
    BountyConversionDB,
    CampaignBountyDB,
    CreateBountyRequest,
    DistributorWalletDB,
    NetworkNotificationDB,
    ReviewConversionRequest,
    create_bounty,
    process_auto_releases,
    review_conversion,
)
from routers.marketing_os import MarketingProjectDB, WorkOrderGigDB
from routers.review_queue import DecideReviewRequest, decide_review, has_overdue_reviews, list_review_queue


def _merchant():
    return f"merchant_{uuid.uuid4().hex[:8]}"


def _bounty(db, merchant, terms=True, escrow=10000.0):
    b = CampaignBountyDB(
        id=f"bounty_{uuid.uuid4().hex[:8]}", user_id=merchant, title="Sneakers",
        category="fashion", payout_type="per_sale", payout_amount=2500.0, is_percentage=False,
        escrow_total=escrow, escrow_remaining=escrow, currency="NGN",
        destination_url="https://shop.example", status="active",
        deadline_terms_accepted_at=datetime.utcnow() if terms else None,
    )
    db.add(b)
    creator = f"creator_{uuid.uuid4().hex[:8]}"
    c = BountyClaimDB(id=f"claim_{uuid.uuid4().hex[:8]}", bounty_id=b.id, marketer_id=creator,
                      tracking_code=f"SHOE-{uuid.uuid4().hex[:6].upper()}")
    db.add(c)
    db.commit()
    return b, c


def _conv(db, bounty, claim, days_waiting, method="store_webhook:shopify", **over):
    conv = BountyConversionDB(
        bounty_id=bounty.id, claim_id=claim.id, customer_identifier="sha256:x", sale_amount=30000.0,
        payout_amount=2500.0, verification_method=method, status="pending_escrow",
        review_started_at=datetime.utcnow() - timedelta(days=days_waiting), **over,
    )
    db.add(conv)
    db.commit()
    return conv


def _gig(db, merchant, days_waiting):
    project = MarketingProjectDB(
        id=f"proj_{uuid.uuid4().hex[:8]}", user_id=merchant, title="Launch", objective_type="sales",
        target_count=10, budget_total=100000.0, deadline="2027-01-31",
    )
    db.add(project)
    gig = WorkOrderGigDB(
        project_id=project.id, user_id=merchant, title="Launch video", role_needed="Video Producer",
        brief="30s vertical video", budget=20000.0, deadline="2027-01-31", status="ai_approved",
        deliverable_url="https://example.com/video", review_started_at=datetime.utcnow() - timedelta(days=days_waiting),
    )
    db.add(gig)
    db.commit()
    return gig


def _balance(db, user_id):
    db.expire_all()
    w = db.query(DistributorWalletDB).filter(DistributorWalletDB.user_id == user_id).first()
    return (w.cleared_balance or 0.0) if w else 0.0


def _titles(db, user_id):
    return [n.title for n in db.query(NetworkNotificationDB).filter(NetworkNotificationDB.user_id == user_id).all()]


@pytest.fixture
def admin(monkeypatch):
    monkeypatch.setenv("PLATFORM_ADMIN_EMAILS", "ops@monigrot.com")
    monkeypatch.setattr(rq, "_user_email", lambda _db, uid: "ops@monigrot.com" if uid == "admin_1" else "someone@else.com")
    return "admin_1"


def test_reminders_on_day_3_7_and_12_only_once_each(db_session):
    m = _merchant()
    b, c = _bounty(db_session, m)
    conv = _conv(db_session, b, c, days_waiting=4)
    process_auto_releases(db_session)
    process_auto_releases(db_session)
    db_session.refresh(conv)
    assert conv.reminders_sent == 1 and conv.status == "pending_escrow"
    assert _titles(db_session, m).count("Work waiting for your review") == 1

    conv.review_started_at = datetime.utcnow() - timedelta(days=12, hours=1)
    db_session.commit()
    process_auto_releases(db_session)
    db_session.refresh(conv)
    assert conv.reminders_sent == 3
    last = db_session.query(NetworkNotificationDB).filter(NetworkNotificationDB.user_id == m).order_by(
        NetworkNotificationDB.created_at.desc()).first()
    assert "paid automatically" in last.message  # the final reminder says what happens next
    assert _balance(db_session, c.marketer_id) == 0.0


def test_tracked_sale_is_paid_on_day_14_when_merchant_agreed(db_session):
    m = _merchant()
    b, c = _bounty(db_session, m, terms=True)
    conv = _conv(db_session, b, c, days_waiting=14.1)
    res = process_auto_releases(db_session)
    db_session.refresh(conv)
    db_session.refresh(b)
    assert conv.status == "released" and conv.decided_by == "deadline"
    assert _balance(db_session, c.marketer_id) == 2500.0
    assert b.escrow_remaining == 7500.0
    assert res["processed"] >= 1
    assert "Sale paid automatically" in _titles(db_session, m)
    assert not has_overdue_reviews(db_session, m)


def test_bounty_without_the_term_goes_to_the_team_instead(db_session):
    m = _merchant()
    b, c = _bounty(db_session, m, terms=False)
    conv = _conv(db_session, b, c, days_waiting=15)
    process_auto_releases(db_session)
    db_session.refresh(conv)
    assert conv.status == "pending_escrow" and conv.admin_review_at is not None
    assert _balance(db_session, c.marketer_id) == 0.0


def test_submitted_work_goes_to_the_team_never_paid_by_the_clock(db_session):
    m = _merchant()
    b, c = _bounty(db_session, m, terms=True)
    conv = _conv(db_session, b, c, days_waiting=20, method="proof_submission", proof_url="https://tiktok.com/v/1")
    process_auto_releases(db_session)
    process_auto_releases(db_session)
    db_session.refresh(conv)
    assert conv.status == "pending_escrow" and conv.admin_review_at is not None
    assert _balance(db_session, c.marketer_id) == 0.0
    assert _titles(db_session, m).count("Sent to MoniGrot's review team") == 1
    assert has_overdue_reviews(db_session, m)


def test_gigs_always_go_to_the_team(db_session):
    m = _merchant()
    gig = _gig(db_session, m, days_waiting=15)
    process_auto_releases(db_session)
    db_session.refresh(gig)
    assert gig.status == "ai_approved" and gig.admin_review_at is not None
    assert has_overdue_reviews(db_session, m)


def test_overdue_merchant_cannot_post_new_bounty(db_session):
    m = _merchant()
    b, c = _bounty(db_session, m)
    _conv(db_session, b, c, days_waiting=3, method="proof_submission", admin_review_at=datetime.utcnow())
    req = CreateBountyRequest(user_id=m, title="New", category="fashion", payout_type="per_sale", payout_amount=1000.0, destination_url="https://shop.example",
                              accept_review_deadline=True)
    with pytest.raises(HTTPException) as e:
        create_bounty(req, db_session)
    assert e.value.status_code == 409


def test_new_bounty_needs_the_term_accepted(db_session):
    m = _merchant()
    base = dict(user_id=m, title="New", category="fashion", payout_type="per_sale", payout_amount=1000.0, destination_url="https://shop.example")
    with pytest.raises(HTTPException) as e:
        create_bounty(CreateBountyRequest(**base), db_session)
    assert e.value.status_code == 400
    r = create_bounty(CreateBountyRequest(**base, accept_review_deadline=True), db_session)
    assert db_session.get(CampaignBountyDB, r["bounty_id"]).deadline_terms_accepted_at is not None


def test_merchant_can_still_decide_while_in_the_queue(db_session):
    m = _merchant()
    b, c = _bounty(db_session, m)
    conv = _conv(db_session, b, c, days_waiting=15, method="proof_submission", admin_review_at=datetime.utcnow())
    review_conversion(conv.id, ReviewConversionRequest(requester_user_id=m, action="approve"), db_session)
    db_session.refresh(conv)
    assert conv.status == "released" and conv.decided_by == "merchant"
    assert not has_overdue_reviews(db_session, m)


def test_only_platform_admins_see_the_queue(db_session, admin):
    with pytest.raises(HTTPException) as e:
        list_review_queue("not_admin", db_session)
    assert e.value.status_code == 403


def test_admin_list_and_approve_pays_creator(db_session, admin):
    m = _merchant()
    b, c = _bounty(db_session, m)
    conv = _conv(db_session, b, c, days_waiting=15, method="proof_submission", admin_review_at=datetime.utcnow())
    ids = [i["id"] for i in list_review_queue(admin, db_session)["items"]]
    assert conv.id in ids
    decide_review("conversion", conv.id, DecideReviewRequest(requester_user_id=admin, action="approve"), db_session)
    db_session.refresh(conv)
    assert conv.status == "released" and conv.decided_by == f"admin:{admin}" and conv.dispute_status == "admin_decided"
    assert _balance(db_session, c.marketer_id) == 2500.0
    with pytest.raises(HTTPException) as e:  # can't be decided twice
        decide_review("conversion", conv.id, DecideReviewRequest(requester_user_id=admin, action="approve"), db_session)
    assert e.value.status_code == 409


def test_admin_reject_needs_a_reason_and_is_final(db_session, admin):
    m = _merchant()
    b, c = _bounty(db_session, m)
    conv = _conv(db_session, b, c, days_waiting=15, method="proof_submission", admin_review_at=datetime.utcnow())
    with pytest.raises(HTTPException):
        decide_review("conversion", conv.id, DecideReviewRequest(requester_user_id=admin, action="reject"), db_session)
    decide_review("conversion", conv.id, DecideReviewRequest(requester_user_id=admin, action="reject", notes="Wrong product"), db_session)
    db_session.refresh(conv)
    assert conv.status == "rejected" and conv.dispute_status == "admin_decided"
    assert _balance(db_session, c.marketer_id) == 0.0


def test_undecided_appeal_lands_in_the_queue(db_session, admin):
    m = _merchant()
    b, c = _bounty(db_session, m)
    conv = _conv(db_session, b, c, days_waiting=1, method="proof_submission", dispute_status="pending_review")
    conv.status = "rejected"
    db_session.commit()
    item = next(i for i in list_review_queue(admin, db_session)["items"] if i["id"] == conv.id)
    assert item["reason"] == "appeal"
    decide_review("conversion", conv.id, DecideReviewRequest(requester_user_id=admin, action="approve"), db_session)
    db_session.refresh(conv)
    assert conv.status == "released"


def test_admin_approves_a_gig(db_session, admin):
    m = _merchant()
    gig = _gig(db_session, m, days_waiting=15)
    gig.admin_review_at = datetime.utcnow()
    db_session.commit()
    decide_review("gig", gig.id, DecideReviewRequest(requester_user_id=admin, action="approve"), db_session)
    db_session.refresh(gig)
    assert gig.status == "merchant_approved" and gig.decided_by == f"admin:{admin}"
    assert not has_overdue_reviews(db_session, m)
