"""
Server-to-server guard for endpoints that move money or change approvals.

These endpoints trust identifiers in the request body (user_id, requester
email, ...), so they must only be callable by the MoniGrot web server — never
directly from a browser or the internet. The web server sends a shared secret
in the `X-Internal-Secret` header.

Fail closed: if PULSE_INTERNAL_SECRET is not configured, requests are refused
unless PULSE_ALLOW_UNAUTHENTICATED_INTERNAL=1 is set explicitly (local
development only — never in production).
"""
import hmac
import logging
import os
from typing import Optional

from fastapi import Header, HTTPException

logger = logging.getLogger(__name__)


def _secrets() -> list[str]:
    # A previous secret is accepted during rotation.
    return [s for s in (os.getenv("PULSE_INTERNAL_SECRET"), os.getenv("PULSE_INTERNAL_SECRET_PREVIOUS")) if s]


def require_internal_caller(x_internal_secret: Optional[str] = Header(default=None)) -> None:
    secrets = _secrets()
    if not secrets:
        if os.getenv("PULSE_ALLOW_UNAUTHENTICATED_INTERNAL") == "1":
            return
        logger.error("PULSE_INTERNAL_SECRET is not configured; refusing internal endpoint call")
        raise HTTPException(status_code=503, detail="This service is temporarily unavailable.")
    if not x_internal_secret or not any(
        hmac.compare_digest(x_internal_secret.encode(), s.encode()) for s in secrets
    ):
        raise HTTPException(status_code=403, detail="Forbidden")
