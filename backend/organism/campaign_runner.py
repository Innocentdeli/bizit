"""
Campaign runner: carries out each campaign's plan, one real step at a time.

Every step maps to something the system can actually do or check:
  fund_bounty    the creator bounty has money in it (merchant adds it)
  hire_creators  every job has a creator (creators take them)
  review_work    every job's work is approved (creator delivers, merchant approves)
  promoter_deal  the merchant has a BizitPay promoter deal (promoters are paid per sale; no budget)
  email_customers  Grot writes an email to the merchant's CRM contacts; the web app sends it once
                 the merchant approves (never to anyone who unsubscribed)
  facebook_post  Grot writes a post for the merchant's connected Facebook Page; posted once approved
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
import os
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger("organism.campaign_runner")

STEP_TITLES = {
    "fund_bounty": "Add money for creator sales",
    "hire_creators": "Get creators for the jobs",
    "review_work": "Review the creators' work",
    "promoter_deal": "Let promoters sell it for you",
    "email_customers": "Email your customers",
    "facebook_post": "Post on your Facebook Page",
    "launch_ads": "Run ads",
    "optimize": "Check results and adjust",
}
FINISHED = ("done", "skipped")
# "google_search" is the planner's id; "google_ads"/"tiktok_ads" are kept for older plans.
AD_CHANNELS = ("meta_ads", "google_search", "google_ads", "tiktok_ads")
PLATFORM_FOR_CHANNEL = {"meta_ads": "meta", "google_search": "google", "google_ads": "google", "tiktok_ads": "tiktok"}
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
    from routers.marketing_os import PROMOTER_DEAL_OBJECTIVES
    if project.objective_type in PROMOTER_DEAL_OBJECTIVES and (project.budget_currency or "NGN").upper() == "NGN":
        kinds.append("promoter_deal")
    kinds += ["email_customers", "facebook_post"]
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
        platforms = [r[0] for r in rows]
    except Exception:
        return []
    # Google ads can't be created without the platform's developer token.
    if not os.getenv("GOOGLE_ADS_DEVELOPER_TOKEN", "").strip():
        platforms = [p for p in platforms if p != "google"]
    return platforms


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


# ── Free steps: promoter deal, email, Facebook post ──────────────────────────

MESSAGE_KINDS = ("email_customers", "facebook_post")


# Workspace roles that may use customers / marketing channels (the web app's src/lib/workspace-access.ts).
CUSTOMER_ROLES = ("admin", "sales_agent")
CHANNEL_ROLES = ("admin", "media_buyer")


def _merchant_workspace(db: Session, user_id: str, roles: tuple) -> Optional[str]:
    """The merchant's active workspace, only if they own it or are an active member whose role is in `roles`."""
    try:
        with db.begin_nested():
            row = db.execute(text(
                'SELECT w.id FROM "User" u JOIN "Workspace" w ON w.id = u."activeWorkspaceId" '
                'WHERE u.id = :u AND (w."ownerId" = :u OR EXISTS (SELECT 1 FROM "WorkspaceMember" m '
                'WHERE m."workspaceId" = w.id AND m."userId" = :u AND m.status = \'active\' AND m.role = ANY(:roles)))'
            ), {"u": user_id, "roles": list(roles)}).first()
        return row[0] if row else None
    except Exception:
        return None


def email_recipient_count(db: Session, user_id: str) -> int:
    """CRM contacts the web app would email for this merchant: has an email, hasn't unsubscribed."""
    ws = _merchant_workspace(db, user_id, CUSTOMER_ROLES)
    scope = ('("workspaceId" = :ws OR ("workspaceId" IS NULL AND "assigneeId" = :u))' if ws
             else '"assigneeId" = :u')
    try:
        with db.begin_nested():
            row = db.execute(text(
                f'SELECT count(*) FROM "Lead" WHERE email IS NOT NULL AND email <> \'\' '
                f'AND "emailOptOut" = false AND {scope}'
            ), {"u": user_id, "ws": ws}).first()
        return min(int(row[0] or 0), 2000) if row else 0
    except Exception:
        return 0


