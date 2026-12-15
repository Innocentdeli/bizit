"""Creators start without review: 2 jobs at a time while new, and untouched jobs go back to Find work."""
import asyncio
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

from routers.marketing_os import (
    CLAIM_WINDOW_DAYS, ClaimGigRequest, WorkOrderGigDB, WorkforceTalentDB, claim_work_order_gig,
    release_stale_claims,
)


def _talent(db):
    t = WorkforceTalentDB(name="Ada", email=f"ada-{uuid.uuid4().hex[:6]}@example.com", role="Video creator")
    db.add(t); db.commit(); return t


def _gig(db, **kw):
    g = WorkOrderGigDB(project_id="p_" + uuid.uuid4().hex[:6], user_id="m1", title="Video", role_needed="Video creator",
                       brief="b", budget=9000.0, deadline="2027-01-01", status=kw.pop("status", "open"), **kw)
    db.add(g); db.commit(); return g


def _claim(db, gig, t):
    return asyncio.run(claim_work_order_gig(gig.id, ClaimGigRequest(talent_id=t.id, talent_email=t.email), db))


def test_new_creator_holds_two_jobs(db_session):
    t = _talent(db_session)
    a, b, c = _gig(db_session), _gig(db_session), _gig(db_session)
    assert _claim(db_session, a, t)["status"] == "claimed"
    assert _claim(db_session, b, t)["status"] == "claimed"
    with pytest.raises(HTTPException) as e:
        _claim(db_session, c, t)
    assert e.value.status_code == 409 and "2 jobs" in e.value.detail
    # re-claiming a job they already hold is fine
    assert _claim(db_session, a, t)["status"] == "claimed"
    assert db_session.get(WorkOrderGigDB, a.id).claimed_at is not None


def test_experienced_creator_holds_more(db_session):
    t = _talent(db_session)
    for _ in range(3):
        _gig(db_session, status="merchant_approved", assigned_talent_id=t.id)
    gigs = [_gig(db_session) for _ in range(3)]
    for g in gigs:
        assert _claim(db_session, g, t)["status"] == "claimed"


def test_untouched_job_is_released_after_window(db_session):
    t = _talent(db_session)
    now = datetime.utcnow()
    stale = _gig(db_session, status="in_progress", assigned_talent_id=t.id, claimed_at=now - timedelta(days=CLAIM_WINDOW_DAYS + 1))
    fresh = _gig(db_session, status="in_progress", assigned_talent_id=t.id, claimed_at=now - timedelta(days=1))
    delivered = _gig(db_session, status="in_progress", assigned_talent_id=t.id, deliverable_url="https://x",
                     claimed_at=now - timedelta(days=30))
    legacy = _gig(db_session, status="in_progress", assigned_talent_id=t.id)  # taken before the rule: no claimed_at
    released = release_stale_claims(db_session, now); db_session.commit()
    assert released >= 1
    s = db_session.get(WorkOrderGigDB, stale.id)
    assert s.status == "open" and s.assigned_talent_id is None and s.claimed_at is None
    assert db_session.get(WorkOrderGigDB, fresh.id).assigned_talent_id == t.id
    assert db_session.get(WorkOrderGigDB, delivered.id).assigned_talent_id == t.id
    lg = db_session.get(WorkOrderGigDB, legacy.id)
    assert lg.assigned_talent_id == t.id and lg.claimed_at is not None  # clock starts now, not released
