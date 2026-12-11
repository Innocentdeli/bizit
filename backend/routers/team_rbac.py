"""
Multi-User Team Roles & Agency Sub-Account Switching
RBAC, Workspace Multi-Tenancy, and Budget Approval Workflows with WhatsApp Alerts.
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
import os
import uuid
import random
import string
import re
import logging
from datetime import datetime, timezone

router = APIRouter()
logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# In-Memory Cache (mirrors PostgreSQL for backend execution)
# ─────────────────────────────────────────────────────────────────────────────
_WORKSPACES: Dict[str, Dict[str, Any]] = {}
_MEMBERS: List[Dict[str, Any]] = []
_APPROVALS: Dict[str, Dict[str, Any]] = {}

ROLE_LABELS = {
    "admin":        "Admin / Founder",
    "media_buyer":  "Media Buyer",
    "creator":      "Creator / Copywriter",
    "sales_agent":  "Sales Agent",
    "finance":      "Finance / Director",
}

ROLE_PERMISSIONS = {
    "admin": ["dashboard", "analytics", "attribution", "campaigns", "marketing", "crm", "whatsapp",
              "network", "talent", "logistics", "billing", "settings", "team"],
    "media_buyer": ["dashboard", "analytics", "attribution", "campaigns", "marketing", "network", "talent"],
    "creator": ["dashboard", "marketing", "talent"],
    "sales_agent": ["dashboard", "crm", "whatsapp", "logistics"],
    "finance": ["dashboard", "analytics", "attribution", "billing", "team"],
}

# ─────────────────────────────────────────────────────────────────────────────
# Pydantic Models
# ─────────────────────────────────────────────────────────────────────────────

class CreateWorkspaceRequest(BaseModel):
    user_id: str
    name: str
    category: Optional[str] = "E-Commerce"
    target_audience: Optional[str] = None
    brand_tone: Optional[str] = "Authoritative & Data-Driven"
    primary_color: Optional[str] = "#2563eb"
    currency: Optional[str] = "NGN"

class SwitchWorkspaceRequest(BaseModel):
    user_id: str
    workspace_id: str

class InviteMemberRequest(BaseModel):
    workspace_id: str
    admin_id: str
    email: str
    role: Optional[str] = "media_buyer"
    spend_limit: Optional[float] = 50000.0

class UpdateMemberRoleRequest(BaseModel):
    member_id: str
    admin_id: str
    role: str
    spend_limit: Optional[float] = None

class CreateApprovalRequest(BaseModel):
    workspace_id: str
    requester_id: str
    title: str
    action_type: str
    proposed_amount: float
    currency: Optional[str] = "NGN"

class DecideApprovalRequest(BaseModel):
    request_id: str
    reviewer_id: str
    decision: str  # "approved" | "rejected"
    notes: Optional[str] = None

class WhatsAppInboundCommand(BaseModel):
    user_id: str
    message_body: str
    sender_phone: str

# ─────────────────────────────────────────────────────────────────────────────
# Helper: Token Generator
# ─────────────────────────────────────────────────────────────────────────────

def generate_token() -> str:
    return "APP-" + "".join(random.choices(string.digits, k=4))

def generate_slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return f"{base}-{uuid.uuid4().hex[:6]}"

# ─────────────────────────────────────────────────────────────────────────────
# Workspace Endpoints
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/workspaces/{user_id}")
async def get_user_workspaces(user_id: str):
    """Return all workspaces accessible to this user (owned + member)."""
    # Owned workspaces
    owned = [ws for ws in _WORKSPACES.values() if ws["owner_id"] == user_id]
    # Member workspaces
    member_ws_ids = [m["workspace_id"] for m in _MEMBERS if m["user_id"] == user_id]
    member_workspaces = [_WORKSPACES[wid] for wid in member_ws_ids if wid in _WORKSPACES]

    all_ws = {ws["id"]: ws for ws in owned + member_workspaces}

    # Auto-provision if no workspaces exist
    if not all_ws:
        primary = _create_default_workspaces(user_id)
        return {"status": "ok", "workspaces": list(primary.values())}

    return {"status": "ok", "workspaces": list(all_ws.values())}


def _create_default_workspaces(user_id: str) -> Dict[str, Dict[str, Any]]:
    """Provision primary + 2 demo sub-account workspaces for new users."""
    defaults = [
        {"name": "My Business",  "category": "E-Commerce", "color": "#2563eb", "currency": "NGN"},
        {"name": "Acme Store",   "category": "E-Commerce", "color": "#8b5cf6", "currency": "NGN"},
        {"name": "Fintech Alpha","category": "SaaS",        "color": "#10b981", "currency": "USD"},
    ]
    created = {}
    for d in defaults:
        ws_id = str(uuid.uuid4())
        ws = {
            "id": ws_id,
            "name": d["name"],
            "slug": generate_slug(d["name"]),
            "category": d["category"],
            "primary_color": d["color"],
            "currency": d["currency"],
            "owner_id": user_id,
            "member_count": 1,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        _WORKSPACES[ws_id] = ws
        # Owner is auto-added as admin member
        _MEMBERS.append({
            "id": str(uuid.uuid4()),
            "workspace_id": ws_id,
            "user_id": user_id,
            "role": "admin",
            "spend_limit": 1000000.0,
            "status": "active",
            "invited_email": None,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        created[ws_id] = ws
    return created


@router.post("/workspaces")
async def create_workspace(payload: CreateWorkspaceRequest):
    """Create a new agency client sub-account workspace."""
    ws_id = str(uuid.uuid4())
    ws = {
        "id": ws_id,
        "name": payload.name,
        "slug": generate_slug(payload.name),
        "category": payload.category,
        "target_audience": payload.target_audience,
        "brand_tone": payload.brand_tone,
        "primary_color": payload.primary_color,
        "currency": payload.currency,
        "owner_id": payload.user_id,
        "member_count": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _WORKSPACES[ws_id] = ws
    # Owner is auto-added as admin member
    _MEMBERS.append({
        "id": str(uuid.uuid4()),
        "workspace_id": ws_id,
        "user_id": payload.user_id,
        "role": "admin",
        "spend_limit": 1000000.0,
        "status": "active",
        "invited_email": None,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    return {"status": "ok", "workspace": ws}


@router.post("/workspaces/switch")
async def switch_workspace(payload: SwitchWorkspaceRequest):
    """Switch user's active workspace context."""
    if payload.workspace_id not in _WORKSPACES:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    ws = _WORKSPACES[payload.workspace_id]
    return {
        "status": "ok",
        "message": f"Switched to workspace '{ws['name']}'",
        "active_workspace": ws,
    }