def facebook_page_connected(db: Session, user_id: str) -> bool:
    ws = _merchant_workspace(db, user_id, CHANNEL_ROLES)
    if not ws:
        return False
    try:
        with db.begin_nested():
            row = db.execute(text(
                'SELECT 1 FROM "MarketingChannelConnection" WHERE "workspaceId" = :ws AND platform = \'meta_facebook\' '
                'AND status = \'connected\' AND "apiSecret" IS NOT NULL LIMIT 1'
            ), {"ws": ws}).first()
        return bool(row)
    except Exception:
        return False


async def _promoter_deal(db: Session, project, step) -> bool:
    from organism import bizitpay
    from organism.promoter_deal_results import _merchant_link
    link_id = _merchant_link(db, project.user_id)
    if not link_id:
        return _set(step, "waiting", "Connect BizitPay in Settings, then create a promoter deal so promoters can sell for you.", "merchant")
    if not bizitpay.configured():
        return False
    try:
        deals = await bizitpay.list_merchant_deals(link_id) or []
    except Exception as e:
        logger.info(f"[runner] promoter deals for {project.user_id}: {e}")
        return False
    live = [d for d in deals if isinstance(d, dict) and d.get("isActive")]
    if live:
        return _set(step, "done", "Your promoter deal is live. Promoters earn a share of each paid sale.")
    return _set(step, "waiting", "Create a promoter deal under Hire → Promoter deals. Promoters earn a share of each paid sale; it doesn't use this budget.", "merchant")


async def _draft_message(project, kind: str, recipients: int) -> Optional[Dict[str, str]]:
    """Grot's draft. None if the AI is unavailable (tried again next cycle)."""
    from routers.marketing_os import gemini
    link = project.destination_url
    if kind == "email_customers":
        prompt = (f"Write a short email from a small business to its own customers about: '{project.title}'.\n"
                  "Start with 'Hi {{first_name}},'. Plain text, 3 to 6 short sentences. "
                  f"End by asking them to visit {link}.\n"
                  'Respond with JSON only: {"subject": "<max 70 characters>", "body": "<the email>"}')
    else:
        prompt = (f"Write one short Facebook Page post for a small business about: '{project.title}'.\n"
                  f"1 to 3 sentences, friendly, then the link {link} on its own line.\n"
                  'Respond with JSON only: {"text": "<the post, max 400 characters>"}')
    try:
        draft = await gemini.generate_reasoning(
            prompt,
            system_instruction=("You write clear, honest marketing for Nigerian small businesses. Never make up prices, "
                                "discounts, stock levels, deadlines or claims the business didn't give you."),
            thinking_level="TACTICAL",
        )
    except Exception as e:
        logger.info(f"[runner] draft failed: {e}")
        return None
    if not isinstance(draft, dict) or "error" in draft:
        return None
    if kind == "email_customers":
        subject = str(draft.get("subject") or "").strip()[:70]
        body = str(draft.get("body") or "").strip()[:1500]
        if not subject or not body:
            return None
        if link and link not in body:
            body += f"\n\n{link}"
        return {"subject": subject, "body": body}
    post = str(draft.get("text") or "").strip()[:450]
    if not post:
        return None
    if link and link not in post:
        post += f"\n{link}"
    return {"text": post}


