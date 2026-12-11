"""The closed set of things executive agents can actually DO.

Agents never get raw database or HTTP access: they propose actions from this
catalog, every payload is validated with Pydantic, the policy engine decides
whether it runs unattended, and executors are scoped to the merchant. Any
proposal that doesn't fit the catalog is downgraded to an advisory item.
"""

from __future__ import annotations

import builtins
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from pydantic.alias_generators import to_camel
from sqlalchemy import and_, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from executive_service.data.queries import Scope, lead_scope
from executive_service.db.models import (
    Campaign,
    EmailCampaign,
    ExecutiveActionItem,
    InternalMemo,
    Lead,
    MarketingProject,
    Sequence,
    SequenceEnrollment,
    SequenceStep,
    StorefrontPromoBanner,
    Task,
    User,
)
from executive_service.domain.policy import ActionCategory, RiskLevel
from executive_service.ids import new_id, utcnow

LeadStage = Literal["New Lead", "Contacted", "Discovery", "Proposal", "Negotiation", "Closed Won", "Closed Lost"]
OPEN_STAGES: list[LeadStage] = ["New Lead", "Contacted", "Discovery", "Proposal", "Negotiation"]
ADVISORY_TYPE = "advisory"


def _ci(v: float, lo: int, hi: int) -> int:
    return min(hi, max(lo, round(v)))


