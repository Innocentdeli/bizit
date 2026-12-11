"""Service-to-service authentication.

Next.js (the user-auth boundary) calls this service server-side. Every request
carries an HMAC-SHA256 signature over the method, path, query, timestamp,
acting user and a hash of the body:

    X-Exec-Timestamp: <unix seconds>
    X-Exec-User:      <user id or "">
    X-Exec-Signature: hex(HMAC_SHA256(secret, "v1\\n{ts}\\n{METHOD}\\n{path}\\n{query}\\n{user}\\n{sha256(body)}"))

Requests outside the allowed clock skew are rejected (replay window), and the
comparison is constant-time. The browser never talks to this service.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select

from executive_service.config import Settings, get_settings
from executive_service.db.models import User
from executive_service.db.session import session_scope


def sign(secret: str, *, ts: str, method: str, path: str, query: str, user: str, body: bytes) -> str:
    msg = "\n".join(["v1", ts, method.upper(), path, query, user, hashlib.sha256(body).hexdigest()])
    return hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class Caller:
    user_id: str


async def verify_request(request: Request, settings: Settings) -> str:
    ts = request.headers.get("x-exec-timestamp", "")
    sig = request.headers.get("x-exec-signature", "")
    user = request.headers.get("x-exec-user", "")
    try:
        skew = abs(time.time() - int(ts))
    except ValueError:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, detail={"code": "unauthorized", "error": "Missing or invalid signature."}
        ) from None
    if skew > settings.signature_max_skew_s:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, detail={"code": "unauthorized", "error": "Request signature expired."}
        )
    body = await request.body()
    # Accept the current secret and, during a rotation window, the previous one.
    valid = False
    for secret in settings.service_secrets:
        expected = sign(
            secret, ts=ts, method=request.method, path=request.url.path, query=request.url.query, user=user, body=body
        )
        valid |= hmac.compare_digest(expected, sig)
    if not valid:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, detail={"code": "unauthorized", "error": "Missing or invalid signature."}
        )
    return user


async def require_user(request: Request) -> Caller:
    user = await verify_request(request, get_settings())
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail={"code": "unauthorized", "error": "Sign in required."})
    return Caller(user_id=user)


async def require_platform_admin(request: Request) -> str:
    """Defence in depth: Next.js checks the session; we re-verify the admin's email here."""
    settings = get_settings()
    user = await verify_request(request, settings)
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail={"code": "unauthorized", "error": "Sign in required."})
    async with session_scope() as db:
        email = await db.scalar(select(User.email).where(User.id == user))
    if not email or email.lower() not in settings.admin_emails:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, detail={"code": "forbidden", "error": "Platform admin access required."}
        )
    return email


def require_cron(request: Request) -> None:
    settings = get_settings()
    secret = settings.cron_secret.get_secret_value() if settings.cron_secret else None
    if not secret:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, detail={"code": "unauthorized", "error": "CRON_SECRET is not configured."}
        )
    header = request.headers.get("authorization", "")
    if not hmac.compare_digest(header.encode(), f"Bearer {secret}".encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail={"code": "unauthorized", "error": "Unauthorized"})


CurrentUser = Annotated[Caller, Depends(require_user)]
PlatformAdmin = Annotated[str, Depends(require_platform_admin)]