async def _message_step(db: Session, project, step, kind: str) -> bool:
    """email_customers / facebook_post: Grot writes it, the merchant approves, the web app sends it."""
    from routers.marketing_os import ApprovalGateDB, _gate_details
    what = "email" if kind == "email_customers" else "post"
    latest = db.query(ApprovalGateDB).filter(
        ApprovalGateDB.project_id == project.id, ApprovalGateDB.action_type == kind,
    ).order_by(ApprovalGateDB.created_at.desc()).first()
    if latest:
        details = _gate_details(latest) or {}
        if latest.status == "pending_merchant":
            err = details.get("last_error")
            note = f"Grot wrote your {what}. Read it and approve it under Approvals."
            if err:
                note = f"Your {what} wasn't sent: {err} Approve it again when that's fixed."
            return _set(step, "waiting", note, "merchant")
        if latest.status == "approved" and latest.consumed_at:
            return _set(step, "done", str(details.get("result") or ("Sent." if what == "email" else "Posted.")))
        if latest.status == "approved":
            if latest.reviewed_at and datetime.utcnow() - latest.reviewed_at > timedelta(minutes=30):
                # The send never reported back: hand it back rather than leave it hanging.
                details.pop("sending_at", None)
                details["last_error"] = "It didn't finish sending."
                latest.details = json.dumps(details)
                latest.status, latest.decided_by, latest.reviewed_at = "pending_merchant", None, None
                return _set(step, "waiting", f"Your {what} wasn't sent: it didn't finish sending. Approve it again to retry.", "merchant")
            return _set(step, "waiting", f"Approved. Sending your {what}.", None)
        return _set(step, "skipped", f"You chose not to send this {what}.")

    if kind == "email_customers":
        recipients = email_recipient_count(db, project.user_id)
        if recipients == 0:
            return _set(step, "skipped", "No customers with an email address in your CRM yet. Add them and Grot will write to them.")
    else:
        recipients = 0
        if not facebook_page_connected(db, project.user_id):
            return _set(step, "skipped", "Connect your Facebook Page under Grow → Posts and Grot will write a post for you.")
    if not project.destination_url:
        return _set(step, "waiting", f"Add the link where customers should go (your shop or WhatsApp) so Grot can write your {what}.", "merchant")

    draft = await _draft_message(project, kind, recipients)
    if not draft:
        return _set(step, "waiting", f"Grot is writing your {what}.", None)
    if kind == "email_customers":
        title = f"Send an email to {recipients:,} customer{'s' if recipients != 1 else ''}"
        description = (f"Grot wrote this email for '{project.title}'. It goes to your CRM contacts with an email "
                       f"address, except anyone who unsubscribed.\n\nSubject: {draft['subject']}\n\n{draft['body']}")
        details = {"subject": draft["subject"], "body": draft["body"], "segment": "all_contacts", "recipients": recipients}
    else:
        title = "Post on your Facebook Page"
        description = f"Grot wrote this post for '{project.title}':\n\n{draft['text']}"
        details = {"text": draft["text"]}
    db.add(ApprovalGateDB(project_id=project.id, user_id=project.user_id, title=title, action_type=kind,
                          description=description, cost_amount=0.0, risk_level="low", status="pending_merchant",
                          details=json.dumps(details)))
    _notify(db, project.user_id, f"Grot wrote your {what}", f"Read the {what} for '{project.title}' and approve it to send it.")
    return _set(step, "waiting", f"Grot wrote your {what}. Read it and approve it under Approvals.", "merchant")


# ── Runner ───────────────────────────────────────────────────────────────────

def _stage_for(steps) -> str:
    """Keep the old stage field in step with the plan (older screens still read it)."""
    current = next((s for s in steps if s.status not in FINISHED and s.kind != "optimize"), None)
    if current is None:
        return "OPTIMIZE"
    return {"fund_bounty": "RESOURCE", "hire_creators": "RESOURCE", "review_work": "CREATE",
            "promoter_deal": "RESOURCE", "launch_ads": "EXECUTE"}.get(current.kind, "EXECUTE")


async def advance_project(db: Session, project) -> int:
    """Check and move every step of one campaign. Returns how many steps changed."""
    from organism.campaign_learning import learn
    from routers.marketing_os import _progress_pct, measure_project

    steps = ensure_plan(db, project)
    changed = 0
    for step in steps:
        if step.status in FINISHED and step.kind not in ("launch_ads",) + MESSAGE_KINDS:
            # launch_ads can still finish later (an ad launched from the Ads tab after a "no");
            # email/post steps skipped for a missing contact list or Page start once those are added
            continue
        if step.status == "done" and step.kind in MESSAGE_KINDS:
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
        elif step.kind == "promoter_deal":
            changed += await _promoter_deal(db, project, step)
        elif step.kind in MESSAGE_KINDS:
            changed += await _message_step(db, project, step, step.kind)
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
