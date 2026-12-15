"""
Learning loop: compares what each source really costs per customer with the
campaign's limit, and turns that into the next step.

  - an ad that spends without bringing customers  -> an approval to stop it
  - an ad that brings customers well under the limit -> an approval to run more of it
    (a new ad_launch approval: spending more always needs the merchant)
  - creators bringing customers cheaply while the bounty runs low -> a nudge to add money

Runs at most every 6 hours per campaign, from the campaign runner. Only uses
measured numbers (organism.measure via routers.marketing_os.measure_project).
Everything it writes is shown to merchants, so it uses plain words.
"""
import json
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

logger = logging.getLogger("organism.campaign_learning")

LEARN_EVERY = timedelta(hours=6)
# A source is judged only after it has spent at least this many times the cost-per-customer limit.
JUDGE_AFTER_LIMITS = 2.0
POOR_RATIO = 1.5    # costs more than 1.5x the limit per customer
GOOD_RATIO = 0.8    # costs at most 0.8x the limit per customer
GOOD_MIN_CUSTOMERS = 3


def _money(amount: float, currency: Optional[str]) -> str:
    from organism.review_deadline import money
    return money(amount or 0.0, currency)


def verdict(spent: float, customers: float, limit: float) -> str:
    """too_early | no_results | poor | good | ok"""
    if limit <= 0 or spent < limit * JUDGE_AFTER_LIMITS:
        return "too_early"
    if customers <= 0:
        return "no_results"
    per = spent / customers
    if per > limit * POOR_RATIO:
        return "poor"
    if customers >= GOOD_MIN_CUSTOMERS and per <= limit * GOOD_RATIO:
        return "good"
    return "ok"


