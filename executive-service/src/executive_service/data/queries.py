"""Read-only business data access for the executive agents.

Every query is scoped to one merchant (user + active workspace, mirroring the
CRM's scoping) and returns aggregates only — customer emails/phones never
leave this module, so nothing personally identifying reaches the LLM.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from executive_service.config import get_settings
from executive_service.crypto import reveal
from executive_service.db.models import (
    AdDeploymentLog,
    AffiliatePartner,
    ApprovalGate,
    AttributionConversion,
    AutonomySettings,
    BusinessEconomics,
    Campaign,
    CampaignBounty,
    CampaignMetric,
    EmailCampaign,
    ExecutiveActionItem,
    ExecutiveOutcomeReview,
    ExecutiveSession,
    Lead,
    MarketingProject,
    Sequence,
    SequenceEnrollment,
    SovereignSmtpConfig,
    StoreConnection,
    StoreProduct,
    Task,
    User,
    VisitorTouchpoint,
    WhatsAppAccount,
    WhatsAppMessage,
    WorkOrderGig,
    Workspace,
)
from executive_service.domain.policy import AutonomyProfile
from executive_service.ids import utcnow

CLOSED_STAGES = ("Closed Won", "Closed Lost")


@dataclass(frozen=True)
class Scope:
    user_id: str
    workspace_id: str | None


def days_ago(n: int) -> datetime:
    return utcnow() - timedelta(days=n)


def r2(n: float | None) -> float:
    return round(float(n or 0), 2)


def pct(num: float, den: float) -> float | None:
    return round(num / den * 100, 2) if den > 0 else None


def ratio(num: float, den: float) -> float | None:
    return round(num / den, 2) if den > 0 else None


def clip(s: str | None, n: int) -> str | None:
    if not s:
        return None
    return s if len(s) <= n else s[:n] + "…"


def _json(s: str | None) -> dict[str, Any]:
    if not s:
        return {}
    try:
        v = json.loads(s)
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def lead_scope(scope: Scope) -> ColumnElement[bool]:
    if scope.workspace_id:
        return or_(
            Lead.workspace_id == scope.workspace_id,
            and_(Lead.workspace_id.is_(None), Lead.assignee_id == scope.user_id),
        )
    return Lead.assignee_id == scope.user_id


async def resolve_scope(db: AsyncSession, user_id: str) -> Scope:
    ws = await db.scalar(select(User.active_workspace_id).where(User.id == user_id))
    return Scope(user_id=user_id, workspace_id=ws)


# ─── Profile ─────────────────────────────────────────────────────────────────


async def business_profile(db: AsyncSession, scope: Scope) -> dict[str, Any]:
    user = await db.get(User, scope.user_id)
    ws = await db.get(Workspace, scope.workspace_id) if scope.workspace_id else None
    dna = _json(user.growth_dna_data if user else None)
    diag = _json(user.growth_diagnosis_data if user else None)
    metrics = {**(dna.get("uploadedDataSummary") or {}), **(dna.get("modelMetrics") or {})}
    metrics.pop("fileName", None)
    return {
        "businessName": clip(
            (ws.name if ws else None) or (user.business_name if user else None) or dna.get("businessName"), 120
        )
        or "Unnamed business",
        "category": clip(
            (ws.category if ws else None) or (user.business_category if user else None) or dna.get("category"), 80
        ),
        "businessModel": clip(dna.get("businessModel"), 40),
        "targetAudience": clip((ws.target_audience if ws else None) or dna.get("targetAudience"), 300),
        "website": clip(dna.get("websiteUrl"), 200),
        "growthGoal": clip(dna.get("growthGoal"), 40),
        "tagline": clip(user.tagline if user else None, 200),
        "brandTone": clip((ws.brand_tone if ws else None) or (user.brand_tone if user else None), 120),
        "valueProposition": clip(user.value_proposition if user else None, 500),
        "subscriptionTier": user.subscription_tier if user else None,
        "accountAgeDays": (utcnow() - user.created_at).days if user else None,
        "selfReportedMetrics": metrics or None,
        "priorDiagnosis": {
            "healthScore": diag.get("healthScore"),
            "primaryBottleneck": clip(diag.get("primaryBottleneck"), 160),
            "prescribedEngine": clip((diag.get("prescribedEngine") or {}).get("name"), 160),
        }
        if diag
        else None,
    }


# ─── Pipeline ────────────────────────────────────────────────────────────────


async def pipeline(db: AsyncSession, scope: Scope, *, detail: bool = False, stage: str | None = None) -> dict[str, Any]:
    where = lead_scope(scope)
    by_stage = (
        await db.execute(
            select(Lead.stage, func.count(), func.coalesce(func.sum(Lead.value), 0)).where(where).group_by(Lead.stage)
        )
    ).all()
    by_source = (await db.execute(select(Lead.source, func.count()).where(where).group_by(Lead.source))).all()
    won_by_source = {
        src: (n, v)
        for src, n, v in (
            await db.execute(
                select(Lead.source, func.count(), func.coalesce(func.sum(Lead.value), 0))
                .where(where, Lead.stage == "Closed Won")
                .group_by(Lead.source)
            )
        ).all()
    }
    last30 = await db.scalar(select(func.count()).select_from(Lead).where(where, Lead.created_at >= days_ago(30))) or 0
    prev30 = (
        await db.scalar(
            select(func.count())
            .select_from(Lead)
            .where(where, Lead.created_at >= days_ago(60), Lead.created_at < days_ago(30))
        )
        or 0
    )
    stale = (
        await db.scalar(
            select(func.count())
            .select_from(Lead)
            .where(where, Lead.stage.not_in(CLOSED_STAGES), Lead.updated_at < days_ago(14))
        )
        or 0
    )

    stages = [{"stage": s, "count": int(n), "value": r2(v)} for s, n, v in by_stage]
    total = sum(s["count"] for s in stages)
    won = next((s for s in stages if s["stage"] == "Closed Won"), {"count": 0, "value": 0.0})
    lost = next((s for s in stages if s["stage"] == "Closed Lost"), {"count": 0, "value": 0.0})
    open_ = [s for s in stages if s["stage"] not in CLOSED_STAGES]

    summary: dict[str, Any] = {
        "totalLeads": total,
        "openLeads": sum(s["count"] for s in open_),
        "openPipelineValue": r2(sum(s["value"] for s in open_)),
        "wonDeals": won["count"],
        "wonValue": won["value"],
        "lostDeals": lost["count"],
        "winRatePct": pct(won["count"], won["count"] + lost["count"]),
        "avgWonDealValue": ratio(won["value"], won["count"]),
        "newLeadsLast30d": last30,
        "newLeadsPrev30d": prev30,
        "newLeadGrowthPct": round((last30 - prev30) / prev30 * 100, 2) if prev30 else None,
        "staleOpenLeads14d": stale,
        "stages": stages,
        "sources": sorted(
            (
                {
                    "source": src or "unknown",
                    "leads": int(n),
                    "won": int(won_by_source.get(src, (0, 0))[0]),
                    "wonValue": r2(won_by_source.get(src, (0, 0))[1]),
                    "conversionPct": pct(won_by_source.get(src, (0, 0))[0], n),
                }
                for src, n in by_source
            ),
            key=lambda x: -int(x["leads"] or 0),
        )[:10],
    }
    if not detail:
        return summary

    stage_filter = Lead.stage == stage if stage else Lead.stage.not_in(CLOSED_STAGES)
    rows = (
        await db.execute(
            select(Lead.company, Lead.stage, Lead.value, Lead.source, Lead.updated_at)
            .where(where, stage_filter)
            .order_by(Lead.value.desc())
            .limit(12)
        )
    ).all()
    summary["topDeals"] = [
        {
            "company": clip(c, 80),
            "stage": s,
            "value": v,
            "source": src,
            "daysSinceUpdate": (utcnow() - u).days,
        }
        for c, s, v, src, u in rows
    ]
    return summary


# ─── Channels, campaigns & attribution ───────────────────────────────────────


async def channel_performance(
    db: AsyncSession, scope: Scope, *, days: int = 30, detail: bool = False
) -> dict[str, Any]:
    since = days_ago(days)
    rows = (
        await db.execute(
            select(
                Campaign.name,
                Campaign.platform,
                Campaign.status,
                Campaign.budget,
                func.coalesce(func.sum(CampaignMetric.spend), 0),
                func.coalesce(func.sum(CampaignMetric.revenue), 0),
                func.coalesce(func.sum(CampaignMetric.conversions), 0),
                func.coalesce(func.sum(CampaignMetric.clicks), 0),
                func.coalesce(func.sum(CampaignMetric.impressions), 0),
            )
            .outerjoin(CampaignMetric, and_(CampaignMetric.campaign_id == Campaign.id, CampaignMetric.date >= since))
            .where(Campaign.user_id == scope.user_id)
            .group_by(Campaign.id)
            .limit(100)
        )
    ).all()
    campaigns = [
        {
            "name": clip(n, 80),
            "platform": p,
            "status": st,
            "budget": b,
            "spend": r2(sp),
            "revenue": r2(rv),
            "conversions": int(cv),
            "roas": ratio(rv, sp),
            "cpa": ratio(sp, cv),
            "ctrPct": pct(cl, im),
            "cvrPct": pct(cv, cl),
        }
        for n, p, st, b, sp, rv, cv, cl, im in rows
    ]
    platforms: dict[str, dict[str, float]] = {}
    for c in campaigns:
        agg = platforms.setdefault(c["platform"], {"spend": 0.0, "revenue": 0.0, "conversions": 0.0, "campaigns": 0.0})
        agg["spend"] += c["spend"]
        agg["revenue"] += c["revenue"]
        agg["conversions"] += c["conversions"]
        agg["campaigns"] += 1
    spend = sum(c["spend"] for c in campaigns)
    revenue = sum(c["revenue"] for c in campaigns)
    conversions = sum(c["conversions"] for c in campaigns)

    attr_by_last = (
        await db.execute(
            select(
                AttributionConversion.last_touch_channel,
                func.count(),
                func.coalesce(func.sum(AttributionConversion.sale_amount), 0),
                func.coalesce(func.sum(AttributionConversion.net_profit), 0),
                func.coalesce(func.sum(AttributionConversion.ad_spend_attributed), 0),
            )
            .where(AttributionConversion.user_id == scope.user_id, AttributionConversion.created_at >= since)
            .group_by(AttributionConversion.last_touch_channel)
        )
    ).all()
    touch = (
        await db.execute(
            select(VisitorTouchpoint.channel, func.count())
            .where(VisitorTouchpoint.user_id == scope.user_id, VisitorTouchpoint.created_at >= since)
            .group_by(VisitorTouchpoint.channel)
        )
    ).all()
    deployments = (
        await db.scalars(
            select(AdDeploymentLog)
            .where(AdDeploymentLog.user_id == scope.user_id)
            .order_by(AdDeploymentLog.updated_at.desc())
            .limit(20)
        )
    ).all()

    paid: dict[str, Any] = {
        "campaigns": len(campaigns),
        "activeCampaigns": sum(1 for c in campaigns if c["status"] == "active"),
        "spend": r2(spend),
        "revenue": r2(revenue),
        "conversions": int(conversions),
        "blendedRoas": ratio(revenue, spend),
        "blendedCpa": ratio(spend, conversions),
        "byPlatform": [
            {
                "platform": p,
                "campaigns": int(a["campaigns"]),
                "spend": r2(a["spend"]),
                "revenue": r2(a["revenue"]),
                "roas": ratio(a["revenue"], a["spend"]),
                "cpa": ratio(a["spend"], a["conversions"]),
            }
            for p, a in platforms.items()
        ],
    }
    if detail:
        paid["campaignDetail"] = sorted(campaigns, key=lambda c: -c["spend"])[:15]

    return {
        "windowDays": days,
        "paidMedia": paid,
        "attribution": {
            "conversions": sum(int(n) for _, n, *_ in attr_by_last),
            "revenue": r2(sum(s for _, _, s, _, _ in attr_by_last)),
            "netProfit": r2(sum(p for _, _, _, p, _ in attr_by_last)),
            "byLastTouchChannel": sorted(
                (
                    {
                        "channel": ch or "unknown",
                        "conversions": int(n),
                        "revenue": r2(s),
                        "netProfit": r2(p),
                        "attributedAdSpend": r2(a),
                    }
                    for ch, n, s, p, a in attr_by_last
                ),
                key=lambda x: -x["revenue"],
            ),
            "touchpointsByChannel": sorted(
                ({"channel": ch, "touchpoints": int(n)} for ch, n in touch), key=lambda x: -x["touchpoints"]
            ),
        },
        "liveAdDeployments": [
            {
                "platform": d.platform,
                "campaignName": clip(d.campaign_name, 80),
                "status": d.status,
                "dailyBudget": d.daily_budget,
                "targetCac": d.target_cac,
                "liveCpa": d.live_cpa,
                "liveRoas": d.live_roas,
                "liveSpend": d.live_spend,
                "liveClicks": d.live_clicks,
            }
            for d in deployments
        ]
        if detail
        else {
            "count": len(deployments),
            "live": sum(1 for d in deployments if d.status == "live"),
            "lifetimeSpend": r2(sum(d.live_spend for d in deployments)),
        },
    }


# ─── Unit economics ──────────────────────────────────────────────────────────


async def unit_economics(db: AsyncSession, scope: Scope) -> dict[str, Any]:
    since = days_ago(30)
    econ = await db.scalar(select(BusinessEconomics).where(BusinessEconomics.user_id == scope.user_id))
    stores = (await db.scalars(select(StoreConnection).where(StoreConnection.user_id == scope.user_id))).all()
    a = (
        await db.execute(
            select(
                func.count(),
                func.coalesce(func.sum(AttributionConversion.sale_amount), 0),
                func.coalesce(func.sum(AttributionConversion.cogs_amount), 0),
                func.coalesce(func.sum(AttributionConversion.ad_spend_attributed), 0),
                func.coalesce(func.sum(AttributionConversion.bounty_paid), 0),
                func.coalesce(func.sum(AttributionConversion.delivery_fee), 0),
                func.coalesce(func.sum(AttributionConversion.net_profit), 0),
            ).where(AttributionConversion.user_id == scope.user_id, AttributionConversion.created_at >= since)
        )
    ).one()
    orders, sales, cogs, ad_spend, bounty, delivery, net = (float(x) for x in a)
    projects = (
        await db.scalars(
            select(MarketingProject)
            .where(MarketingProject.user_id == scope.user_id, MarketingProject.status != "completed")
            .limit(10)
        )
    ).all()
    bounties = (
        await db.execute(
            select(
                func.count(),
                func.coalesce(func.sum(CampaignBounty.escrow_remaining), 0),
                func.coalesce(func.sum(CampaignBounty.escrow_total), 0),
            ).where(CampaignBounty.user_id == scope.user_id, CampaignBounty.status == "active")
        )
    ).one()
    affiliates = (
        await db.execute(
            select(
                func.count(),
                func.coalesce(func.sum(AffiliatePartner.total_conversions), 0),
                func.coalesce(func.sum(AffiliatePartner.total_earnings), 0),
                func.coalesce(func.sum(AffiliatePartner.pending_payout), 0),
            ).where(AffiliatePartner.user_id == scope.user_id)
        )
    ).one()

    store_aov = next((s.avg_order_value for s in stores if s.avg_order_value > 0), 0.0)
    aov = (
        (econ.average_order_value if econ and econ.average_order_value else 0.0)
        or store_aov
        or (sales / orders if orders else 0.0)
    )
    margin = econ.gross_margin if econ else None
    variable = cogs + ad_spend + bounty + delivery
    return {
        "declared": {
            "grossMarginPct": r2(econ.gross_margin * 100),
            "averageOrderValue": econ.average_order_value,
            "targetCac": econ.target_cac,
            "customerLtv": econ.customer_ltv,
            "emailListSize": econ.email_list_size,
            "monthlyVisitors": econ.monthly_visitors,
            "primaryBottleneck": econ.primary_bottleneck,
        }
        if econ
        else None,
        "derived": {
            "ltvToCac": round(econ.customer_ltv / econ.target_cac, 2)
            if econ and econ.target_cac > 0 and econ.customer_ltv > 0
            else None,
            "ordersToRecoverTargetCac": round(econ.target_cac / (aov * margin), 2)
            if econ and econ.target_cac > 0 and aov > 0 and margin
            else None,
            "contributionMarginPct30d": round((sales - variable) / sales * 100, 2) if sales > 0 else None,
        },
        "attributed30d": {
            "orders": int(orders),
            "revenue": r2(sales),
            "cogs": r2(cogs),
            "adSpend": r2(ad_spend),
            "creatorAndAffiliatePayouts": r2(bounty),
            "deliveryFees": r2(delivery),
            "netProfit": r2(net),
        },
        "stores": [
            {
                "platform": s.platform,
                "status": s.status,
                "mrr": s.mrr,
                "totalRevenue": s.total_revenue,
                "orderCount": s.order_count,
                "customerCount": s.customer_count,
                "avgOrderValue": s.avg_order_value,
                "churnRatePct": s.churn_rate_pct,
                "productCount": s.product_count,
                "lastSyncedAt": s.last_synced_at.isoformat() if s.last_synced_at else None,
            }
            for s in stores
        ],
        "activeProjects": [
            {
                "title": clip(p.title, 80),
                "objectiveType": p.objective_type,
                "budgetTotal": p.budget_total,
                "budgetSpent": p.budget_spent,
                "budgetCurrency": p.budget_currency,
                "budgetUtilisationPct": pct(p.budget_spent, p.budget_total),
                "cacCeiling": p.cac_ceiling,
                "actualCac": p.actual_cac,
                "cacVsCeiling": round(p.actual_cac / p.cac_ceiling, 2)
                if p.cac_ceiling > 0 and p.actual_cac > 0
                else None,
                "acquiredCount": p.acquired_count,
                "targetCount": p.target_count,
                "deadline": p.deadline.date().isoformat(),
                "currentStage": p.current_stage,
            }
            for p in projects
        ],
        "bounties": {"active": int(bounties[0]), "escrowRemaining": r2(bounties[1]), "escrowTotal": r2(bounties[2])},
        "affiliates": {
            "partners": int(affiliates[0]),
            "conversions": int(affiliates[1]),
            "earningsPaid": r2(affiliates[2]),
            "pendingPayout": r2(affiliates[3]),
        },
    }


# ─── Messaging ───────────────────────────────────────────────────────────────


async def messaging_health(db: AsyncSession, scope: Scope, *, detail: bool = False) -> dict[str, Any]:
    since = days_ago(30)
    uid = scope.user_id
    email_by_status = dict(
        (
            await db.execute(
                select(EmailCampaign.status, func.count())
                .where(EmailCampaign.user_id == uid)
                .group_by(EmailCampaign.status)
            )
        )
        .tuples()
        .all()
    )
    sent, opens, clicks = (
        await db.execute(
            select(
                func.coalesce(func.sum(EmailCampaign.sent_count), 0),
                func.coalesce(func.sum(EmailCampaign.open_count), 0),
                func.coalesce(func.sum(EmailCampaign.click_count), 0),
            ).where(EmailCampaign.user_id == uid)
        )
    ).one()
    seq_rows = (
        await db.execute(
            select(Sequence.id, Sequence.name, Sequence.channel, Sequence.status, func.count(SequenceEnrollment.id))
            .outerjoin(SequenceEnrollment, SequenceEnrollment.sequence_id == Sequence.id)
            .where(Sequence.user_id == uid)
            .group_by(Sequence.id)
            .order_by(Sequence.updated_at.desc())
            .limit(15)
        )
    ).all()
    enroll_by_status = dict(
        (
            await db.execute(
                select(SequenceEnrollment.status, func.count())
                .join(Sequence, Sequence.id == SequenceEnrollment.sequence_id)
                .where(Sequence.user_id == uid)
                .group_by(SequenceEnrollment.status)
            )
        )
        .tuples()
        .all()
    )
    wa = await db.scalar(select(WhatsAppAccount).where(WhatsAppAccount.user_id == uid))
    by_dir = dict(
        (
            await db.execute(
                select(WhatsAppMessage.direction, func.count())
                .where(WhatsAppMessage.user_id == uid, WhatsAppMessage.created_at >= since)
                .group_by(WhatsAppMessage.direction)
            )
        )
        .tuples()
        .all()
    )
    ai_replies = (
        await db.scalar(
            select(func.count())
            .select_from(WhatsAppMessage)
            .where(
                WhatsAppMessage.user_id == uid,
                WhatsAppMessage.created_at >= since,
                WhatsAppMessage.direction == "outbound",
                WhatsAppMessage.sender_type == "ai_subagent",
            )
        )
        or 0
    )
    failed = (
        await db.scalar(
            select(func.count())
            .select_from(WhatsAppMessage)
            .where(
                WhatsAppMessage.user_id == uid, WhatsAppMessage.created_at >= since, WhatsAppMessage.status == "failed"
            )
        )
        or 0
    )
    recent = (
        await db.execute(
            select(WhatsAppMessage.customer_phone, WhatsAppMessage.direction, WhatsAppMessage.created_at)
            .where(WhatsAppMessage.user_id == uid, WhatsAppMessage.created_at >= days_ago(7))
            .order_by(WhatsAppMessage.created_at.desc())
            .limit(400)
        )
    ).all()
    last_by_thread: dict[str, tuple[str, datetime]] = {}
    for phone, direction, at in recent:
        last_by_thread.setdefault(phone, (direction, at))
    unanswered = sum(1 for d, at in last_by_thread.values() if d == "inbound" and utcnow() - at > timedelta(hours=1))
    outbound = int(by_dir.get("outbound", 0))

    smtp_verified = bool(
        await db.scalar(
            select(func.count())
            .select_from(SovereignSmtpConfig)
            .where(SovereignSmtpConfig.user_id == uid, SovereignSmtpConfig.is_verified.is_(True))
        )
    )
    email_ready = smtp_verified or get_settings().platform_email_enabled
    opted_out = (
        await db.scalar(select(func.count()).select_from(Lead).where(lead_scope(scope), Lead.email_opt_out.is_(True)))
        or 0
    )
    wa_token = reveal(wa.access_token) if wa else None

    email: dict[str, Any] = {
        "providerConnected": email_ready,
        "note": (
            "Email sending is available (verified sender or platform provider)."
            if email_ready
            else "No email delivery provider is connected; email campaigns can be drafted but are not actually sent."
        ),
        "optedOutLeads": opted_out,
        "campaignsByStatus": {k: int(v) for k, v in email_by_status.items()},
        "totalSent": int(sent),
        "openRatePct": pct(opens, sent),
        "clickRatePct": pct(clicks, sent),
    }
    if detail:
        recent_emails = (
            await db.scalars(
                select(EmailCampaign)
                .where(EmailCampaign.user_id == uid)
                .order_by(EmailCampaign.created_at.desc())
                .limit(8)
            )
        ).all()
        email["recent"] = [
            {
                "id": e.id,
                "title": clip(e.title, 80),
                "subject": clip(e.subject, 120),
                "status": e.status,
                "audienceSegment": e.audience_segment,
                "sentCount": e.sent_count,
                "openCount": e.open_count,
                "clickCount": e.click_count,
            }
            for e in recent_emails
        ]
    sequences: dict[str, Any] = {
        "total": len(seq_rows),
        "active": sum(1 for r in seq_rows if r[3] == "active"),
        "enrollmentsByStatus": {k: int(v) for k, v in enroll_by_status.items()},
    }
    if detail:
        sequences["list"] = [
            {"id": i, "name": clip(n, 80), "channel": ch, "status": st, "enrollments": int(e)}
            for i, n, ch, st, e in seq_rows
        ]
    return {
        "email": email,
        "sequences": sequences,
        "whatsapp": {
            "connected": bool(wa and wa.status != "disconnected"),
            "liveCredentials": bool(wa_token and not wa_token.startswith("sandbox_")),
            "aiAutoPilot": bool(wa and wa.ai_auto_pilot),
            "inbound30d": int(by_dir.get("inbound", 0)),
            "outbound30d": outbound,
            "aiReplyShareOfOutboundPct": pct(ai_replies, outbound),
            "failed30d": failed,
            "unansweredThreads7d": unanswered,
        },
    }


# ─── Operations ──────────────────────────────────────────────────────────────


async def operational_queue(db: AsyncSession, scope: Scope) -> dict[str, Any]:
    since = days_ago(30)
    uid = scope.user_id
    gates_n, gates_v = (
        await db.execute(
            select(func.count(), func.coalesce(func.sum(ApprovalGate.cost_amount), 0)).where(
                ApprovalGate.user_id == uid, ApprovalGate.status == "pending_merchant"
            )
        )
    ).one()
    gigs = dict(
        (
            await db.execute(
                select(WorkOrderGig.status, func.count())
                .where(WorkOrderGig.user_id == uid)
                .group_by(WorkOrderGig.status)
            )
        )
        .tuples()
        .all()
    )
    overdue = (
        await db.scalar(
            select(func.count())
            .select_from(Task)
            .where(Task.assignee_id == uid, Task.status == "pending", Task.due_date < utcnow())
        )
        or 0
    )
    deliveries = dict(
        (
            await db.execute(
                select(AttributionConversion.delivery_status, func.count())
                .where(AttributionConversion.user_id == uid, AttributionConversion.created_at >= since)
                .group_by(AttributionConversion.delivery_status)
            )
        )
        .tuples()
        .all()
    )
    cod_total = (
        await db.scalar(
            select(func.count())
            .select_from(AttributionConversion)
            .where(
                AttributionConversion.user_id == uid,
                AttributionConversion.created_at >= since,
                AttributionConversion.payment_method == "cod",
            )
        )
        or 0
    )
    cod_failed = (
        await db.scalar(
            select(func.count())
            .select_from(AttributionConversion)
            .where(
                AttributionConversion.user_id == uid,
                AttributionConversion.created_at >= since,
                AttributionConversion.payment_method == "cod",
                AttributionConversion.delivery_status == "failed",
            )
        )
        or 0
    )
    low = (
        await db.scalar(
            select(func.count())
            .select_from(StoreProduct)
            .where(
                StoreProduct.user_id == uid,
                StoreProduct.status == "active",
                StoreProduct.inventory_count > 0,
                StoreProduct.inventory_count < 5,
            )
        )
        or 0
    )
    out = (
        await db.scalar(
            select(func.count())
            .select_from(StoreProduct)
            .where(StoreProduct.user_id == uid, StoreProduct.status == "active", StoreProduct.inventory_count <= 0)
        )
        or 0
    )
    open_actions = (
        await db.scalar(
            select(func.count())
            .select_from(ExecutiveActionItem)
            .where(
                ExecutiveActionItem.user_id == uid,
                ExecutiveActionItem.status.in_(("pending_approval", "approved", "manual")),
            )
        )
        or 0
    )
    total_deliveries = sum(int(v) for v in deliveries.values())
    return {
        "pendingApprovalGates": int(gates_n),
        "pendingApprovalValue": r2(gates_v),
        "workOrdersByStatus": {k: int(v) for k, v in gigs.items()},
        "overdueTasks": overdue,
        "deliveries30d": {k: int(v) for k, v in deliveries.items()},
        "deliverySuccessPct": pct(int(deliveries.get("otp_verified_paid", 0)), total_deliveries),
        "codOrders30d": cod_total,
        "codFailureRatePct": pct(cod_failed, cod_total),
        "lowStockProducts": low,
        "outOfStockProducts": out,
        "openBoardActionItems": open_actions,
    }


# ─── Board memory / autonomy / currency ──────────────────────────────────────


async def recent_board_decisions(db: AsyncSession, scope: Scope, limit: int = 3) -> list[dict[str, Any]]:
    sessions = (
        await db.scalars(
            select(ExecutiveSession)
            .where(ExecutiveSession.user_id == scope.user_id, ExecutiveSession.status == "completed")
            .order_by(ExecutiveSession.created_at.desc())
            .limit(min(10, max(1, limit)))
        )
    ).all()
    out: list[dict[str, Any]] = []
    for s in sessions:
        actions = (
            await db.execute(
                select(ExecutiveActionItem.title, ExecutiveActionItem.status, ExecutiveActionItem.owner_agent_id)
                .where(ExecutiveActionItem.session_id == s.id)
                .limit(8)
            )
        ).all()
        res = s.resolution or {}
        out.append(
            {
                "date": s.created_at.date().isoformat(),
                "kind": s.kind,
                "topic": clip(s.topic, 200),
                "decision": res.get("decision"),
                "resolution": clip(res.get("resolution") or res.get("diagnosis"), 400),
                "consensus": f"{s.consensus_label} ({s.consensus_pct}%)" if s.consensus_label else None,
                "actions": [{"title": clip(t, 100), "status": st, "owner": o} for t, st, o in actions],
                "outcomes": [
                    {
                        "metric": o.metric_label,
                        "status": o.status,
                        "baseline": o.baseline_value,
                        "target": o.target_value,
                        "observed": o.observed_value,
                        "reviewDue": o.review_at.date().isoformat(),
                    }
                    for o in (
                        await db.scalars(
                            select(ExecutiveOutcomeReview).where(ExecutiveOutcomeReview.session_id == s.id).limit(5)
                        )
                    ).all()
                ],
            }
        )
    return out


async def autonomy_profile(db: AsyncSession, user_id: str) -> AutonomyProfile | None:
    a = await db.scalar(select(AutonomySettings).where(AutonomySettings.user_id == user_id))
    if a is None:
        return None
    return AutonomyProfile(
        autonomy_level=a.autonomy_level,
        approval_threshold_amount=a.approval_threshold_amount,
        require_copy_approval=a.require_copy_approval,
        require_ad_spend_approval=a.require_ad_spend_approval,
    )


async def currency_hint(db: AsyncSession, user_id: str) -> str | None:
    for stmt in (
        select(AttributionConversion.currency)
        .where(AttributionConversion.user_id == user_id)
        .order_by(AttributionConversion.created_at.desc())
        .limit(1),
        select(StoreProduct.currency).where(StoreProduct.user_id == user_id).limit(1),
        select(MarketingProject.budget_currency)
        .where(MarketingProject.user_id == user_id)
        .order_by(MarketingProject.created_at.desc())
        .limit(1),
    ):
        v = await db.scalar(stmt)
        if v:
            return str(v)
    return None
