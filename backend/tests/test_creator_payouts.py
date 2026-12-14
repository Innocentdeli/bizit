"""
Creator payouts through BizitPay: the balance is taken once, BizitPay is asked to pay it
(deal -> fund from MoniGrot's balance -> release), a definitive refusal before paying puts the
money back, an outage is retried, and money that reached escrow is never refunded twice.
"""
import asyncio
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

import routers.marketing_network as mn
from organism import bizitpay
from routers.marketing_network import (
    DistributorWalletDB,
    LinkBizitpayRequest,
    NetworkPayoutDB,
    WithdrawRequest,
    advance_payout,
    link_bizitpay_account,
    process_pending_payouts,
    request_withdrawal,
)


class FakeBizitpay:
    """Mimics the partner API's deal state machine."""

    def __init__(self):
        self.deals = {}
        self.fail = {}  # step -> BizitpayError to raise once
        self.calls = []

    def _maybe_fail(self, step):
        err = self.fail.pop(step, None)
        if err:
            raise err

    async def get_provider(self, bid):
        return {"BZ-ADA": {"bizitpayId": "BZ-ADA", "name": "Ada", "canReceivePayments": True},
                "BZ-NEW": {"bizitpayId": "BZ-NEW", "name": "New", "canReceivePayments": False}}.get(bid)

    async def get_payout_deal(self, ref):
        self.calls.append("get")
        return self.deals.get(ref)

    async def create_payout_deal(self, ref, bid, amount, currency):
        self.calls.append("create")
        self._maybe_fail("create")
        self.deals[ref] = {"id": f"deal-{ref}", "partnerReference": ref,
                           "milestones": [{"id": f"ms-{ref}", "status": "pending", "amount": amount}]}
        return self.deals[ref]

    def _by_deal(self, deal_id):
        return next(d for d in self.deals.values() if d["id"] == deal_id)

    async def fund_from_balance(self, deal_id, ms_id):
        self.calls.append("fund")
        self._maybe_fail("fund")
        d = self._by_deal(deal_id)
        d["milestones"][0]["status"] = "funded"
        return d

    async def release(self, deal_id, ms_id):
        self.calls.append("release")
        self._maybe_fail("release")
        d = self._by_deal(deal_id)
        d["milestones"][0]["status"] = "released"
        return d


@pytest.fixture
def fake(monkeypatch):
    f = FakeBizitpay()
    for name in ("get_provider", "get_payout_deal", "create_payout_deal", "fund_from_balance", "release"):
        monkeypatch.setattr(bizitpay, name, getattr(f, name))
    monkeypatch.setattr(bizitpay, "configured", lambda: True)
    monkeypatch.setattr(mn, "network_payouts_enabled", lambda: True)
    return f


def _creator(db, balance=10000.0, bizitpay_id="BZ-ADA"):
    uid = f"creator_{uuid.uuid4().hex[:8]}"
    db.add(DistributorWalletDB(user_id=uid, cleared_balance=balance, pending_balance=0.0,
                               total_withdrawn=0.0, bizitpay_id=bizitpay_id))
    db.commit()
    return uid


def _wallet(db, uid):
    db.expire_all()
    return db.query(DistributorWalletDB).filter(DistributorWalletDB.user_id == uid).first()


def _withdraw(db, uid, amount=5000.0):
    return asyncio.run(request_withdrawal(WithdrawRequest(user_id=uid, amount=amount), db))


def test_payout_is_paid_through_bizitpay(db_session, fake):
    uid = _creator(db_session)
    r = _withdraw(db_session, uid)
    assert r["status"] == "released" and r["ok"] is True
    assert r["net_amount"] == 4900.0  # creator pays BizitPay's 2%
    w = _wallet(db_session, uid)
    assert w.cleared_balance == 5000.0 and w.total_withdrawn == 5000.0
    assert fake.calls == ["get", "create", "fund", "get", "release"]


def test_refusal_before_paying_returns_the_money(db_session, fake):
    uid = _creator(db_session)
    fake.fail["fund"] = bizitpay.BizitpayError(400, "Insufficient wallet balance")
    r = _withdraw(db_session, uid)
    assert r["status"] == "failed" and r["ok"] is False
    w = _wallet(db_session, uid)
    assert w.cleared_balance == 10000.0 and (w.total_withdrawn or 0) == 0.0


def test_outage_is_retried_without_returning_or_double_paying(db_session, fake):
    uid = _creator(db_session)
    fake.fail["create"] = bizitpay.BizitpayError(503, "unreachable")
    r = _withdraw(db_session, uid)
    assert r["status"] == "reserved"
    assert _wallet(db_session, uid).cleared_balance == 5000.0  # still taken, not refunded

    p = db_session.query(NetworkPayoutDB).filter(NetworkPayoutDB.id == r["payout_id"]).first()
    p.updated_at = datetime.utcnow() - timedelta(minutes=5)
    db_session.commit()
    asyncio.run(process_pending_payouts(db_session))
    db_session.expire_all()
    p = db_session.query(NetworkPayoutDB).filter(NetworkPayoutDB.id == r["payout_id"]).first()
    assert p.status == "released"
    assert _wallet(db_session, uid).total_withdrawn == 5000.0
    assert fake.calls.count("create") == 2 and fake.calls.count("release") == 1


def test_money_in_escrow_is_never_refunded(db_session, fake):
    uid = _creator(db_session)
    fake.fail["release"] = bizitpay.BizitpayError(400, "Milestone is disputed")
    r = _withdraw(db_session, uid)
    assert r["status"] == "funded"
    assert _wallet(db_session, uid).cleared_balance == 5000.0  # it's in escrow for the creator


def test_finished_payout_is_left_alone(db_session, fake):
    uid = _creator(db_session)
    r = _withdraw(db_session, uid)
    fake.calls.clear()
    assert asyncio.run(advance_payout(db_session, r["payout_id"])) == "released"
    assert fake.calls == []


def test_withdrawal_needs_a_linked_account_and_enough_balance(db_session, fake):
    uid = _creator(db_session, bizitpay_id=None)
    with pytest.raises(HTTPException) as e:
        _withdraw(db_session, uid)
    assert e.value.status_code == 400
    uid2 = _creator(db_session, balance=100.0)
    with pytest.raises(HTTPException):
        _withdraw(db_session, uid2, amount=5000.0)
    with pytest.raises(HTTPException) as e:
        _withdraw(db_session, uid2, amount=50.0)  # below the minimum
    assert e.value.status_code == 400


def test_withdrawals_stay_off_while_paused(db_session, fake, monkeypatch):
    monkeypatch.setattr(mn, "network_payouts_enabled", lambda: False)
    uid = _creator(db_session)
    with pytest.raises(HTTPException) as e:
        _withdraw(db_session, uid)
    assert e.value.status_code == 503
    assert _wallet(db_session, uid).cleared_balance == 10000.0


def test_linking_checks_the_account_with_bizitpay(db_session, fake):
    uid = _creator(db_session, bizitpay_id=None)
    link = lambda bid: asyncio.run(link_bizitpay_account(LinkBizitpayRequest(user_id=uid, bizitpay_id=bid), db_session))
    with pytest.raises(HTTPException) as e:
        link("BZ-NOBODY")
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        link("BZ-NEW")
    assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        link("bad id!")
    assert e.value.status_code == 400
    assert link(" BZ-ADA ")["bizitpay_id"] == "BZ-ADA"
    assert _wallet(db_session, uid).bizitpay_id == "BZ-ADA"
