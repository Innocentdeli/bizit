"""Action-item lifecycle: persist proposals with a policy decision, then execute exactly once.

  proposed ─policy─▶ approved (auto)  ─▶ executing ─▶ executed | failed
                  ├▶ pending_approval ─human─▶ approved | rejected
                  └▶ manual (advisory — a human carries it out)

Execution is guarded by a compare-and-set on status, so a double click, a
retry and a cron tick can never run the same action twice. Each execution is
its own transaction: an executor failure rolls back its partial writes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Literal

from pydantic import ValidationError
from sqlalchemy import select, update

from executive_service.actions.catalog import (
    ADVISORY_TYPE,
    CATALOG,
    ExecutorContext,
    Validated,
    validate_proposed_action,
)
from executive_service.data.queries import Scope
from executive_service.db.models import ExecutiveActionItem
from executive_service.db.session import session_scope
from executive_service.domain.agents import EXECUTIVES, is_executive_id
from executive_service.domain.policy import AutonomyProfile, evaluate_action_policy
from executive_service.domain.public import ADVISORY_REASON, public_action
from executive_service.domain.schemas import ActionItemView, ProposedAction
from executive_service.ids import new_id, utcnow
from executive_service.logging_setup import get_logger
from executive_service.observability import ACTIONS

log = get_logger(__name__)
Decision = Literal["approve", "reject", "retry", "complete"]


class ActionError(Exception):
    def __init__(self, code: str, status: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message


def to_public_view(a: ExecutiveActionItem) -> ActionItemView:
    """Merchant-safe projection: no action slugs, payload internals or raw errors."""
    pub = public_action(to_view(a).wire())
    return ActionItemView.model_validate({**pub, "type": ""})


def to_view(a: ExecutiveActionItem) -> ActionItemView:
    return ActionItemView(
        id=a.id,
        session_id=a.session_id,
        owner_agent_id=a.owner_agent_id,
        type=a.type,
        title=a.title,
        rationale=a.rationale,
        priority=a.priority,
        kpi=a.kpi,
        estimated_cost=a.estimated_cost,
        risk_level=a.risk_level,
        status=a.status,
        requires_approval=a.requires_approval,
        policy_reason=a.policy_reason,
        due_at=a.due_at.isoformat() + "Z" if a.due_at else None,
        created_at=a.created_at.isoformat() + "Z",
        result=a.result,
        error=a.error,
    )


async def persist_proposed_actions(
    *,
    session_id: str,
    scope: Scope,
    actions: Sequence[ProposedAction],
    autonomy: AutonomyProfile | None,
    session_requires_approval: bool,
    forced_approval: Mapping[int, str] | None = None,
) -> list[ExecutiveActionItem]:
    rows: list[ExecutiveActionItem] = []
    base = utcnow()
    async with session_scope() as db:
        for i, a in enumerate(actions):
            v = validate_proposed_action(a.type, a.payload_json)
            forced = (forced_approval or {}).get(i)
            internal_detail: str | None = None
            if isinstance(v, Validated):
                decision = evaluate_action_policy(
                    category=v.definition.category,
                    risk=v.definition.risk,
                    estimated_cost=max(v.estimated_cost, a.estimated_cost),
                    autonomy=autonomy,
                    session_requires_approval=session_requires_approval,
                )
                if forced and decision.disposition == "auto":
                    status, needs, reason = "pending_approval", True, forced
                else:
                    status = {"auto": "approved", "approval": "pending_approval", "manual": "manual"}[
                        decision.disposition
                    ]
                    needs = decision.disposition == "approval"
                    reason = f"{decision.reason} Reviewer note: {forced}" if forced else decision.reason
                type_, payload, risk, cost = (
                    a.type,
                    v.payload.model_dump(by_alias=True, mode="json"),
                    v.definition.risk,
                    max(v.estimated_cost, a.estimated_cost),
                )
            else:
                type_, payload, risk, cost = ADVISORY_TYPE, {}, "low", a.estimated_cost
                status, needs = "manual", False
                reason = (
                    "Advisory action — no automated executor; assigned for a human to carry out."
                    if v == "advisory"
                    else f'Converted to advisory: proposed "{a.type}" could not be executed safely ({v}).'
                )
                internal_detail = None if v == "advisory" else reason
                reason = ADVISORY_REASON
            row = ExecutiveActionItem(
                id=new_id(),
                session_id=session_id,
                user_id=scope.user_id,
                owner_agent_id=a.owner_agent_id if is_executive_id(a.owner_agent_id) else "strategy",
                type=type_,
                title=a.title,
                rationale=a.rationale + (f"\nTarget: {a.target}" if a.target else ""),
                payload=payload,
                priority=a.priority,
                kpi=a.kpi or None,
                estimated_cost=cost,
                risk_level=risk,
                due_at=utcnow() + timedelta(days=a.due_in_days),
                status=status,
                requires_approval=needs,
                policy_reason=reason,
                error=internal_detail,
                # strictly increasing creation times keep execution order stable
                created_at=base + timedelta(milliseconds=i),
                updated_at=base,
            )
            db.add(row)
            rows.append(row)
    return rows


async def execute_action(action_id: str, scope: Scope) -> ExecutiveActionItem:
    async with session_scope() as db:
        claimed = await db.execute(
            update(ExecutiveActionItem)
            .where(
                ExecutiveActionItem.id == action_id,
                ExecutiveActionItem.user_id == scope.user_id,
                ExecutiveActionItem.status == "approved",
            )
            .values(status="executing", updated_at=utcnow())
        )
        item = await db.scalar(
            select(ExecutiveActionItem).where(
                ExecutiveActionItem.id == action_id, ExecutiveActionItem.user_id == scope.user_id
            )
        )
    if item is None:
        raise ActionError("not_found", 404, "Action not found.")
    if (claimed.rowcount or 0) == 0:  # type: ignore[attr-defined]
        return item

    definition = CATALOG.get(item.type)
    try:
        if definition is None:
            raise ValueError(f'No executor for action type "{item.type}"')
        payload = definition.payload.model_validate(item.payload)  # re-validate: the stored payload is the contract
        owner = EXECUTIVES[item.owner_agent_id].title if is_executive_id(item.owner_agent_id) else "Executive Board"  # type: ignore[index]
        async with session_scope() as db:
            result = await definition.execute(db, payload, ExecutorContext(scope, item.session_id, item.id, owner))
        status, err = "executed", None
        log.info(
            "action executed", extra={"evt": "executive.action_executed", "action_id": action_id, "type": item.type}
        )
    except Exception as exc:
        # Business rule violations raised by executors (ValueError) are safe to show the merchant;
        # anything else (DB/driver/validation internals) is kept for admins only.
        safe = isinstance(exc, ValueError) and not isinstance(exc, ValidationError)
        result, status, err = (
            None,
            "failed",
            (f"user:{exc}" if safe else f"internal: {type(exc).__name__}: {exc}")[:2000],
        )
        log.error(
            "action failed",
            extra={"evt": "executive.action_failed", "action_id": action_id, "type": item.type, "error": err},
        )

    ACTIONS.labels(item.type, status).inc()
    async with session_scope() as db:
        await db.execute(
            update(ExecutiveActionItem)
            .where(ExecutiveActionItem.id == action_id)
            .values(
                status=status,
                result=result,
                error=err,
                executed_at=utcnow() if status == "executed" else None,
                updated_at=utcnow(),
            )
        )
        fresh = await db.get(ExecutiveActionItem, action_id)
    assert fresh is not None
    return fresh


async def execute_approved_for_session(session_id: str, scope: Scope) -> list[ExecutiveActionItem]:
    """Runs auto-approved actions in proposal order (later actions may depend on earlier drafts)."""
    async with session_scope() as db:
        ids = (
            await db.scalars(
                select(ExecutiveActionItem.id)
                .where(
                    ExecutiveActionItem.session_id == session_id,
                    ExecutiveActionItem.user_id == scope.user_id,
                    ExecutiveActionItem.status == "approved",
                )
                .order_by(ExecutiveActionItem.created_at)
            )
        ).all()
    for aid in ids:
        await execute_action(aid, scope)
    async with session_scope() as db:
        return list(
            (
                await db.scalars(
                    select(ExecutiveActionItem)
                    .where(ExecutiveActionItem.session_id == session_id)
                    .order_by(ExecutiveActionItem.created_at)
                )
            ).all()
        )


_TRANSITIONS: dict[Decision, tuple[tuple[str, ...], str]] = {
    "approve": (("pending_approval",), "approved"),
    "reject": (("pending_approval", "manual"), "rejected"),
    "retry": (("failed",), "approved"),
    "complete": (("manual",), "executed"),
}


async def decide_action(*, scope: Scope, action_id: str, decision: Decision, actor: str) -> ExecutiveActionItem:
    allowed_from, to = _TRANSITIONS[decision]
    now = utcnow()
    async with session_scope() as db:
        item = await db.scalar(
            select(ExecutiveActionItem).where(
                ExecutiveActionItem.id == action_id, ExecutiveActionItem.user_id == scope.user_id
            )
        )
        if item is None:
            raise ActionError("not_found", 404, "Action not found.")
        values: dict[str, object] = {"status": to, "decided_by": actor, "decided_at": now, "updated_at": now}
        if decision == "complete":
            values |= {"executed_at": now, "result": {"completedManuallyBy": actor}}
        moved = await db.execute(
            update(ExecutiveActionItem)
            .where(
                ExecutiveActionItem.id == action_id,
                ExecutiveActionItem.user_id == scope.user_id,
                ExecutiveActionItem.status.in_(allowed_from),
            )
            .values(**values)
        )
        if (moved.rowcount or 0) == 0:  # type: ignore[attr-defined]
            verb = "completed" if decision == "complete" else f"{decision}d"
            raise ActionError("invalid_transition", 409, f'Action is "{item.status}" and cannot be {verb}.')
    if to == "approved":
        return await execute_action(action_id, scope)
    async with session_scope() as db:
        fresh = await db.get(ExecutiveActionItem, action_id)
    assert fresh is not None
    return fresh
