"""
Organism Cycle 11 — campaign runner + scheduled posts.

The stage logic that used to live here (including an email sent to contact lists
without the merchant's approval) was replaced by organism/campaign_runner.py.
The notes below describe the old behaviour and are kept for history only.

Scans all active Marketing OS projects every cycle and:
  1. Flags projects stuck in a stage for > 72 hours with no progress
  2. Escalates stale Approval Gates pending for > 24 hours
  3. Marks completed projects where acquired_count >= target_count
  4. Auto-advances projects through RESOURCE -> CREATE stage when all gigs are assigned
  5. Auto-advances projects through CREATE -> APPROVE when all gigs are submitted
  6. In EXECUTE, autonomously schedules the field-marketing task and dispatches the
     retention email (if a recipient list is on file), then advances to MEASURE
  7. Fires any social/email channel dispatches whose scheduled_for time has passed
  8. Logs all actions to OrganismActivity
"""

import json
import logging
import time
from datetime import datetime, timedelta
from sqlalchemy.orm import Session

from database.database import SessionLocal
from database.models import OrganismActivity

logger = logging.getLogger("organism.cycle11")

STAGE_ORDER = ["GOAL", "ANALYZE", "STRATEGIZE", "PLAN", "RESOURCE", "CREATE", "APPROVE", "EXECUTE", "MEASURE", "OPTIMIZE"]
STAGE_TIMEOUT_HOURS = {
    "GOAL": 24, "ANALYZE": 24, "STRATEGIZE": 24,
    "PLAN": 48, "RESOURCE": 48, "CREATE": 72,
    "APPROVE": 24, "EXECUTE": 168, "MEASURE": 48, "OPTIMIZE": 72,
}


def _log_project_activity(db: Session, action: str, detail: str, project_title: str,
                           impact: str = "medium", autonomous: bool = True):
    """
    Persist an Organism activity record for a marketing_os project. Marketing OS
    projects aren't tied to a Business row, so business_id stays null and the
    project title is carried in business_name for display purposes.
    """
    activity = OrganismActivity(
        timestamp=time.time(),
        cycle="11",
        business_id=None,
        business_name=project_title,
        action=action,
        detail=detail,
        impact=impact,
        status="DONE",
        autonomous=autonomous,
    )
    db.add(activity)


def _parse_when(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        return None


async def _fire_due_scheduled_posts(db: Session) -> int:
    """Flags social posts whose time has come. No social account is connected to
    this path, so nothing is published; the post is marked for the merchant to post."""
    from routers.marketing_os import ChannelDispatchDB

    now = datetime.utcnow()
    due = db.query(ChannelDispatchDB).filter(
        ChannelDispatchDB.channel == "social_media", ChannelDispatchDB.status == "scheduled"
    ).all()
    fired = 0
    for post in due:
        when = _parse_when(post.scheduled_for)
        if when and when <= now:
            post.status = "needs_manual_post"
            fired += 1
            _log_project_activity(
                db, "POST READY TO PUBLISH",
                f"'{post.subject or 'Untitled post'}' is due. It hasn't been published because no social "
                "account is connected here, so please post it yourself.",
                post.project_id, impact="low",
            )
    return fired


async def run_project_stage_monitor():
    """Every 10 minutes: move each campaign's plan forward (organism/campaign_runner.py),
    then flag social posts whose time has come."""
    from organism.campaign_runner import run_campaign_runner
    try:
        await run_campaign_runner()
    except Exception as e:
        logger.error(f"[Cycle 11] campaign runner error: {e}")

    db: Session = SessionLocal()
    try:
        fired = await _fire_due_scheduled_posts(db)
        db.commit()
        if fired:
            logger.info(f"[Cycle 11] {fired} scheduled posts ready to publish")
    except Exception as e:
        logger.error(f"[Cycle 11] Error: {e}")
        db.rollback()
    finally:
        db.close()
