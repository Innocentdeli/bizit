"""
Campaign runner: carries out each campaign's plan, one real step at a time.

Every step maps to something the system can actually do or check:
  fund_bounty    the creator bounty has money in it (merchant adds it)
  hire_creators  every job has a creator (creators take them)
  review_work    every job's work is approved (creator delivers, merchant approves)
  launch_ads     an ad is running: the runner prepares the ad request itself when an
                 ad account is connected and it knows where customers should go;
                 the merchant approves it (nothing spends without that approval)
  optimize       results are checked and the plan adjusted (campaign_learning)

The runner runs every 10 minutes (organism/scheduler.py). It never spends money
and never approves anything: steps that need the merchant wait for them.
Step notes are shown to merchants, so they use plain words only.
"""
import json
import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger("organism.campaign_runner")

STEP_TITLES = {
    "fund_bounty": "Add money for creator sales",
    "hire_creators": "Get creators for the jobs",
    "review_work": "Review the creators' work",
    "launch_ads": "Run ads",
    "optimize": "Check results and adjust",
}
FINISHED = ("done", "skipped")
AD_CHANNELS = ("meta_ads", "google_ads", "tiktok_ads")
PLATFORM_FOR_CHANNEL = {"meta_ads": "meta", "google_ads": "google", "tiktok_ads": "tiktok"}
MIN_AD_DAYS, DEFAULT_AD_DAYS = 7, 30


# ── Plan ─────────────────────────────────────────────────────────────────────

