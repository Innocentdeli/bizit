"""
Gig (talent) payouts go through BizitPay, on the same pipeline as network payouts: the cleared
earnings are reserved once, BizitPay pays from MoniGrot's balance, a definitive refusal before
paying returns the reservation, and money that reached escrow is never returned.
"""
import asyncio
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

import routers.marketing_os as mo
from organism import bizitpay
from routers.marketing_network import NetworkPayoutDB, process_pending_payouts
from routers.marketing_os import (
    CreatorWithdrawRequest,
    LinkTalentBizitpayRequest,
    TalentPayoutAccountDB,
    WorkforceTalentDB,
    WorkOrderGigDB,
    get_creator_stats,
    link_talent_bizitpay_account,
    register_payout_account,
    withdraw_creator_earnings,
)
from tests.test_creator_payouts import FakeBizitpay


@pytest.fixture
def fake(monkeypatch):
    f = FakeBizitpay()
    for name in ("get_provider", "get_payout_deal", "create_payout_deal", "fund_from_balance", "release"):
        monkeypatch.setattr(bizitpay, name, getattr(f, name))
    monkeypatch.setattr(bizitpay, "configured", lambda: True)
    monkeypatch.setattr(mo, "network_payouts_enabled", lambda: True)
    return f


def _talent(db, earned=10000.0, bizitpay_id="BZ-ADA", withdrawn=0.0):
    tid = f"talent_{uuid.uuid4().hex[:10]}"
    email = f"{tid}@example.com"
    db.add(WorkforceTalentDB(id=tid, name="Ada", email=email, role="Designer"))
    db.add(WorkOrderGigDB(project_id="p1", user_id="merchant1", title="Logo", role_needed="Designer",
                          brief="b", budget=earned, deadline="soon", assigned_talent_id=tid,
                          status="merchant_approved"))
    if bizitpay_id is not None or withdrawn:
        db.add(TalentPayoutAccountDB(talent_id=tid, bizitpay_id=bizitpay_id, total_withdrawn=withdrawn))
    db.commit()
    return tid, email


def _withdrawn(db, tid):
    db.expire_all()
    acc = db.query(TalentPayoutAccountDB).filter(TalentPayoutAccountDB.talent_id == tid).first()
    return acc.total_withdrawn if acc else 0.0


def _withdraw(db, tid, email, amount=5000.0):
    return asyncio.run(withdraw_creator_earnings(tid, CreatorWithdrawRequest(amount=amount, requester_email=email), db))


def test_gig_earnings_are_paid_through_bizitpay(db_session, fake):
    tid, email = _talent(db_session)
    r = _withdraw(db_session, tid, email)
    assert r["status"] == "released" and r["ok"] is True
    assert r["net_amount"] == 4900.0 and r["remaining_balance"] == 5000.0
    assert _withdrawn(db_session, tid) == 5000.0
    p = db_session.query(NetworkPayoutDB).filter(NetworkPayoutDB.id == r["payout_id"]).first()
    assert p.source == "talent" and p.user_id == tid and p.bizitpay_id == "BZ-ADA"
    stats = asyncio.run(get_creator_stats(tid, db_session))
    assert stats["stats"]["cleared_balance"] == 5000.0


def test_refusal_before_paying_returns_the_reservation(db_session, fake):
    tid, email = _talent(db_session)
    fake.fail["fund"] = bizitpay.BizitpayError(400, "Insufficient wallet balance")
    r = _withdraw(db_session, tid, email)
    assert r["status"] == "failed" and r["ok"] is False and r["remaining_balance"] == 10000.0
    assert _withdrawn(db_session, tid) == 0.0


def test_outage_is_retried_by_the_scheduler(db_session, fake):
    tid, email = _talent(db_session)
    fake.fail["create"] = bizitpay.BizitpayError(503, "unreachable")
    r = _withdraw(db_session, tid, email)
    assert r["status"] == "reserved"
    assert _withdrawn(db_session, tid) == 5000.0  # still reserved, not returned
    p = db_session.query(NetworkPayoutDB).filter(NetworkPayoutDB.id == r["payout_id"]).first()
    p.updated_at = datetime.utcnow() - timedelta(minutes=5)
    db_session.commit()
    asyncio.run(process_pending_payouts(db_session))
    db_session.expire_all()
    assert db_session.query(NetworkPayoutDB).filter(NetworkPayoutDB.id == r["payout_id"]).first().status == "released"
    assert _withdrawn(db_session, tid) == 5000.0  # released does not count it twice


def test_money_in_escrow_is_never_returned(db_session, fake):
    tid, email = _talent(db_session)
    fake.fail["release"] = bizitpay.BizitpayError(400, "Milestone is disputed")
    r = _withdraw(db_session, tid, email)
    assert r["status"] == "funded"
    assert _withdrawn(db_session, tid) == 5000.0


def test_only_the_creator_can_withdraw_and_only_what_is_cleared(db_session, fake):
    tid, email = _talent(db_session)
    with pytest.raises(HTTPException) as e:
        _withdraw(db_session, tid, "someone@else.com")
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        _withdraw(db_session, tid, email, amount=20000.0)
    assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        _withdraw(db_session, tid, email, amount=50.0)  # below the minimum
    assert e.value.status_code == 400
    tid2, email2 = _talent(db_session, bizitpay_id=None)
    with pytest.raises(HTTPException) as e:
        _withdraw(db_session, tid2, email2)
    assert e.value.status_code == 400
    assert _withdrawn(db_session, tid) == 0.0


def test_withdrawals_stay_off_while_paused(db_session, fake, monkeypatch):
    monkeypatch.setattr(mo, "network_payouts_enabled", lambda: False)
    tid, email = _talent(db_session)
    with pytest.raises(HTTPException) as e:
        _withdraw(db_session, tid, email)
    assert e.value.status_code == 503


def test_linking_checks_ownership_and_the_account(db_session, fake):
    tid, email = _talent(db_session, bizitpay_id=None)
    link = lambda bid, who=email: asyncio.run(link_talent_bizitpay_account(
        tid, LinkTalentBizitpayRequest(bizitpay_id=bid, requester_email=who), db_session))
    with pytest.raises(HTTPException) as e:
        link("BZ-ADA", who="intruder@example.com")
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        link("BZ-NOBODY")
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        link("BZ-NEW")
    assert e.value.status_code == 400
    assert link(" BZ-ADA ")["bizitpay_id"] == "BZ-ADA"
    db_session.expire_all()
    assert db_session.query(TalentPayoutAccountDB).filter(TalentPayoutAccountDB.talent_id == tid).first().bizitpay_id == "BZ-ADA"


def test_bank_registration_is_retired_and_stats_never_show_someone_else(db_session, fake):
    with pytest.raises(HTTPException) as e:
        asyncio.run(register_payout_account("talent_x"))
    assert e.value.status_code == 410
    _talent(db_session)  # someone else exists
    with pytest.raises(HTTPException) as e:
        asyncio.run(get_creator_stats("talent_does_not_exist", db_session))
    assert e.value.status_code == 404