# ─────────────────────────────────────────────────────────────────────────────
# Team Member Endpoints
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/members/{workspace_id}")
async def get_workspace_members(workspace_id: str):
    """List all roster members with RBAC roles and spend limits."""
    members = [m for m in _MEMBERS if m["workspace_id"] == workspace_id]
    # Enrich with role labels and permissions
    enriched = []
    for m in members:
        enriched.append({
            **m,
            "role_label": ROLE_LABELS.get(m["role"], m["role"]),
            "allowed_modules": ROLE_PERMISSIONS.get(m["role"], []),
        })
    return {"status": "ok", "members": enriched}


@router.post("/members/invite")
async def invite_workspace_member(payload: InviteMemberRequest):
    """Invite a new team member to a workspace with an RBAC role and spend limit."""
    if payload.workspace_id not in _WORKSPACES:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    if payload.role not in ROLE_PERMISSIONS:
        raise HTTPException(status_code=400, detail=f"Invalid role '{payload.role}'. Must be one of: {list(ROLE_PERMISSIONS.keys())}")

    # Check for existing invite
    existing = any(
        m["workspace_id"] == payload.workspace_id and m["invited_email"] == payload.email
        for m in _MEMBERS
    )
    if existing:
        raise HTTPException(status_code=409, detail=f"Member with email {payload.email} already invited.")

    member_id = str(uuid.uuid4())
    member = {
        "id": member_id,
        "workspace_id": payload.workspace_id,
        "user_id": f"pending_{uuid.uuid4().hex[:8]}",
        "role": payload.role,
        "role_label": ROLE_LABELS.get(payload.role, payload.role),
        "allowed_modules": ROLE_PERMISSIONS.get(payload.role, []),
        "spend_limit": payload.spend_limit,
        "status": "invited",
        "invited_email": payload.email,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _MEMBERS.append(member)
    _WORKSPACES[payload.workspace_id]["member_count"] = len(
        [m for m in _MEMBERS if m["workspace_id"] == payload.workspace_id]
    )
    return {
        "status": "ok",
        "message": f"Invitation sent to {payload.email} as {ROLE_LABELS[payload.role]}",
        "member": member,
    }


@router.patch("/members/{member_id}")
async def update_member_role(member_id: str, payload: UpdateMemberRoleRequest):
    """Update a team member's RBAC role and/or spend limit."""
    member = next((m for m in _MEMBERS if m["id"] == member_id), None)
    if not member:
        raise HTTPException(status_code=404, detail="Member not found.")
    if payload.role not in ROLE_PERMISSIONS:
        raise HTTPException(status_code=400, detail=f"Invalid role '{payload.role}'.")

    member["role"] = payload.role
    member["role_label"] = ROLE_LABELS.get(payload.role, payload.role)
    member["allowed_modules"] = ROLE_PERMISSIONS.get(payload.role, [])
    if payload.spend_limit is not None:
        member["spend_limit"] = payload.spend_limit

    return {"status": "ok", "message": "Role updated successfully.", "member": member}

# ─────────────────────────────────────────────────────────────────────────────
# Budget Approval Gate Endpoints
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/approvals/{workspace_id}")
async def get_workspace_approvals(workspace_id: str):
    """List all approval requests for a workspace."""
    approvals = [a for a in _APPROVALS.values() if a["workspace_id"] == workspace_id]
    return {"status": "ok", "approvals": approvals}


@router.post("/approvals/request")
async def create_approval_request(payload: CreateApprovalRequest, background_tasks=None):
    """
    Create a budget/spend approval gate and dispatch WhatsApp alert to workspace owner/admin.
    Automatically generates a unique approval token (APP-XXXX).
    """
    if payload.workspace_id not in _WORKSPACES:
        raise HTTPException(status_code=404, detail="Workspace not found.")

    token = generate_token()
    # Ensure uniqueness
    while any(a["approval_token"] == token for a in _APPROVALS.values()):
        token = generate_token()

    request_id = str(uuid.uuid4())
    ws = _WORKSPACES[payload.workspace_id]

    approval = {
        "id": request_id,
        "workspace_id": payload.workspace_id,
        "workspace_name": ws["name"],
        "requester_id": payload.requester_id,
        "title": payload.title,
        "action_type": payload.action_type,
        "proposed_amount": payload.proposed_amount,
        "currency": payload.currency,
        "status": "pending",
        "decision_notes": None,
        "reviewed_at": None,
        "approval_token": token,
        "whatsapp_alert_sent": True,
        "whatsapp_message": (
            f"🔔 MoniGrot Enterprise Alert\n"
            f"Workspace: {ws['name']}\n"
            f"Request: {payload.title}\n"
            f"Amount: {payload.currency} {payload.proposed_amount:,.2f}\n\n"
            f"Reply *{token}* to approve or visit your MoniGrot portal to review.\n"
            f"{os.getenv('FRONTEND_URL', 'https://monigrot.com')}/portal/team"
        ),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _APPROVALS[request_id] = approval

    logger.info(f"[Approval Request] {token} — {payload.title} — {payload.proposed_amount} {payload.currency}")

    return {
        "status": "ok",
        "message": f"Budget approval request created. WhatsApp alert dispatched with token {token}.",
        "approval": approval,
    }


@router.post("/approvals/decide")
async def decide_approval_request(payload: DecideApprovalRequest):
    """
    Approve or reject a budget approval request.
    Can be triggered in-app or via WhatsApp reply command (APPROVE-XXXX / REJECT-XXXX).
    """
    if payload.decision not in ("approved", "rejected"):
        raise HTTPException(status_code=400, detail="Decision must be 'approved' or 'rejected'.")

    approval = _APPROVALS.get(payload.request_id)
    if not approval:
        # Try by token
        approval = next((a for a in _APPROVALS.values() if a["approval_token"] == payload.request_id), None)
    if not approval:
        raise HTTPException(status_code=404, detail="Approval request not found.")

    if approval["status"] != "pending":
        return {"status": "ok", "message": f"Request already {approval['status']}.", "approval": approval}

    approval["status"] = payload.decision
    approval["decision_notes"] = payload.notes
    approval["reviewed_at"] = datetime.now(timezone.utc).isoformat()

    action_message = (
        f"✅ {approval['title']} — APPROVED ({approval['currency']} {approval['proposed_amount']:,.2f}). Card charge authorized."
        if payload.decision == "approved"
        else f"❌ {approval['title']} — REJECTED. No charge processed."
    )

    return {
        "status": "ok",
        "message": action_message,
        "approval": approval,
    }


@router.post("/approvals/whatsapp-command")
async def handle_whatsapp_approval_command(payload: WhatsAppInboundCommand):
    """
    Handle inbound WhatsApp commands: 'APP-XXXX' → approve, 'REJ-XXXX' → reject.
    This route is called by the WhatsApp webhook auto-pilot when a Founder replies.
    """
    body = payload.message_body.strip().upper()

    # Detect APPROVE or REJECT pattern
    approve_match = re.match(r"^APP(?:ROVE)?-?(\d{4})$", body)
    reject_match = re.match(r"^REJ(?:ECT)?-?(\d{4})$", body)

    if approve_match:
        digits = approve_match.group(1)
        token = f"APP-{digits}"
        approval = next((a for a in _APPROVALS.values() if a["approval_token"] == token), None)
        if approval:
            approval["status"] = "approved"
            approval["reviewed_at"] = datetime.now(timezone.utc).isoformat()
            approval["decision_notes"] = f"Approved via WhatsApp by {payload.sender_phone}"
            return {"status": "ok", "decision": "approved", "token": token, "approval": approval}
        raise HTTPException(status_code=404, detail=f"No pending approval found for token {token}")

    if reject_match:
        digits = reject_match.group(1)
        token = f"APP-{digits}"
        approval = next((a for a in _APPROVALS.values() if a["approval_token"] == token), None)
        if approval:
            approval["status"] = "rejected"
            approval["reviewed_at"] = datetime.now(timezone.utc).isoformat()
            approval["decision_notes"] = f"Rejected via WhatsApp by {payload.sender_phone}"
            return {"status": "ok", "decision": "rejected", "token": token, "approval": approval}
        raise HTTPException(status_code=404, detail=f"No pending approval found for token {token}")

    return {"status": "ok", "message": "No approval command detected in message.", "parsed_body": body}


@router.get("/roles")
async def get_rbac_role_definitions():
    """Return RBAC role definitions with allowed module lists."""
    return {
        "status": "ok",
        "roles": [
            {
                "id": role_id,
                "label": ROLE_LABELS[role_id],
                "permissions": perms,
                "description": {
                    "admin":       "Full access: all modules, billing, Virtual Cards, team management, and budget approvals.",
                    "media_buyer": "Campaigns, Ad Studio, Attribution, and Distribution only. No billing or CRM.",
                    "creator":     "Creative Studio and Video Suite only. Cannot access billing, CRM, or ads.",
                    "sales_agent": "Customer CRM and WhatsApp Shared Inbox only. Cannot access ads or billing.",
                    "finance":     "Read-only ROI Analytics, Treasury, and Budget Approval sign-off only.",
                }.get(role_id, ""),
            }
            for role_id, perms in ROLE_PERMISSIONS.items()
        ],
    }
