"""Session guards: kill switch, provider check, concurrency slot, rate limit, credits."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from executive_service.config import Settings
from executive_service.db.models import (
    CreditAccount,
    CreditLedger,
    ExecutiveAgentConfig,
    ExecutiveSession,
    ExecutiveTenantLimit,
)
from executive_service.db.session import session_scope
from executive_service.domain.agents import EXECUTIVE_ORDER
from executive_service.ids import new_id, utcnow
from executive_service.logging_setup import get_logger

log = get_logger(__name__)

# Mirrors dima/src/lib/creative-config.ts so wallets behave identically on both sides.
TRIAL_CREDITS = 40
TRIAL_DAYS = 30


class GuardError(Exception):
    def __init__(self, code: str, status: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        from executive_service.observability import GUARD_REJECTIONS

        GUARD_REJECTIONS.labels(code).inc()


def month_start() -> datetime:
    now = utcnow()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def token_usage(db: AsyncSession, settings: Settings, user_id: str) -> dict[str, int | None]:
    """Tokens used this calendar month (UTC) and the effective budget (None = unlimited)."""
    used = await db.scalar(
        select(func.coalesce(func.sum(ExecutiveSession.input_tokens + ExecutiveSession.output_tokens), 0)).where(
            ExecutiveSession.user_id == user_id, ExecutiveSession.created_at >= month_start()
        )
    )
    override = await db.scalar(
        select(ExecutiveTenantLimit.monthly_token_budget).where(ExecutiveTenantLimit.user_id == user_id)
    )
    budget = override if override is not None else settings.monthly_token_budget
    return {"usedTokens": int(used or 0), "budgetTokens": budget if budget and budget > 0 else None}


@dataclass(frozen=True)
class AgentRuntime:
    enabled: bool = True
    model: str | None = None
    temperature: float | None = None
    prompt_addendum: str | None = None
    voting_weight: float = 1.0


@dataclass(frozen=True)
class RuntimeConfig:
    platform_enabled: bool
    agents: dict[str, AgentRuntime] = field(default_factory=dict)

    def agent(self, agent_id: str) -> AgentRuntime:
        return self.agents.get(agent_id, AgentRuntime())


async def load_runtime_config(settings: Settings) -> RuntimeConfig:
    try:
        async with session_scope() as db:
            rows = {r.agent_id: r for r in (await db.scalars(select(ExecutiveAgentConfig))).all()}
    except Exception as exc:
        log.error("agent config load failed", extra={"evt": "executive.config_load_failed", "error": str(exc)})
        rows = {}
    agents = {
        aid: AgentRuntime(
            enabled=r.enabled,
            model=r.model,
            temperature=r.temperature,
            prompt_addendum=r.prompt_addendum,
            voting_weight=r.voting_weight or 1.0,
        )
        if (r := rows.get(aid))
        else AgentRuntime()
        for aid in (*EXECUTIVE_ORDER, "chair")
    }
    platform = rows.get("platform")
    return RuntimeConfig(platform_enabled=settings.enabled and (platform.enabled if platform else True), agents=agents)


def assert_available(settings: Settings, cfg: RuntimeConfig) -> None:
    if not cfg.platform_enabled:
        raise GuardError("disabled", 503, "The AI executive board is currently disabled by the platform administrator.")
    if not settings.ai_configured:
        raise GuardError("ai_unavailable", 503, "The AI provider is not configured on this server.")


def validate_topic(raw: object, max_chars: int) -> str:
    topic = " ".join(raw.split()) if isinstance(raw, str) else ""
    if len(topic) < 8:
        raise GuardError("invalid_topic", 400, "Describe the decision in at least a short sentence.")
    if len(topic) > max_chars:
        raise GuardError("invalid_topic", 400, f"Keep the topic under {max_chars} characters.")
    return topic


async def reap_stale_sessions(settings: Settings) -> int:
    async with session_scope() as db:
        res = await db.execute(
            update(ExecutiveSession)
            .where(
                ExecutiveSession.status == "running",
                ExecutiveSession.created_at < utcnow() - timedelta(seconds=settings.stale_session_s),
            )
            .values(
                status="failed",
                error="interrupted: Session did not complete (worker restarted or timed out).",
                completed_at=utcnow(),
            )
        )
        return int(res.rowcount or 0)  # type: ignore[attr-defined]


async def open_session(
    settings: Settings, *, user_id: str, workspace_id: str | None, kind: str, trigger: str, topic: str
) -> str:
    """Atomically reserves a session slot: one running session per merchant and an hourly cap.

    A transaction-scoped Postgres advisory lock on the user id serialises concurrent requests
    across all service workers/processes.
    """
    await reap_stale_sessions(settings)
    async with session_scope() as db:
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"executive:{user_id}"})
        running = await db.scalar(
            select(func.count())
            .select_from(ExecutiveSession)
            .where(ExecutiveSession.user_id == user_id, ExecutiveSession.status == "running")
        )
        if running:
            raise GuardError(
                "busy", 409, "A board session is already in progress for this business. Wait for it to finish."
            )
        last_hour = await db.scalar(
            select(func.count())
            .select_from(ExecutiveSession)
            .where(ExecutiveSession.user_id == user_id, ExecutiveSession.created_at >= utcnow() - timedelta(hours=1))
        )
        usage = await token_usage(db, settings, user_id)
        budget = usage["budgetTokens"]
        if budget is not None and (usage["usedTokens"] or 0) >= budget:
            raise GuardError(
                "budget_exceeded",
                429,
                "You've reached this month's AI usage limit. It resets on the 1st of next month.",
            )
        if (last_hour or 0) >= settings.max_sessions_per_hour:
            raise GuardError(
                "rate_limited",
                429,
                f"Limit of {settings.max_sessions_per_hour} board sessions per hour reached. Try again later.",
            )
        row = ExecutiveSession(
            id=new_id(),
            user_id=user_id,
            workspace_id=workspace_id,
            kind=kind,
            trigger=trigger,
            topic=topic,
            status="running",
        )
        db.add(row)
        return row.id


# ─── Credits (compatible with dima/src/lib/credits.ts) ───────────────────────


@dataclass(frozen=True)
class CreditSplit:
    trial: int
    paid: int


async def _get_or_create_account(user_id: str) -> CreditAccount:
    async with session_scope() as db:
        acc = await db.get(CreditAccount, user_id)
        if acc is not None:
            return acc
    try:
        async with session_scope() as db:
            acc = CreditAccount(
                user_id=user_id,
                trial_balance=TRIAL_CREDITS,
                trial_ends_at=utcnow() + timedelta(days=TRIAL_DAYS),
                paid_balance=0,
            )
            db.add(acc)
            db.add(
                CreditLedger(
                    id=new_id(),
                    user_id=user_id,
                    delta=TRIAL_CREDITS,
                    reason="trial_grant",
                    ref_id=user_id,
                    balance_after=TRIAL_CREDITS,
                )
            )
            return acc
    except IntegrityError:
        async with session_scope() as db:
            winner = await db.get(CreditAccount, user_id)
            if winner is None:
                raise
            return winner


async def charge_session(user_id: str, session_id: str, cost: int, kind: str) -> CreditSplit | None:
    if cost <= 0:
        return None
    for _ in range(6):
        acc = await _get_or_create_account(user_id)
        now = utcnow()
        trial = acc.trial_balance if acc.trial_ends_at > now else 0
        available = trial + acc.paid_balance
        if available < cost:
            expired = acc.trial_ends_at <= now
            raise GuardError(
                "insufficient_credits",
                402,
                f"Your free trial has ended. This needs {cost} credits — buy a credit pack to continue."
                if expired
                else f"Not enough credits: this needs {cost}, you have {available}.",
            )
        use_trial = min(trial, cost)
        use_paid = cost - use_trial
        async with session_scope() as db:
            res = await db.execute(
                update(CreditAccount)
                .where(
                    CreditAccount.user_id == user_id,
                    CreditAccount.trial_balance == acc.trial_balance,
                    CreditAccount.paid_balance == acc.paid_balance,
                )
                .values(
                    trial_balance=CreditAccount.trial_balance - use_trial,
                    paid_balance=CreditAccount.paid_balance - use_paid,
                    updated_at=now,
                )
            )
            if (res.rowcount or 0) == 1:  # type: ignore[attr-defined]
                db.add(
                    CreditLedger(
                        id=new_id(),
                        user_id=user_id,
                        delta=-cost,
                        reason=f"spend:{kind}",
                        ref_id=session_id,
                        balance_after=available - cost,
                    )
                )
                await db.execute(
                    update(ExecutiveSession).where(ExecutiveSession.id == session_id).values(credits_charged=cost)
                )
                return CreditSplit(use_trial, use_paid)
    raise GuardError("credits_busy", 409, "Credit balance is busy, please retry.")


async def refund_session(user_id: str, session_id: str, split: CreditSplit | None) -> None:
    if split is None or split.trial + split.paid <= 0:
        return
    try:
        acc = await _get_or_create_account(user_id)
        restore_trial = split.trial if acc.trial_ends_at > utcnow() else 0
        restored = restore_trial + split.paid
        async with session_scope() as db:
            db.add(
                CreditLedger(
                    id=new_id(),
                    user_id=user_id,
                    delta=restored,
                    reason="refund",
                    ref_id=f"executive:{session_id}",
                    balance_after=(acc.trial_balance if acc.trial_ends_at > utcnow() else 0)
                    + acc.paid_balance
                    + restored,
                )
            )
            await db.flush()  # unique (reason, refId) makes refunds idempotent
            await db.execute(
                update(CreditAccount)
                .where(CreditAccount.user_id == user_id)
                .values(
                    trial_balance=CreditAccount.trial_balance + restore_trial,
                    paid_balance=CreditAccount.paid_balance + split.paid,
                )
            )
    except IntegrityError:
        pass  # already refunded
    except Exception as exc:
        log.error(
            "refund failed", extra={"evt": "executive.refund_failed", "session_id": session_id, "error": str(exc)}
        )
