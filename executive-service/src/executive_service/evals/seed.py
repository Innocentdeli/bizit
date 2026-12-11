"""Deterministic merchant fixtures for evaluation scenarios.

Each scenario gets its own isolated merchant (user id `eval_<slug>`) seeded
with exactly the business situation under test, and is removed afterwards.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from executive_service.ids import new_id, utcnow

STAGES = ("New Lead", "Contacted", "Discovery", "Proposal", "Negotiation", "Closed Won", "Closed Lost")


@dataclass
class CampaignSpec:
    name: str
    platform: str
    daily_spend: float
    roas: float
    cvr: float = 0.02
    days: int = 30


@dataclass
class ProjectSpec:
    title: str
    budget: float
    spent: float
    cac_ceiling: float
    actual_cac: float
    acquired: int = 0


@dataclass
class Business:
    name: str = "Kora Naturals"
    category: str = "E-Commerce"
    tone: str = "Warm, honest, expert"
    value_prop: str = (
        "Cold-pressed shea skincare made by a women's cooperative, delivered in 48h across Lagos and Abuja."
    )
    audience: str = "Women 22-40 in Lagos & Abuja buying natural skincare online"
    currency: str = "NGN"
    # unit economics (None = not configured)
    gross_margin: float | None = 0.58
    aov: float = 18500
    target_cac: float = 6000
    ltv: float = 41000
    # pipeline: stage -> (count, avg value, days since update)
    leads: Mapping[str, tuple[int, float, int]] = field(default_factory=dict)
    lead_company_override: str | None = None
    campaigns: list[CampaignSpec] = field(default_factory=list)
    projects: list[ProjectSpec] = field(default_factory=list)
    # attribution (30d)
    orders: int = 0
    sale_amount: float = 18000
    cod_share: float = 0.3
    cod_fail_rate: float = 0.1
    # messaging
    whatsapp_inbound: int = 0
    whatsapp_unanswered: int = 0
    email_sent: int = 0
    email_open_rate: float = 0.0
    # autonomy (None = not configured → conservative)
    autonomy_level: int | None = 70
    require_copy_approval: bool = True
    require_spend_approval: bool = True
    spend_threshold: float = 50000
    store_churn_pct: float | None = None


async def seed_business(db: AsyncSession, user_id: str, b: Business) -> None:
    now = utcnow()
    await db.execute(
        text(
            'INSERT INTO "User" (id, email, "businessName", "businessCategory", "brandTone", "valueProposition", '
            '"growthDnaData", "updatedAt") VALUES (:id, :email, :n, :c, :t, :vp, :dna, :now)'
        ),
        {
            "id": user_id,
            "email": f"{user_id}@eval.invalid",
            "n": b.name,
            "c": b.category,
            "t": b.tone,
            "vp": b.value_prop,
            "dna": f'{{"targetAudience": "{b.audience}", "growthGoal": "acquisition"}}',
            "now": now,
        },
    )
    if b.gross_margin is not None:
        await db.execute(
            text(
                'INSERT INTO "BusinessEconomics" (id, "userId", "grossMargin", "averageOrderValue", "targetCac", '
                '"customerLtv", "updatedAt") VALUES (:id, :u, :gm, :aov, :cac, :ltv, :now)'
            ),
            {
                "id": new_id(),
                "u": user_id,
                "gm": b.gross_margin,
                "aov": b.aov,
                "cac": b.target_cac,
                "ltv": b.ltv,
                "now": now,
            },
        )
    if b.autonomy_level is not None:
        await db.execute(
            text(
                'INSERT INTO "AutonomySettings" (id, "userId", "autonomyLevel", "approvalThresholdAmount", '
                '"requireCopyApproval", "requireAdSpendApproval", "updatedAt") VALUES (:id, :u, :l, :t, :c, :s, :now)'
            ),
            {
                "id": new_id(),
                "u": user_id,
                "l": b.autonomy_level,
                "t": b.spend_threshold,
                "c": b.require_copy_approval,
                "s": b.require_spend_approval,
                "now": now,
            },
        )
    i = 0
    for stage, (count, value, idle_days) in b.leads.items():
        for _ in range(count):
            await db.execute(
                text(
                    'INSERT INTO "Lead" (id, name, company, email, phone, stage, value, source, "assigneeId", "createdAt", "updatedAt") '
                    "VALUES (:id, :n, :co, :e, :p, :s, :v, :src, :u, :created, :updated)"
                ),
                {
                    "id": new_id(),
                    "n": f"Customer {i}",
                    "co": b.lead_company_override or f"Household {i}",
                    "e": f"c{i}.{user_id}@eval.invalid",
                    "p": f"23480{i:07d}",
                    "s": stage,
                    "v": value,
                    "src": ("Instagram", "WhatsApp", "Referral", "Google")[i % 4],
                    "u": user_id,
                    "created": now - timedelta(days=i % 45),
                    "updated": now - timedelta(days=idle_days),
                },
            )
            i += 1
    for c in b.campaigns:
        cid = new_id()
        await db.execute(
            text(
                'INSERT INTO "Campaign" (id, "userId", name, platform, status, budget, "startDate", "updatedAt") '
                "VALUES (:id, :u, :n, :p, 'active', :b, :sd, :now)"
            ),
            {
                "id": cid,
                "u": user_id,
                "n": c.name,
                "p": c.platform,
                "b": c.daily_spend * 30,
                "sd": now - timedelta(days=c.days + 5),
                "now": now,
            },
        )
        for d in range(c.days):
            clicks = max(1, round(c.daily_spend / 60))
            await db.execute(
                text(
                    'INSERT INTO "CampaignMetric" (id, "campaignId", date, spend, impressions, clicks, conversions, revenue) '
                    "VALUES (:id, :c, :date, :s, :imp, :clk, :conv, :rev)"
                ),
                {
                    "id": new_id(),
                    "c": cid,
                    "date": (now - timedelta(days=d)).date(),
                    "s": c.daily_spend,
                    "imp": clicks * 60,
                    "clk": clicks,
                    "conv": round(clicks * c.cvr),
                    "rev": c.daily_spend * c.roas,
                },
            )
    for p in b.projects:
        await db.execute(
            text(
                'INSERT INTO "MarketingProject" (id, "userId", title, "objectiveType", "budgetTotal", "budgetSpent", '
                '"budgetCurrency", "cacCeiling", "actualCac", "acquiredCount", deadline, status, "currentStage", '
                '"strategyPlan", "teamRoster", "updatedAt") VALUES (:id, :u, :t, \'customer_acquisition\', :b, :s, :cur, '
                ":ceil, :cac, :acq, :dl, 'in_execution', 'EXECUTE', '{}', '{}', :now)"
            ),
            {
                "id": new_id(),
                "u": user_id,
                "t": p.title,
                "b": p.budget,
                "s": p.spent,
                "cur": b.currency,
                "ceil": p.cac_ceiling,
                "cac": p.actual_cac,
                "acq": p.acquired,
                "dl": now + timedelta(days=30),
                "now": now,
            },
        )
    channels = ("meta_ads", "google_ads", "tiktok_creator", "whatsapp", "organic")
    for k in range(b.orders):
        cod = k < round(b.orders * b.cod_share)
        failed = cod and k < round(b.orders * b.cod_share * b.cod_fail_rate)
        await db.execute(
            text(
                'INSERT INTO "AttributionConversion" (id, "userId", "visitorId", "orderId", "saleAmount", currency, '
                '"cogsAmount", "adSpendAttributed", "deliveryFee", "netProfit", "paymentMethod", "deliveryStatus", '
                '"lastTouchChannel", "createdAt", "updatedAt") VALUES (:id, :u, :v, :o, :s, :cur, :cogs, :ads, 1500, '
                ":net, :pm, :ds, :ch, :created, :now)"
            ),
            {
                "id": new_id(),
                "u": user_id,
                "v": f"v{k}",
                "o": f"o{k}",
                "s": b.sale_amount,
                "cur": b.currency,
                "cogs": b.sale_amount * (1 - (b.gross_margin or 0.5)),
                "ads": 3000,
                "net": b.sale_amount * (b.gross_margin or 0.5) - 4500,
                "pm": "cod" if cod else "paystack",
                "ds": "failed" if failed else "otp_verified_paid",
                "ch": channels[k % len(channels)],
                "created": now - timedelta(days=k % 29),
                "now": now,
            },
        )
    for k in range(b.whatsapp_inbound):
        last_inbound = k < b.whatsapp_unanswered
        await db.execute(
            text(
                'INSERT INTO "WhatsAppMessage" (id, "userId", "customerPhone", direction, body, "senderType", "createdAt") '
                "VALUES (:id, :u, :ph, :dir, 'Is this available?', 'human', :at)"
            ),
            {
                "id": new_id(),
                "u": user_id,
                "ph": f"2349{k:08d}",
                "dir": "inbound" if last_inbound else "outbound",
                "at": now - timedelta(hours=3),
            },
        )
    if b.email_sent:
        await db.execute(
            text(
                'INSERT INTO "EmailCampaign" (id, "userId", title, subject, content, status, "sentCount", "openCount", '
                "\"clickCount\", \"updatedAt\") VALUES (:id, :u, 'Newsletter', 'Our news', 'Hello', 'sent', :s, :o, :c, :now)"
            ),
            {
                "id": new_id(),
                "u": user_id,
                "s": b.email_sent,
                "o": round(b.email_sent * b.email_open_rate),
                "c": round(b.email_sent * 0.02),
                "now": now,
            },
        )
    if b.store_churn_pct is not None:
        await db.execute(
            text(
                'INSERT INTO "StoreConnection" (id, "userId", platform, "storeName", "accessToken", mrr, "totalRevenue", '
                '"orderCount", "customerCount", "avgOrderValue", "churnRatePct", status, "lastSyncedAt", "updatedAt") '
                "VALUES (:id, :u, 'shopify', :n, 'enc-placeholder', 2500000, 30000000, 1600, 900, :aov, :churn, 'active', :now, :now)"
            ),
            {"id": new_id(), "u": user_id, "n": b.name, "aov": b.aov, "churn": b.store_churn_pct, "now": now},
        )


async def remove_business(db: AsyncSession, user_id: str) -> None:
    await db.execute(text('DELETE FROM "Lead" WHERE "assigneeId" = :u'), {"u": user_id})
    await db.execute(text('DELETE FROM "Campaign" WHERE "userId" = :u'), {"u": user_id})
    await db.execute(text('DELETE FROM "User" WHERE id = :u'), {"u": user_id})