def _strategy(project) -> Dict[str, Any]:
    try:
        data = json.loads(project.strategy_plan) if project.strategy_plan else {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def ad_budget_in_plan(project) -> float:
    """What the plan set aside for paid ads (Facebook/Instagram, Google, TikTok)."""
    mix = _strategy(project).get("channel_mix") or []
    total = 0.0
    for ch in mix:
        if isinstance(ch, dict) and ch.get("channel") in AD_CHANNELS:
            try:
                total += float(ch.get("budget") or 0)
            except (TypeError, ValueError):
                pass
    return round(total, 2)


def ensure_plan(db: Session, project) -> List[Any]:
    """Create the plan steps for a campaign that doesn't have them yet (older campaigns included)."""
    from routers.marketing_os import PlanStepDB, WorkOrderGigDB
    from routers.marketing_network import CampaignBountyDB

    steps = db.query(PlanStepDB).filter(PlanStepDB.project_id == project.id).order_by(PlanStepDB.position).all()
    if steps:
        return steps
    kinds: List[str] = []
    if db.query(CampaignBountyDB.id).filter(CampaignBountyDB.project_id == project.id).first():
        kinds.append("fund_bounty")
    if db.query(WorkOrderGigDB.id).filter(WorkOrderGigDB.project_id == project.id).first():
        kinds += ["hire_creators", "review_work"]
    if ad_budget_in_plan(project) > 0:
        kinds.append("launch_ads")
    kinds.append("optimize")
    for i, kind in enumerate(kinds, start=1):
        db.add(PlanStepDB(project_id=project.id, position=i, kind=kind, title=STEP_TITLES[kind], status="pending"))
    db.flush()
    return db.query(PlanStepDB).filter(PlanStepDB.project_id == project.id).order_by(PlanStepDB.position).all()


def plan_step_dict(step) -> Dict[str, Any]:
    return {
        "id": step.id, "position": step.position, "kind": step.kind, "title": step.title,
        "status": step.status, "waiting_on": step.waiting_on, "note": step.note,
        "completed_at": step.completed_at.isoformat() if step.completed_at else None,
    }


def _set(step, status: str, note: Optional[str] = None, waiting_on: Optional[str] = None) -> bool:
    """Update a step; True if anything changed."""
    changed = (step.status, step.note, step.waiting_on) != (status, note, waiting_on)
    if changed:
        step.status, step.note, step.waiting_on = status, note, waiting_on
        step.updated_at = datetime.utcnow()
        if status in FINISHED and not step.completed_at:
            step.completed_at = datetime.utcnow()
        if status not in FINISHED:
            step.completed_at = None
    return changed


# ── Step checks ──────────────────────────────────────────────────────────────

def _fund_bounty(db: Session, project, step) -> bool:
    from routers.marketing_network import CampaignBountyDB
    bounty = db.query(CampaignBountyDB).filter(CampaignBountyDB.project_id == project.id).first()
    if not bounty:
        return _set(step, "skipped", "No creator bounty for this campaign.")
    if (bounty.escrow_total or 0) > 0 or bounty.status in ("active", "exhausted"):
        return _set(step, "done", "Money added. Creators can promote your product.")
    if not bounty.destination_url:
        return _set(step, "waiting", "Add the link where customers should go (your shop or WhatsApp), then add money to the creator bounty.", "merchant")
    return _set(step, "waiting", "Add money to the creator bounty so creators can start promoting.", "merchant")


def _hire_creators(db: Session, project, step) -> bool:
    from routers.marketing_os import WorkOrderGigDB
    gigs = db.query(WorkOrderGigDB).filter(WorkOrderGigDB.project_id == project.id).all()
    if not gigs:
        return _set(step, "skipped", "No jobs for creators in this campaign.")
    taken = [g for g in gigs if g.assigned_talent_id or g.status != "open"]
    if len(taken) == len(gigs):
        return _set(step, "done", f"All {len(gigs)} jobs have a creator.")
    return _set(step, "waiting", f"{len(taken)} of {len(gigs)} jobs have a creator. Waiting for creators to take the rest.", "creators")


def _review_work(db: Session, project, step) -> bool:
    from routers.marketing_os import FINAL_GIG_STATUSES, WorkOrderGigDB
    gigs = db.query(WorkOrderGigDB).filter(WorkOrderGigDB.project_id == project.id).all()
    if not gigs:
        return _set(step, "skipped", "No jobs for creators in this campaign.")
    approved = [g for g in gigs if g.status in FINAL_GIG_STATUSES]
    ready = [g for g in gigs if g.status == "ai_approved"]
    if len(approved) == len(gigs):
        return _set(step, "done", f"All {len(gigs)} pieces of work approved.")
    if ready:
        return _set(step, "waiting", f"{len(ready)} ready for your review. {len(approved)} of {len(gigs)} approved.", "merchant")
    return _set(step, "waiting", f"{len(approved)} of {len(gigs)} approved. Waiting for creators to deliver.", "creators")


def connected_ad_platforms(db: Session, user_id: str) -> List[str]:
    """Ad accounts the merchant connected in the web app (same database)."""
    try:
        with db.begin_nested():  # a failure here must not undo the runner's other changes
            rows = db.execute(
                text('SELECT platform FROM "AdPlatformConnection" WHERE "userId" = :u AND status = \'active\''),
                {"u": user_id},
            ).fetchall()
        return [r[0] for r in rows]
    except Exception:
        return []


def _ad_days(project) -> int:
    try:
        left = (date.fromisoformat(str(project.deadline)[:10]) - date.today()).days
    except (TypeError, ValueError):
        left = DEFAULT_AD_DAYS
    from routers.marketing_os import MAX_AD_DAYS
    return max(MIN_AD_DAYS, min(MAX_AD_DAYS, left))


def _pick_platform(project, connected: List[str]) -> Optional[str]:
    """The connected platform the plan gave the most ad money to."""
    mix = [ch for ch in (_strategy(project).get("channel_mix") or []) if isinstance(ch, dict)]
    ranked = sorted((ch for ch in mix if ch.get("channel") in AD_CHANNELS),
                    key=lambda ch: float(ch.get("budget") or 0), reverse=True)
    for ch in ranked:
        platform = PLATFORM_FOR_CHANNEL[ch["channel"]]
        if platform in connected:
            return platform
    return connected[0] if connected else None


async def _draft_ad_copy(project) -> Dict[str, str]:
    """Headline and text for the ad. Falls back to a plain template if the AI is unavailable."""
    fallback = {"headline": project.title[:40], "body": f"{project.title}. Order today."[:125]}
    try:
        from routers.marketing_os import gemini
        draft = await gemini.generate_reasoning(
            f"Write one short ad for this campaign: '{project.title}' (goal: {project.objective_type}).\n"
            'Respond with JSON only: {"headline": "<max 40 characters>", "body": "<max 125 characters>"}',
            system_instruction="You write clear, honest ads for Nigerian small businesses. No made-up prices, discounts or claims.",
            thinking_level="TACTICAL",
        )
        headline = str(draft.get("headline") or "").strip()[:40]
        body = str(draft.get("body") or "").strip()[:125]
        if headline and body and "error" not in draft:
            return {"headline": headline, "body": body}
    except Exception as e:
        logger.info(f"[runner] ad copy fallback: {e}")
    return fallback


async def _launch_ads(db: Session, project, step) -> bool:
    from routers.marketing_os import (
        AD_PLATFORMS, AdDeploymentDB, AdLaunchRequest, ApprovalGateDB, request_ad_launch,
    )
    deps = db.query(AdDeploymentDB).filter(AdDeploymentDB.project_id == project.id).count()
    if deps:
        return _set(step, "done", "Your ad is set up on your ad account. Switch it on there when you're ready.")

    gates = db.query(ApprovalGateDB).filter(
        ApprovalGateDB.project_id == project.id, ApprovalGateDB.action_type == "ad_launch",
    ).order_by(ApprovalGateDB.created_at.desc()).all()
    if any(g.status == "pending_merchant" for g in gates):
        return _set(step, "waiting", "Your ad is ready. Approve it under Approvals to launch it.", "merchant")
    waiting = [g for g in gates if g.status == "approved" and not g.consumed_at]
    if waiting:
        from organism.autonomy import MAX_AUTO_ATTEMPTS
        if any(g.decided_by == "grot" and (g.auto_attempts or 0) < MAX_AUTO_ATTEMPTS for g in waiting):
            return _set(step, "waiting", "Grot approved your ad (under your limit) and is setting it up.", None)
        return _set(step, "waiting", "Approved. Open the Ads tab to finish launching it.", "merchant")
    if any(g.status == "rejected" for g in gates):
        return _set(step, "skipped", "You turned down the ad. You can still launch one from the Ads tab.")

    connected = connected_ad_platforms(db, project.user_id)
    if not connected:
        return _set(step, "waiting", "Connect an ad account in Settings so ads can run.", "merchant")
    if not project.destination_url:
        return _set(step, "waiting", "Add the link where customers should go (your shop or WhatsApp) so the ad can be prepared.", "merchant")

    platform = _pick_platform(project, connected)
    days = _ad_days(project)
    from routers.marketing_os import ad_budget_committed, measure_project, spend_outside_ads
    results = measure_project(db, project)
    left = (project.budget_total or 0.0) - spend_outside_ads(results) - ad_budget_committed(db, project.id)
    budget = min(ad_budget_in_plan(project), left)
    daily = round(budget / days, 2) if days else 0.0
    if daily < 1:
        return _set(step, "skipped", "There's no budget left for ads in this campaign.")

    copy = await _draft_ad_copy(project)
    req = AdLaunchRequest(
        requester_user_id=project.user_id, platform=platform, daily_budget=daily, days=days,
        objective="conversions", target_cac=project.cac_ceiling or 0.0, campaign_name=project.title,
        headline=copy["headline"], body=copy["body"], destination_url=project.destination_url,
        audience_countries=["NG"],
    )
    try:
        created = await request_ad_launch(project.id, req, db)
    except Exception as e:  # e.g. the budget changed under us; try again next cycle
        step.last_error = str(e)[:300]
        return _set(step, "waiting", "Preparing your ad. This can take a few minutes.", None)
    db.refresh(project)
    from organism.autonomy import maybe_auto_approve
    from routers.marketing_os import ApprovalGateDB
    gate = db.query(ApprovalGateDB).filter(ApprovalGateDB.id == created.get("gate_id")).first()
    if gate and maybe_auto_approve(db, gate, project.budget_currency):
        return _set(step, "waiting", f"Grot approved your ad on {AD_PLATFORMS[platform]} (under your limit) and is setting it up.", None)
    _notify(db, project.user_id, "Your ad is ready to approve",
            f"Grot prepared an ad on {AD_PLATFORMS[platform]} for '{project.title}'. Approve it to launch it.")
    return _set(step, "waiting", f"Your ad on {AD_PLATFORMS[platform]} is ready. Approve it under Approvals to launch it.", "merchant")


# ── Runner ───────────────────────────────────────────────────────────────────

def _stage_for(steps) -> str:
    """Keep the old stage field in step with the plan (older screens still read it)."""
    current = next((s for s in steps if s.status not in FINISHED and s.kind != "optimize"), None)
    if current is None:
        return "OPTIMIZE"
    return {"fund_bounty": "RESOURCE", "hire_creators": "RESOURCE", "review_work": "CREATE",
            "launch_ads": "EXECUTE"}.get(current.kind, "EXECUTE")


async def advance_project(db: Session, project) -> int:
    """Check and move every step of one campaign. Returns how many steps changed."""
    from organism.campaign_learning import learn
    from routers.marketing_os import _progress_pct, measure_project

    steps = ensure_plan(db, project)
    changed = 0
    for step in steps:
        if step.status in FINISHED and step.kind not in ("launch_ads",):
            # launch_ads can still finish later (an ad launched from the Ads tab after a "no")
            continue
        if step.kind == "fund_bounty":
            changed += _fund_bounty(db, project, step)
        elif step.kind == "hire_creators":
            changed += _hire_creators(db, project, step)
        elif step.kind == "review_work":
            changed += _review_work(db, project, step)
        elif step.kind == "launch_ads":
            if step.status == "skipped":
                from routers.marketing_os import AdDeploymentDB
                if db.query(AdDeploymentDB.id).filter(AdDeploymentDB.project_id == project.id).first():
                    changed += _set(step, "done", "Your ad is set up on your ad account.")
                continue
            changed += await _launch_ads(db, project, step)
        elif step.kind == "optimize":
            changed += await learn(db, project, step)

    from organism.promoter_deal_results import sync_promoter_sales
    changed += await sync_promoter_sales(db, project)
    results = measure_project(db, project)
    if _progress_pct(project, results) >= 100 and project.status == "active":
        project.status = "completed"
        for step in steps:
            if step.status not in FINISHED:
                _set(step, "done" if step.kind == "optimize" else "skipped", "Target reached.")
        _notify(db, project.user_id, "Campaign target reached",
                f"'{project.title}' has reached its target. Well done!")
        changed += 1
    project.current_stage = _stage_for(steps)
    return changed


def _notify(db: Session, user_id: str, title: str, message: str) -> None:
    try:
        from routers.marketing_network import _create_notification
        _create_notification(db=db, user_id=user_id, role="merchant", notif_type="info", title=title, message=message)
    except Exception as e:
        logger.info(f"[runner] notify skipped: {e}")


async def run_campaign_runner() -> Dict[str, int]:
    from database.database import SessionLocal
    from routers.marketing_os import MarketingProjectDB

    db = SessionLocal()
    moved = checked = 0
    try:
        ids = [p.id for p in db.query(MarketingProjectDB.id).filter(MarketingProjectDB.status == "active").all()]
        for pid in ids:
            project = db.query(MarketingProjectDB).filter(MarketingProjectDB.id == pid).with_for_update(skip_locked=True).first()
            if not project:
                continue
            try:
                moved += await advance_project(db, project)
                db.commit()
                checked += 1
            except Exception as e:
                db.rollback()
                logger.warning(f"[runner] project {pid}: {e}")
        if moved:
            logger.info(f"[runner] checked={checked} steps_changed={moved}")
        return {"checked": checked, "changed": moved}
    finally:
        db.close()