def _learning(project) -> Dict[str, Any]:
    try:
        data = json.loads(project.learning_json) if project.learning_json else {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def learning_dict(project) -> Optional[Dict[str, Any]]:
    data = _learning(project)
    if not data:
        return None
    return {"updated_at": data.get("updated_at"), "summary": data.get("summary"), "sources": data.get("sources", [])}


def _open_gate(db: Session, project_id: str, action_type: str, key: str, value: str) -> bool:
    from routers.marketing_os import ApprovalGateDB, _gate_details
    for g in db.query(ApprovalGateDB).filter(
        ApprovalGateDB.project_id == project_id, ApprovalGateDB.action_type == action_type,
        # waiting for the merchant, or approved (by them or Grot) and not carried out yet
        (ApprovalGateDB.status == "pending_merchant")
        | ((ApprovalGateDB.status == "approved") & ApprovalGateDB.consumed_at.is_(None)),
    ).all():
        if (_gate_details(g) or {}).get(key) == value:
            return True
    return False


async def learn(db: Session, project, step) -> bool:
    """Update the optimize step. Returns True if the step changed."""
    from organism.campaign_runner import _set
    from routers.marketing_os import AD_PLATFORMS, AdDeploymentDB, measure_project

    deps = db.query(AdDeploymentDB).filter(AdDeploymentDB.project_id == project.id).all()
    results = measure_project(db, project)
    anything = results["spent"]["total"] > 0 or results["customers"]["total"] > 0
    if not anything:
        return _set(step, "pending", "Starts once money is being spent.")

    data = _learning(project)
    last = data.get("updated_at")
    if last:
        try:
            if datetime.utcnow() - datetime.fromisoformat(last) < LEARN_EVERY:
                return _set(step, "running", data.get("summary") or step.note)
        except ValueError:
            pass

    limit = project.cac_ceiling or 0.0
    cur = project.budget_currency
    sources: List[Dict[str, Any]] = []
    actions: List[str] = []
    scaled = set(data.get("scaled", []))

    for d in deps:
        if not d.metrics_synced_at:
            continue
        label = AD_PLATFORMS.get(d.platform, d.platform)
        v = verdict(d.spend or 0.0, d.conversions or 0.0, limit)
        sources.append({"source": f"Ads on {label}", "spent": round(d.spend or 0.0, 2),
                        "customers": int(round(d.conversions or 0.0)), "verdict": v})
        if d.status == "stopped":
            continue
        if v in ("no_results", "poor") and not _open_gate(db, project.id, "ad_pause", "deployment_id", d.id):
            _ask_to_stop_ad(db, project, d, label, v, cur, limit)
            actions.append(f"suggested stopping the ad on {label}")
        elif v == "good" and d.id not in scaled and _ask_to_run_more(db, project, d, label):
            scaled.add(d.id)
            actions.append(f"suggested running more ads on {label}")

    cr_spent, cr_customers = results["spent"]["creators"], results["customers"]["creators"]
    if cr_spent > 0 or cr_customers > 0:
        v = verdict(cr_spent, cr_customers, limit)
        sources.append({"source": "Creators", "spent": round(cr_spent, 2), "customers": cr_customers, "verdict": v})
        if v == "good" and _nudge_bounty_top_up(db, project, data):
            data["bounty_nudged_at"] = datetime.utcnow().isoformat()
            actions.append("suggested adding money for creators")

    best = min((s for s in sources if s["customers"] > 0), key=lambda s: s["spent"] / s["customers"], default=None)
    if best:
        summary = (f"{best['source']} bring customers most cheaply: {_money(best['spent'] / best['customers'], cur)} each "
                   f"(your limit is {_money(limit, cur)}).")
    elif any(s["verdict"] == "too_early" for s in sources) or not sources:
        summary = "Too early to tell what works best. Checking again as results come in."
    else:
        summary = "No customers yet from the money spent so far."
    if actions:
        summary += " Grot " + ", and ".join(actions) + ": see Approvals."
    elif _has_open_suggestion(db, project.id):
        summary += " A suggestion is waiting for you under Approvals."

    data.update({"updated_at": datetime.utcnow().isoformat(), "summary": summary, "sources": sources, "scaled": sorted(scaled)})
    project.learning_json = json.dumps(data)
    return _set(step, "running", summary)


def _has_open_suggestion(db: Session, project_id: str) -> bool:
    from routers.marketing_os import ApprovalGateDB
    return db.query(ApprovalGateDB.id).filter(
        ApprovalGateDB.project_id == project_id,
        ApprovalGateDB.status == "pending_merchant",
        (ApprovalGateDB.action_type == "ad_pause") | ApprovalGateDB.title.like("Run more ads on %"),
    ).first() is not None


def _ask_to_stop_ad(db: Session, project, dep, label: str, v: str, cur: Optional[str], limit: float) -> None:
    from routers.marketing_os import ApprovalGateDB
    spent = _money(dep.spend or 0.0, cur)
    if v == "no_results":
        why = f"It has spent {spent} and hasn't brought a customer yet."
    else:
        each = _money((dep.spend or 0.0) / max(dep.conversions or 1.0, 1.0), cur)
        why = f"It has spent {spent} at {each} per customer, above your limit of {_money(limit, cur)}."
    gate = ApprovalGateDB(
        project_id=project.id, user_id=project.user_id,
        title=f"Stop the ad on {label}",
        action_type="ad_pause",
        description=f"{why} Stopping it saves the rest of its budget. This doesn't cost anything.",
        cost_amount=0.0, risk_level="low", status="pending_merchant",
        details=json.dumps({"deployment_id": dep.id, "platform": dep.platform,
                            "platform_campaign_id": dep.platform_campaign_id}),
    )
    db.add(gate)
    db.flush()  # sessions don't autoflush; later checks in this pass must see it
    from organism.autonomy import maybe_auto_approve
    maybe_auto_approve(db, gate, cur)


def _ask_to_run_more(db: Session, project, dep, label: str) -> bool:
    """A new ad_launch approval copying the winning ad, within the budget left. False if there's no room."""
    from organism.campaign_runner import _ad_days
    from routers.marketing_os import (
        ApprovalGateDB, _gate_details, ad_budget_committed, measure_project, spend_outside_ads,
    )
    original = db.query(ApprovalGateDB).filter(ApprovalGateDB.id == dep.gate_id).first()
    details = dict(_gate_details(original) or {}) if original else {}
    if not details:
        return False
    results = measure_project(db, project)
    left = (project.budget_total or 0.0) - spend_outside_ads(results) - ad_budget_committed(db, project.id)
    days = min(_ad_days(project), 30)
    daily = min(dep.approved_daily_budget or 0.0, left / days if days else 0.0)
    if daily < max(1.0, (dep.approved_daily_budget or 0.0) * 0.25):
        return False
    daily = round(daily, 2)
    amount = round(daily * days, 2)
    cur = project.budget_currency or "NGN"
    details.update({"daily_budget": daily, "days": days, "campaign_name": f"{project.title} (more)"[:120]})
    gate = ApprovalGateDB(
        project_id=project.id, user_id=project.user_id,
        title=f"Run more ads on {label}",
        action_type="ad_launch",
        description=(f"Your ad on {label} brings customers well under your limit. Run the same ad again: up to "
                     f"{cur} {daily:,.0f} a day for {days} days ({cur} {amount:,.0f} in total), billed to your ad account."),
        cost_amount=amount, risk_level="high", status="pending_merchant",
        details=json.dumps(details),
    )
    db.add(gate)
    db.flush()
    from organism.autonomy import maybe_auto_approve
    maybe_auto_approve(db, gate, cur)
    return True


def _nudge_bounty_top_up(db: Session, project, data: Dict[str, Any]) -> bool:
    """Tell the merchant when creators work well but the bounty money is running low (at most weekly)."""
    from routers.marketing_network import CampaignBountyDB, _create_notification
    last = data.get("bounty_nudged_at")
    if last:
        try:
            if datetime.utcnow() - datetime.fromisoformat(last) < timedelta(days=7):
                return False
        except ValueError:
            pass
    bounty = db.query(CampaignBountyDB).filter(CampaignBountyDB.project_id == project.id).first()
    if not bounty or (bounty.payout_amount or 0) <= 0:
        return False
    if (bounty.escrow_remaining or 0.0) >= 3 * bounty.payout_amount:
        return False
    _create_notification(
        db=db, user_id=project.user_id, role="merchant", notif_type="info",
        title="Creators are working well",
        message=(f"Creators on '{project.title}' bring customers under your limit, but the bounty money is "
                 f"running low. Add more so they can keep going."),
    )
    return True
