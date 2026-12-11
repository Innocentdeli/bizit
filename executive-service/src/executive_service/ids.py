"""Primary keys + timestamps compatible with the Prisma-managed schema.

Prisma generates `@default(cuid())` ids and `@updatedAt` values client-side, so
rows written from Python must supply them. Ids follow the cuid v1 shape
('c' + base36 timestamp + counter + fingerprint + randomness), sortable by
creation time like Prisma's.
"""

from __future__ import annotations

import os
import secrets
import socket
import threading
import time
from datetime import UTC, datetime

_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"
_lock = threading.Lock()
_counter = secrets.randbelow(36**4)


def _b36(n: int, width: int) -> str:
    out = ""
    while n:
        n, r = divmod(n, 36)
        out = _ALPHABET[r] + out
    return out.rjust(width, "0")[-width:]


_FINGERPRINT = _b36(os.getpid(), 2) + _b36(sum(socket.gethostname().encode()) + 36, 2)


def new_id() -> str:
    global _counter
    with _lock:
        _counter = (_counter + 1) % (36**4)
        count = _counter
    return "c" + _b36(int(time.time() * 1000), 8) + _b36(count, 4) + _FINGERPRINT + _b36(secrets.randbits(41), 8)


def utcnow() -> datetime:
    """Naive UTC — Prisma maps DateTime to `timestamp(3) without time zone` holding UTC."""
    return datetime.now(UTC).replace(tzinfo=None)