class Payload(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")


@dataclass(frozen=True)
class ExecutorContext:
    scope: Scope
    session_id: str
    action_id: str
    owner_title: str


# ─── Payload contracts ───────────────────────────────────────────────────────


class EmailDraftPayload(Payload):
    title: str = Field(min_length=3, max_length=140)
    subject: str = Field(min_length=3, max_length=160)
    preview_text: str | None = Field(None, max_length=200)
    content: str = Field(min_length=40, max_length=8000)
    audience_segment: Literal["all_contacts", "hot_leads", "customers", "enterprise_b2b"] = "all_contacts"


class SequenceStepPayload(Payload):
    channel: Literal["email", "whatsapp"]
    delay_days: float
    delay_hours: float = 0
    subject: str | None = Field(None, max_length=160)
    body: str = Field(min_length=10, max_length=2000)


class SequenceDraftPayload(Payload):
    name: str = Field(min_length=3, max_length=120)
    description: str | None = Field(None, max_length=500)
    channel: Literal["email", "whatsapp", "omnichannel"]
    steps: list[SequenceStepPayload] = Field(min_length=1, max_length=7)


class EnrollLeadsPayload(Payload):
    sequence_id: str | None = None
    sequence_name: str | None = None
    stages: list[LeadStage] = Field(default_factory=lambda: list(OPEN_STAGES), min_length=1)
    max_leads: float = 100

    @model_validator(mode="after")
    def _target(self) -> EnrollLeadsPayload:
        if not (self.sequence_id or self.sequence_name):
            raise ValueError("sequenceId or sequenceName is required")
        return self


class MemoPayload(Payload):
    title: str = Field(min_length=3, max_length=160)
    content: str = Field(min_length=20, max_length=8000)
    category: Literal["Executive", "Strategic", "Operational", "Urgent"] = "Executive"
    priority: Literal["Low", "Normal", "High", "Urgent"] = "Normal"
    target_audience: Literal["All Team", "Board of Directors", "Sales & Marketing", "Operations"] = "All Team"


class FollowUpPayload(Payload):
    stages: list[LeadStage] = Field(default_factory=lambda: list(OPEN_STAGES), min_length=1)
    stale_days: float = 7
    title: str = Field(min_length=3, max_length=140)
    description: str | None = Field(None, max_length=1000)
    due_in_days: float = 2
    max_tasks: float = 25


class ChannelAllocation(Payload):
    channel: str = Field(max_length=60)
    allocation_pct: float
    rationale: str = Field(max_length=400)


class MarketingProjectPayload(Payload):
    title: str = Field(min_length=3, max_length=140)
    objective_type: Literal["revenue", "customer_acquisition", "brand_awareness", "market_share", "product_launch"]
    target_revenue: float = 0
    target_count: float = 0
    target_unit: str = Field("customers", max_length=40)
    budget_total: float = Field(ge=0)
    budget_currency: str = Field("NGN", min_length=3, max_length=3)
    cac_ceiling: float = 0
    deadline_in_days: float = 30
    channel_plan: list[ChannelAllocation] = Field(default_factory=list, max_length=8)


# ─── Executors ───────────────────────────────────────────────────────────────


async def _email_draft(db: AsyncSession, p: EmailDraftPayload, ctx: ExecutorContext) -> dict[str, Any]:
    row = EmailCampaign(
        id=new_id(),
        user_id=ctx.scope.user_id,
        title=p.title,
        subject=p.subject,
        preview_text=p.preview_text,
        content=p.content,
        audience_segment=p.audience_segment,
        status="draft",
        sent_count=0,
        open_count=0,
        click_count=0,
    )
    db.add(row)
    return {"emailCampaignId": row.id, "title": row.title, "status": "draft", "link": "/portal/email-campaigns"}


async def _sequence_draft(db: AsyncSession, p: SequenceDraftPayload, ctx: ExecutorContext) -> dict[str, Any]:
    seq = Sequence(
        id=new_id(),
        user_id=ctx.scope.user_id,
        name=p.name,
        description=p.description or f"Drafted by the AI {ctx.owner_title}",
        channel=p.channel,
        status="draft",
    )
    db.add(seq)
    await db.flush()
    for i, st in enumerate(p.steps, start=1):
        db.add(
            SequenceStep(
                id=new_id(),
                sequence_id=seq.id,
                step_order=i,
                channel=st.channel,
                delay_days=_ci(st.delay_days, 0, 60),
                delay_hours=_ci(st.delay_hours, 0, 23),
                subject=st.subject if st.channel == "email" else None,
                body=st.body,
            )
        )
    return {"sequenceId": seq.id, "name": seq.name, "steps": len(p.steps), "status": "draft", "link": "/portal/crm"}


async def _enroll(db: AsyncSession, p: EnrollLeadsPayload, ctx: ExecutorContext) -> dict[str, Any]:
    # A name reference binds to the draft created by THIS session's plan first,
    # so a later session drafting a same-named sequence can never be hijacked.
    sequence_id = p.sequence_id
    if not sequence_id and p.sequence_name:
        results = (
            await db.scalars(
                select(ExecutiveActionItem.result).where(
                    ExecutiveActionItem.session_id == ctx.session_id,
                    ExecutiveActionItem.type == "create_sequence_draft",
                    ExecutiveActionItem.status == "executed",
                )
            )
        ).all()
        sequence_id = next(
            (
                r["sequenceId"]
                for r in results
                if isinstance(r, dict) and r.get("name") == p.sequence_name and r.get("sequenceId")
            ),
            None,
        )
    stmt = select(Sequence).where(Sequence.user_id == ctx.scope.user_id)
    stmt = stmt.where(Sequence.id == sequence_id) if sequence_id else stmt.where(Sequence.name == p.sequence_name)
    sequence = await db.scalar(stmt.order_by(Sequence.created_at.desc()).limit(1))
    if sequence is None:
        raise ValueError(f"Sequence not found: {p.sequence_id or p.sequence_name}")
    if not sequence.steps:
        raise ValueError(f'Sequence "{sequence.name}" has no steps')

    first = sequence.steps[0]
    needs_phone = any(s.channel == "whatsapp" for s in sequence.steps)
    needs_email = any(s.channel == "email" for s in sequence.steps)
    conds = [
        lead_scope(ctx.scope),
        Lead.stage.in_(p.stages),
        ~exists().where(and_(SequenceEnrollment.lead_id == Lead.id, SequenceEnrollment.sequence_id == sequence.id)),
    ]
    if needs_phone and not needs_email:
        conds.append(Lead.phone.is_not(None))
    if needs_email and not needs_phone:
        conds.append(Lead.email.is_not(None))
    lead_ids = (
        await db.scalars(select(Lead.id).where(*conds).order_by(Lead.value.desc()).limit(_ci(p.max_leads, 1, 500)))
    ).all()

    first_run = utcnow() + timedelta(days=first.delay_days, hours=first.delay_hours)
    log_entry = [
        {
            "event": "enrolled",
            "by": f"AI {ctx.owner_title}",
            "actionId": ctx.action_id,
            "at": utcnow().isoformat() + "Z",
        }
    ]
    for lid in lead_ids:
        db.add(
            SequenceEnrollment(
                id=new_id(),
                sequence_id=sequence.id,
                lead_id=lid,
                status="active",
                current_step=1,
                next_run_at=first_run,
                logs=log_entry,
            )
        )
    if sequence.status != "active":
        sequence.status = "active"
    return {
        "sequenceId": sequence.id,
        "sequenceName": sequence.name,
        "enrolled": len(lead_ids),
        "firstDispatchAt": first_run.isoformat() + "Z",
        "note": "Messages go out on schedule through your connected WhatsApp and email channels.",
    }


async def _memo(db: AsyncSession, p: MemoPayload, ctx: ExecutorContext) -> dict[str, Any]:
    row = InternalMemo(
        id=new_id(),
        user_id=ctx.scope.user_id,
        title=p.title,
        content=p.content,
        category=p.category,
        priority=p.priority,
        target_audience=p.target_audience,
        author_name=f"AI {ctx.owner_title}",
    )
    db.add(row)
    return {"memoId": row.id, "link": "/portal/mail-memo"}


async def _follow_ups(db: AsyncSession, p: FollowUpPayload, ctx: ExecutorContext) -> dict[str, Any]:
    stale_since = utcnow() - timedelta(days=_ci(p.stale_days, 0, 365))
    lead_ids = (
        await db.scalars(
            select(Lead.id)
            .where(
                lead_scope(ctx.scope),
                Lead.stage.in_(p.stages),
                Lead.updated_at < stale_since,
                ~exists().where(and_(Task.lead_id == Lead.id, Task.status == "pending")),
            )
            .order_by(Lead.value.desc())
            .limit(_ci(p.max_tasks, 1, 100))
        )
    ).all()
    due = utcnow() + timedelta(days=_ci(p.due_in_days, 0, 60))
    for lid in lead_ids:
        db.add(
            Task(
                id=new_id(),
                lead_id=lid,
                assignee_id=ctx.scope.user_id,
                title=p.title,
                description=p.description or f"Created by the AI {ctx.owner_title}",
                due_date=due,
                status="pending",
            )
        )
    return {"tasksCreated": len(lead_ids), "dueDate": due.date().isoformat(), "link": "/portal/crm"}


async def _marketing_project(db: AsyncSession, p: MarketingProjectPayload, ctx: ExecutorContext) -> dict[str, Any]:
    row = MarketingProject(
        id=new_id(),
        user_id=ctx.scope.user_id,
        title=p.title,
        objective_type=p.objective_type,
        target_revenue=max(0.0, p.target_revenue),
        target_count=_ci(p.target_count, 0, 10_000_000),
        target_unit=p.target_unit,
        budget_total=max(0.0, p.budget_total),
        budget_currency=p.budget_currency.upper(),
        cac_ceiling=max(0.0, p.cac_ceiling),
        deadline=utcnow() + timedelta(days=_ci(p.deadline_in_days, 1, 365)),
        status="planning",
        current_stage="PLAN",
        strategy_plan=json.dumps(
            {
                "source": "ai_executive_board",
                "sessionId": ctx.session_id,
                "channelPlan": [c.model_dump(by_alias=True) for c in p.channel_plan],
            }
        ),
        team_roster=json.dumps({"required": [], "assigned": []}),
        actual_cac=0,
        budget_spent=0,
        acquired_count=0,
    )
    db.add(row)
    return {"marketingProjectId": row.id, "status": "planning", "link": f"/portal/marketing-os/{row.id}"}


# ─── Additional actions ──────────────────────────────────────────────────────


class PauseCampaignPayload(Payload):
    campaign_name: str = Field(min_length=2, max_length=160)
    reason: str = Field(min_length=5, max_length=400)


class ReallocateBudgetPayload(Payload):
    from_project_title: str = Field(min_length=2, max_length=140)
    to_project_title: str = Field(min_length=2, max_length=140)
    amount: float = Field(gt=0)
    reason: str = Field(min_length=5, max_length=400)


class PromoBannerPayload(Payload):
    title: str = Field(min_length=3, max_length=120)
    banner_text: str = Field(min_length=5, max_length=280)
    promo_code: str | None = Field(None, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    action_url: str | None = Field(None, max_length=500)
    button_text: str | None = Field(None, max_length=40)
    expires_in_days: float | None = None


async def _pause_campaign(db: AsyncSession, p: PauseCampaignPayload, ctx: ExecutorContext) -> dict[str, Any]:
    campaign = await db.scalar(
        select(Campaign).where(Campaign.user_id == ctx.scope.user_id, Campaign.name == p.campaign_name).limit(1)
    )
    if campaign is None:
        raise ValueError(f'Campaign not found: "{p.campaign_name}"')
    previous = campaign.status
    campaign.status = "paused"
    return {
        "campaignId": campaign.id,
        "previousStatus": previous,
        "status": "paused",
        "note": "Paused in MoniGrot. If the campaign also runs on an ad platform, pause it there too "
        "(the platform connection is not modified by this action).",
        "link": "/portal/campaigns",
    }


async def _reallocate(db: AsyncSession, p: ReallocateBudgetPayload, ctx: ExecutorContext) -> dict[str, Any]:
    if p.from_project_title == p.to_project_title:
        raise ValueError("Source and destination projects must differ")
    rows = (
        await db.scalars(
            select(MarketingProject)
            .where(
                MarketingProject.user_id == ctx.scope.user_id,
                MarketingProject.title.in_([p.from_project_title, p.to_project_title]),
                MarketingProject.status != "completed",
            )
            .with_for_update()
        )
    ).all()
    by_title = {r.title: r for r in rows}
    src, dst = by_title.get(p.from_project_title), by_title.get(p.to_project_title)
    if src is None or dst is None:
        raise ValueError("Both projects must exist and be active")
    if src.budget_currency != dst.budget_currency:
        raise ValueError(f"Currency mismatch ({src.budget_currency} vs {dst.budget_currency}); refusing to convert")
    available = src.budget_total - src.budget_spent
    if p.amount > available:
        raise ValueError(f"Only {available:,.2f} {src.budget_currency} of unspent budget is available to move")
    src.budget_total -= p.amount
    dst.budget_total += p.amount
    return {
        "moved": p.amount,
        "currency": src.budget_currency,
        "from": {"id": src.id, "budgetTotal": src.budget_total},
        "to": {"id": dst.id, "budgetTotal": dst.budget_total},
        "link": "/portal/marketing-os",
    }


async def _promo_banner(db: AsyncSession, p: PromoBannerPayload, ctx: ExecutorContext) -> dict[str, Any]:
    workspace_id = ctx.scope.workspace_id or await db.scalar(
        select(User.active_workspace_id).where(User.id == ctx.scope.user_id)
    )
    if not workspace_id:
        raise ValueError("Promo banners belong to a workspace; this business has no active workspace")
    expires = utcnow() + timedelta(days=_ci(p.expires_in_days, 1, 365)) if p.expires_in_days else None
    banner = StorefrontPromoBanner(
        id=new_id(),
        workspace_id=workspace_id,
        title=p.title,
        banner_text=p.banner_text,
        promo_code=p.promo_code.upper() if p.promo_code else None,
        action_url=p.action_url,
        button_text=p.button_text or "Shop Now",
        is_active=False,  # drafted inactive — a human switches it on
        expires_at=expires,
    )
    db.add(banner)
    return {
        "bannerId": banner.id,
        "status": "inactive_draft",
        "note": "Banner created INACTIVE. If it advertises a promo code, create that code in your store before activating.",
        "link": "/portal/marketing",
    }


# ─── Registry ────────────────────────────────────────────────────────────────

Executor = Callable[[AsyncSession, Any, ExecutorContext], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class ActionDefinition:
    type: str
    label: str
    description: str
    category: ActionCategory
    risk: RiskLevel
    payload: builtins.type[Payload]
    payload_hint: str
    execute: Executor
    estimate_cost: Callable[[Any], float] = lambda _p: 0.0


CATALOG: dict[str, ActionDefinition] = {
    d.type: d
    for d in (
        ActionDefinition(
            "create_email_campaign_draft",
            "Draft email campaign",
            "Create an UNSENT email campaign draft in Email Campaigns for human review.",
            "draft",
            "low",
            EmailDraftPayload,
            '{"title":string,"subject":string,"previewText":string|null,"content":string (full email body, may use {{first_name}} and {{company}}),'
            '"audienceSegment":"all_contacts"|"hot_leads"|"customers"|"enterprise_b2b"}',
            _email_draft,
        ),
        ActionDefinition(
            "create_sequence_draft",
            "Draft nurture sequence",
            "Create a multi-step email/WhatsApp nurture sequence in DRAFT status (nothing is sent until leads are enrolled).",
            "draft",
            "low",
            SequenceDraftPayload,
            '{"name":string,"description":string|null,"channel":"email"|"whatsapp"|"omnichannel","steps":[{"channel":"email"|"whatsapp",'
            '"delayDays":number (0 = immediately),"delayHours":number,"subject":string|null (email only),"body":string (may use {{first_name}} and {{company}})}] (1-7 steps)}',
            _sequence_draft,
        ),
        ActionDefinition(
            "enroll_leads_in_sequence",
            "Enroll leads in sequence",
            "Activate a sequence and enroll matching CRM leads. The dispatch worker then sends the steps to real contacts — this is CUSTOMER-FACING.",
            "outreach",
            "medium",
            EnrollLeadsPayload,
            '{"sequenceId":string|null,"sequenceName":string|null (use the exact name of a sequence drafted earlier in this plan),'
            '"stages":["New Lead"|"Contacted"|"Discovery"|"Proposal"|"Negotiation"],"maxLeads":number (1-500)}',
            _enroll,
        ),
        ActionDefinition(
            "create_internal_memo",
            "Publish internal memo",
            "Publish an internal memo to the team (Mail & Memos). Internal only.",
            "internal",
            "low",
            MemoPayload,
            '{"title":string,"content":string (markdown),"category":"Executive"|"Strategic"|"Operational"|"Urgent",'
            '"priority":"Low"|"Normal"|"High"|"Urgent","targetAudience":"All Team"|"Board of Directors"|"Sales & Marketing"|"Operations"}',
            _memo,
        ),
        ActionDefinition(
            "create_follow_up_tasks",
            "Create follow-up tasks",
            "Create CRM follow-up tasks for stale open deals that have no pending task. Internal only.",
            "internal",
            "low",
            FollowUpPayload,
            '{"stages":["New Lead"|"Contacted"|"Discovery"|"Proposal"|"Negotiation"],"staleDays":number (no update for N days),'
            '"title":string,"description":string|null,"dueInDays":number,"maxTasks":number (1-100)}',
            _follow_ups,
        ),
        ActionDefinition(
            "create_marketing_project",
            "Open Marketing OS project",
            "Open a budgeted Marketing OS project (goal, budget, CAC ceiling, channel plan). Commits budget — treated as spend.",
            "spend",
            "medium",
            MarketingProjectPayload,
            '{"title":string,"objectiveType":"revenue"|"customer_acquisition"|"brand_awareness"|"market_share"|"product_launch",'
            '"targetRevenue":number,"targetCount":number,"targetUnit":string,"budgetTotal":number,"budgetCurrency":"NGN"|"USD"|...,'
            '"cacCeiling":number,"deadlineInDays":number,"channelPlan":[{"channel":string,"allocationPct":number,"rationale":string}]}',
            _marketing_project,
            estimate_cost=lambda p: max(0.0, float(p.budget_total)),
        ),
        ActionDefinition(
            "pause_campaign",
            "Pause campaign",
            "Pause an underperforming paid campaign in MoniGrot (e.g. CPA above ceiling). Affects spend decisions.",
            "spend",
            "medium",
            PauseCampaignPayload,
            '{"campaignName":string (exact name from the data),"reason":string}',
            _pause_campaign,
        ),
        ActionDefinition(
            "reallocate_project_budget",
            "Reallocate project budget",
            "Move unspent budget from one active Marketing OS project to another (same currency). Commits budget.",
            "spend",
            "medium",
            ReallocateBudgetPayload,
            '{"fromProjectTitle":string,"toProjectTitle":string,"amount":number,"reason":string}',
            _reallocate,
            estimate_cost=lambda p: float(p.amount),
        ),
        ActionDefinition(
            "create_promo_banner",
            "Draft storefront promo banner",
            "Create an INACTIVE storefront promo banner draft for human review.",
            "draft",
            "low",
            PromoBannerPayload,
            '{"title":string,"bannerText":string,"promoCode":string|null (A-Z0-9_-),"actionUrl":string|null,'
            '"buttonText":string|null,"expiresInDays":number|null}',
            _promo_banner,
        ),
    )
}


def catalog_for_prompt() -> str:
    lines = [
        f"- {d.type} [{d.category}, {d.risk} risk]: {d.description}\n  payload: {d.payload_hint}"
        for d in CATALOG.values()
    ]
    lines.append(
        f"- {ADVISORY_TYPE} [advisory]: Anything else — a recommendation a human must carry out.\n  payload: {{}}"
    )
    return "\n".join(lines)


@dataclass(frozen=True)
class Validated:
    definition: ActionDefinition
    payload: Payload
    estimated_cost: float


def validate_proposed_action(type_: str, payload_json: str) -> Validated | str:
    """Returns a Validated action, or the reason it cannot be executed ('advisory' for advisory items)."""
    definition = CATALOG.get(type_)
    if definition is None:
        return "advisory" if type_ == ADVISORY_TYPE else f'Unknown action type "{type_}"'
    try:
        raw = json.loads(payload_json) if payload_json else {}
    except ValueError:
        return "Payload was not valid JSON"
    try:
        payload = definition.payload.model_validate(raw)
    except ValidationError as exc:
        issues = "; ".join(f"{'.'.join(str(x) for x in e['loc']) or '(root)'} {e['msg']}" for e in exc.errors()[:3])
        return f"Invalid payload: {issues}"
    cost = definition.estimate_cost(payload)
    return Validated(definition, payload, cost if cost == cost else 0.0)
