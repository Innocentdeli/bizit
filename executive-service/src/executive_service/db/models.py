"""SQLAlchemy mappings over the Prisma-managed PostgreSQL schema.

Prisma (dima/prisma/schema.prisma) is the single owner of the schema and its
migrations; this module only maps the tables/columns this service reads or
writes. Table names are the Prisma model names and columns are camelCase, so
every attribute declares its exact column name.

Never call `metadata.create_all()` against a shared database.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from executive_service.ids import new_id, utcnow


class Base(DeclarativeBase):
    pass


def pk() -> Mapped[str]:
    return mapped_column("id", String, primary_key=True, default=new_id)


def created_at() -> Mapped[datetime]:
    return mapped_column("createdAt", default=utcnow)


def updated_at() -> Mapped[datetime]:
    return mapped_column("updatedAt", default=utcnow, onupdate=utcnow)


# ─── Merchant & workspace ────────────────────────────────────────────────────


class User(Base):
    __tablename__ = "User"
    id: Mapped[str] = pk()
    email: Mapped[str] = mapped_column("email")
    business_name: Mapped[str | None] = mapped_column("businessName")
    business_category: Mapped[str | None] = mapped_column("businessCategory")
    tagline: Mapped[str | None] = mapped_column("tagline")
    brand_tone: Mapped[str | None] = mapped_column("brandTone")
    value_proposition: Mapped[str | None] = mapped_column("valueProposition")
    subscription_tier: Mapped[str] = mapped_column("subscriptionTier")
    growth_dna_data: Mapped[str | None] = mapped_column("growthDnaData")
    growth_diagnosis_data: Mapped[str | None] = mapped_column("growthDiagnosisData")
    active_workspace_id: Mapped[str | None] = mapped_column("activeWorkspaceId")
    created_at: Mapped[datetime] = created_at()


class Workspace(Base):
    __tablename__ = "Workspace"
    id: Mapped[str] = pk()
    name: Mapped[str] = mapped_column("name")
    category: Mapped[str | None] = mapped_column("category")
    target_audience: Mapped[str | None] = mapped_column("targetAudience")
    brand_tone: Mapped[str | None] = mapped_column("brandTone")


# ─── CRM ─────────────────────────────────────────────────────────────────────


class Lead(Base):
    __tablename__ = "Lead"
    id: Mapped[str] = pk()
    name: Mapped[str] = mapped_column("name")
    company: Mapped[str] = mapped_column("company")
    email: Mapped[str | None] = mapped_column("email")
    phone: Mapped[str | None] = mapped_column("phone")
    stage: Mapped[str] = mapped_column("stage")
    value: Mapped[float] = mapped_column("value")
    source: Mapped[str | None] = mapped_column("source")
    workspace_id: Mapped[str | None] = mapped_column("workspaceId")
    assignee_id: Mapped[str | None] = mapped_column("assigneeId")
    email_opt_out: Mapped[bool] = mapped_column("emailOptOut", default=False)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class Task(Base):
    __tablename__ = "Task"
    id: Mapped[str] = pk()
    title: Mapped[str] = mapped_column("title")
    description: Mapped[str | None] = mapped_column("description")
    due_date: Mapped[datetime | None] = mapped_column("dueDate")
    status: Mapped[str] = mapped_column("status")
    lead_id: Mapped[str] = mapped_column("leadId")
    assignee_id: Mapped[str | None] = mapped_column("assigneeId")
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class Activity(Base):
    __tablename__ = "Activity"
    id: Mapped[str] = pk()
    lead_id: Mapped[str] = mapped_column("leadId")


# ─── Marketing ───────────────────────────────────────────────────────────────


class Campaign(Base):
    __tablename__ = "Campaign"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    name: Mapped[str] = mapped_column("name")
    platform: Mapped[str] = mapped_column("platform")
    status: Mapped[str] = mapped_column("status")
    budget: Mapped[float] = mapped_column("budget")


class CampaignMetric(Base):
    __tablename__ = "CampaignMetric"
    id: Mapped[str] = pk()
    campaign_id: Mapped[str] = mapped_column("campaignId")
    date: Mapped[datetime] = mapped_column("date")
    spend: Mapped[float] = mapped_column("spend")
    impressions: Mapped[int] = mapped_column("impressions")
    clicks: Mapped[int] = mapped_column("clicks")
    conversions: Mapped[int] = mapped_column("conversions")
    revenue: Mapped[float] = mapped_column("revenue")


class EmailCampaign(Base):
    __tablename__ = "EmailCampaign"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    title: Mapped[str] = mapped_column("title")
    subject: Mapped[str] = mapped_column("subject")
    preview_text: Mapped[str | None] = mapped_column("previewText")
    content: Mapped[str] = mapped_column("content")
    audience_segment: Mapped[str] = mapped_column("audienceSegment")
    status: Mapped[str] = mapped_column("status")
    sent_count: Mapped[int] = mapped_column("sentCount", default=0)
    failed_count: Mapped[int] = mapped_column("failedCount", default=0)
    open_count: Mapped[int] = mapped_column("openCount", default=0)
    click_count: Mapped[int] = mapped_column("clickCount", default=0)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class Sequence(Base):
    __tablename__ = "Sequence"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    name: Mapped[str] = mapped_column("name")
    description: Mapped[str | None] = mapped_column("description")
    channel: Mapped[str] = mapped_column("channel")
    status: Mapped[str] = mapped_column("status")
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()
    steps: Mapped[list[SequenceStep]] = relationship(order_by="SequenceStep.step_order", lazy="selectin")


class SequenceStep(Base):
    __tablename__ = "SequenceStep"
    id: Mapped[str] = pk()
    sequence_id: Mapped[str] = mapped_column("sequenceId", ForeignKey("Sequence.id"))
    step_order: Mapped[int] = mapped_column("stepOrder")
    channel: Mapped[str] = mapped_column("channel")
    delay_days: Mapped[int] = mapped_column("delayDays")
    delay_hours: Mapped[int] = mapped_column("delayHours")
    subject: Mapped[str | None] = mapped_column("subject")
    body: Mapped[str] = mapped_column("body")
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class SequenceEnrollment(Base):
    __tablename__ = "SequenceEnrollment"
    id: Mapped[str] = pk()
    sequence_id: Mapped[str] = mapped_column("sequenceId")
    lead_id: Mapped[str] = mapped_column("leadId")
    status: Mapped[str] = mapped_column("status")
    current_step: Mapped[int] = mapped_column("currentStep")
    next_run_at: Mapped[datetime | None] = mapped_column("nextRunAt")
    logs: Mapped[Any] = mapped_column("logs", JSONB)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class InternalMemo(Base):
    __tablename__ = "InternalMemo"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    title: Mapped[str] = mapped_column("title")
    category: Mapped[str] = mapped_column("category")
    priority: Mapped[str] = mapped_column("priority")
    target_audience: Mapped[str] = mapped_column("targetAudience")
    content: Mapped[str] = mapped_column("content")
    author_name: Mapped[str] = mapped_column("authorName")
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class BusinessEconomics(Base):
    __tablename__ = "BusinessEconomics"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    gross_margin: Mapped[float] = mapped_column("grossMargin")
    average_order_value: Mapped[float] = mapped_column("averageOrderValue")
    target_cac: Mapped[float] = mapped_column("targetCac")
    customer_ltv: Mapped[float] = mapped_column("customerLtv")
    email_list_size: Mapped[int] = mapped_column("emailListSize")
    monthly_visitors: Mapped[int] = mapped_column("monthlyVisitors")
    primary_bottleneck: Mapped[str] = mapped_column("primaryBottleneck")


class AutonomySettings(Base):
    __tablename__ = "AutonomySettings"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    autonomy_level: Mapped[int] = mapped_column("autonomyLevel")
    approval_threshold_amount: Mapped[float] = mapped_column("approvalThresholdAmount")
    require_copy_approval: Mapped[bool] = mapped_column("requireCopyApproval")
    require_ad_spend_approval: Mapped[bool] = mapped_column("requireAdSpendApproval")


class MarketingProject(Base):
    __tablename__ = "MarketingProject"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    title: Mapped[str] = mapped_column("title")
    objective_type: Mapped[str] = mapped_column("objectiveType")
    target_revenue: Mapped[float] = mapped_column("targetRevenue")
    target_count: Mapped[int] = mapped_column("targetCount")
    target_unit: Mapped[str] = mapped_column("targetUnit")
    budget_total: Mapped[float] = mapped_column("budgetTotal")
    budget_currency: Mapped[str] = mapped_column("budgetCurrency")
    deadline: Mapped[datetime] = mapped_column("deadline")
    status: Mapped[str] = mapped_column("status")
    current_stage: Mapped[str] = mapped_column("currentStage")
    strategy_plan: Mapped[str] = mapped_column("strategyPlan")
    team_roster: Mapped[str] = mapped_column("teamRoster")
    cac_ceiling: Mapped[float] = mapped_column("cacCeiling")
    actual_cac: Mapped[float] = mapped_column("actualCac", default=0)
    budget_spent: Mapped[float] = mapped_column("budgetSpent", default=0)
    acquired_count: Mapped[int] = mapped_column("acquiredCount", default=0)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class WorkOrderGig(Base):
    __tablename__ = "WorkOrderGig"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    status: Mapped[str] = mapped_column("status")


class ApprovalGate(Base):
    __tablename__ = "ApprovalGate"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    status: Mapped[str] = mapped_column("status")
    cost_amount: Mapped[float] = mapped_column("costAmount")


class CampaignBounty(Base):
    __tablename__ = "CampaignBounty"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    status: Mapped[str] = mapped_column("status")
    escrow_total: Mapped[float] = mapped_column("escrowTotal")
    escrow_remaining: Mapped[float] = mapped_column("escrowRemaining")


class AffiliatePartner(Base):
    __tablename__ = "AffiliatePartner"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    total_conversions: Mapped[int] = mapped_column("totalConversions")
    total_earnings: Mapped[float] = mapped_column("totalEarnings")
    pending_payout: Mapped[float] = mapped_column("pendingPayout")


class StoreConnection(Base):
    __tablename__ = "StoreConnection"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    platform: Mapped[str] = mapped_column("platform")
    status: Mapped[str] = mapped_column("status")
    mrr: Mapped[float] = mapped_column("mrr")
    total_revenue: Mapped[float] = mapped_column("totalRevenue")
    order_count: Mapped[int] = mapped_column("orderCount")
    customer_count: Mapped[int] = mapped_column("customerCount")
    avg_order_value: Mapped[float] = mapped_column("avgOrderValue")
    churn_rate_pct: Mapped[float] = mapped_column("churnRatePct")
    product_count: Mapped[int] = mapped_column("productCount")
    last_synced_at: Mapped[datetime | None] = mapped_column("lastSyncedAt")


class StoreProduct(Base):
    __tablename__ = "StoreProduct"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    status: Mapped[str] = mapped_column("status")
    inventory_count: Mapped[int] = mapped_column("inventoryCount")
    currency: Mapped[str] = mapped_column("currency")


class WhatsAppAccount(Base):
    __tablename__ = "WhatsAppAccount"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    status: Mapped[str] = mapped_column("status")
    ai_auto_pilot: Mapped[bool] = mapped_column("aiAutoPilot")
    access_token: Mapped[str] = mapped_column("accessToken")


class WhatsAppMessage(Base):
    __tablename__ = "WhatsAppMessage"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    customer_phone: Mapped[str] = mapped_column("customerPhone")
    direction: Mapped[str] = mapped_column("direction")
    status: Mapped[str] = mapped_column("status")
    sender_type: Mapped[str] = mapped_column("senderType")
    created_at: Mapped[datetime] = created_at()


class AttributionConversion(Base):
    __tablename__ = "AttributionConversion"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    sale_amount: Mapped[float] = mapped_column("saleAmount")
    currency: Mapped[str] = mapped_column("currency")
    cogs_amount: Mapped[float] = mapped_column("cogsAmount")
    ad_spend_attributed: Mapped[float] = mapped_column("adSpendAttributed")
    bounty_paid: Mapped[float] = mapped_column("bountyPaid")
    delivery_fee: Mapped[float] = mapped_column("deliveryFee")
    net_profit: Mapped[float] = mapped_column("netProfit")
    payment_method: Mapped[str] = mapped_column("paymentMethod")
    delivery_status: Mapped[str] = mapped_column("deliveryStatus")
    last_touch_channel: Mapped[str | None] = mapped_column("lastTouchChannel")
    created_at: Mapped[datetime] = created_at()


class VisitorTouchpoint(Base):
    __tablename__ = "VisitorTouchpoint"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    channel: Mapped[str] = mapped_column("channel")
    created_at: Mapped[datetime] = created_at()


class AdDeploymentLog(Base):
    __tablename__ = "AdDeploymentLog"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    platform: Mapped[str] = mapped_column("platform")
    campaign_name: Mapped[str | None] = mapped_column("campaignName")
    status: Mapped[str] = mapped_column("status")
    daily_budget: Mapped[float] = mapped_column("dailyBudget")
    target_cac: Mapped[float] = mapped_column("targetCac")
    live_cpa: Mapped[float] = mapped_column("liveCpa")
    live_roas: Mapped[float] = mapped_column("liveRoas")
    live_spend: Mapped[float] = mapped_column("liveSpend")
    live_clicks: Mapped[int] = mapped_column("liveClicks")
    updated_at: Mapped[datetime] = updated_at()


# ─── Credits ─────────────────────────────────────────────────────────────────


class CreditAccount(Base):
    __tablename__ = "CreditAccount"
    user_id: Mapped[str] = mapped_column("userId", primary_key=True)
    trial_balance: Mapped[int] = mapped_column("trialBalance")
    trial_ends_at: Mapped[datetime] = mapped_column("trialEndsAt")
    paid_balance: Mapped[int] = mapped_column("paidBalance")
    updated_at: Mapped[datetime] = updated_at()


class CreditLedger(Base):
    __tablename__ = "CreditLedger"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    delta: Mapped[int] = mapped_column("delta")
    reason: Mapped[str] = mapped_column("reason")
    ref_id: Mapped[str | None] = mapped_column("refId")
    balance_after: Mapped[int] = mapped_column("balanceAfter")
    created_at: Mapped[datetime] = created_at()


# ─── Executive board (owned by this service, schema still in Prisma) ─────────


class ExecutiveSession(Base):
    __tablename__ = "ExecutiveSession"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    workspace_id: Mapped[str | None] = mapped_column("workspaceId")
    kind: Mapped[str] = mapped_column("kind")
    trigger: Mapped[str] = mapped_column("trigger")
    topic: Mapped[str] = mapped_column("topic")
    status: Mapped[str] = mapped_column("status")
    lead_agent_id: Mapped[str | None] = mapped_column("leadAgentId")
    snapshot: Mapped[Any] = mapped_column("snapshot", JSONB)
    resolution: Mapped[Any] = mapped_column("resolution", JSONB)
    consensus_pct: Mapped[int | None] = mapped_column("consensusPct")
    consensus_label: Mapped[str | None] = mapped_column("consensusLabel")
    requires_approval: Mapped[bool] = mapped_column("requiresApproval", default=False)
    error: Mapped[str | None] = mapped_column("error")
    input_tokens: Mapped[int] = mapped_column("inputTokens", default=0)
    cached_input_tokens: Mapped[int] = mapped_column("cachedInputTokens", default=0)
    output_tokens: Mapped[int] = mapped_column("outputTokens", default=0)
    credits_charged: Mapped[int] = mapped_column("creditsCharged", default=0)
    duration_ms: Mapped[int | None] = mapped_column("durationMs")
    created_at: Mapped[datetime] = created_at()
    completed_at: Mapped[datetime | None] = mapped_column("completedAt")


class ExecutiveTurn(Base):
    __tablename__ = "ExecutiveTurn"
    id: Mapped[str] = pk()
    session_id: Mapped[str] = mapped_column("sessionId")
    agent_id: Mapped[str] = mapped_column("agentId")
    round: Mapped[int] = mapped_column("round")
    stance: Mapped[str] = mapped_column("stance")
    confidence: Mapped[float] = mapped_column("confidence", default=0)
    relevance: Mapped[float] = mapped_column("relevance", default=0)
    headline: Mapped[str] = mapped_column("headline")
    content: Mapped[Any] = mapped_column("content", JSONB)
    model: Mapped[str | None] = mapped_column("model")
    input_tokens: Mapped[int] = mapped_column("inputTokens", default=0)
    cached_input_tokens: Mapped[int] = mapped_column("cachedInputTokens", default=0)
    output_tokens: Mapped[int] = mapped_column("outputTokens", default=0)
    tool_calls: Mapped[int] = mapped_column("toolCalls", default=0)
    latency_ms: Mapped[int] = mapped_column("latencyMs", default=0)
    error: Mapped[str | None] = mapped_column("error")
    created_at: Mapped[datetime] = created_at()


class ExecutiveActionItem(Base):
    __tablename__ = "ExecutiveActionItem"
    id: Mapped[str] = pk()
    session_id: Mapped[str] = mapped_column("sessionId")
    user_id: Mapped[str] = mapped_column("userId")
    owner_agent_id: Mapped[str] = mapped_column("ownerAgentId")
    type: Mapped[str] = mapped_column("type")
    title: Mapped[str] = mapped_column("title")
    rationale: Mapped[str] = mapped_column("rationale")
    payload: Mapped[Any] = mapped_column("payload", JSONB)
    priority: Mapped[str] = mapped_column("priority")
    kpi: Mapped[str | None] = mapped_column("kpi")
    estimated_cost: Mapped[float] = mapped_column("estimatedCost", default=0)
    risk_level: Mapped[str] = mapped_column("riskLevel")
    due_at: Mapped[datetime | None] = mapped_column("dueAt")
    status: Mapped[str] = mapped_column("status")
    requires_approval: Mapped[bool] = mapped_column("requiresApproval")
    policy_reason: Mapped[str | None] = mapped_column("policyReason")
    decided_by: Mapped[str | None] = mapped_column("decidedBy")
    decided_at: Mapped[datetime | None] = mapped_column("decidedAt")
    executed_at: Mapped[datetime | None] = mapped_column("executedAt")
    result: Mapped[Any] = mapped_column("result", JSONB)
    error: Mapped[str | None] = mapped_column("error")
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class ExecutiveAgentConfig(Base):
    __tablename__ = "ExecutiveAgentConfig"
    agent_id: Mapped[str] = mapped_column("agentId", primary_key=True)
    enabled: Mapped[bool] = mapped_column("enabled", default=True)
    model: Mapped[str | None] = mapped_column("model")
    temperature: Mapped[float | None] = mapped_column("temperature")
    prompt_addendum: Mapped[str | None] = mapped_column("promptAddendum")
    voting_weight: Mapped[float] = mapped_column("votingWeight", default=1.0)
    updated_by: Mapped[str | None] = mapped_column("updatedBy")
    updated_at: Mapped[datetime] = updated_at()


class ExecutiveAutopilot(Base):
    __tablename__ = "ExecutiveAutopilot"
    user_id: Mapped[str] = mapped_column("userId", primary_key=True)
    enabled: Mapped[bool] = mapped_column("enabled", default=False)
    cadence_hours: Mapped[int] = mapped_column("cadenceHours", default=24)
    max_actions_per_cycle: Mapped[int] = mapped_column("maxActionsPerCycle", default=5)
    focus: Mapped[str | None] = mapped_column("focus")
    next_run_at: Mapped[datetime | None] = mapped_column("nextRunAt")
    last_run_at: Mapped[datetime | None] = mapped_column("lastRunAt")
    last_session_id: Mapped[str | None] = mapped_column("lastSessionId")
    lease_until: Mapped[datetime | None] = mapped_column("leaseUntil")
    consecutive_failures: Mapped[int] = mapped_column("consecutiveFailures", default=0)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class ExecutiveEvent(Base):
    __tablename__ = "ExecutiveEvent"
    id: Mapped[str] = pk()
    session_id: Mapped[str] = mapped_column("sessionId")
    seq: Mapped[int] = mapped_column("seq")
    type: Mapped[str] = mapped_column("type")
    payload: Mapped[Any] = mapped_column("payload", JSONB)
    created_at: Mapped[datetime] = created_at()


class ExecutiveOutcomeReview(Base):
    __tablename__ = "ExecutiveOutcomeReview"
    id: Mapped[str] = pk()
    session_id: Mapped[str] = mapped_column("sessionId")
    user_id: Mapped[str] = mapped_column("userId")
    metric_key: Mapped[str] = mapped_column("metricKey")
    metric_label: Mapped[str] = mapped_column("metricLabel")
    direction: Mapped[str] = mapped_column("direction")
    baseline_value: Mapped[float | None] = mapped_column("baselineValue")
    target_value: Mapped[float | None] = mapped_column("targetValue")
    observed_value: Mapped[float | None] = mapped_column("observedValue")
    review_at: Mapped[datetime] = mapped_column("reviewAt")
    status: Mapped[str] = mapped_column("status", default="pending")
    evaluated_at: Mapped[datetime | None] = mapped_column("evaluatedAt")
    note: Mapped[str | None] = mapped_column("note")
    created_at: Mapped[datetime] = created_at()


class ExecutiveTenantLimit(Base):
    __tablename__ = "ExecutiveTenantLimit"
    user_id: Mapped[str] = mapped_column("userId", primary_key=True)
    monthly_token_budget: Mapped[int | None] = mapped_column("monthlyTokenBudget")
    updated_by: Mapped[str | None] = mapped_column("updatedBy")
    updated_at: Mapped[datetime] = updated_at()


class StorefrontPromoBanner(Base):
    __tablename__ = "StorefrontPromoBanner"
    id: Mapped[str] = pk()
    workspace_id: Mapped[str] = mapped_column("workspaceId")
    title: Mapped[str] = mapped_column("title")
    promo_code: Mapped[str | None] = mapped_column("promoCode")
    banner_text: Mapped[str] = mapped_column("bannerText")
    action_url: Mapped[str | None] = mapped_column("actionUrl")
    button_text: Mapped[str | None] = mapped_column("buttonText")
    is_active: Mapped[bool] = mapped_column("isActive", default=False)
    expires_at: Mapped[datetime | None] = mapped_column("expiresAt")
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class SovereignSmtpConfig(Base):
    __tablename__ = "SovereignSmtpConfig"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column("userId")
    is_verified: Mapped[bool] = mapped_column("isVerified")
