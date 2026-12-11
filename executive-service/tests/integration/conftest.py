"""Integration fixtures: the real ASGI app against a real, disposable Postgres.

Requires TEST_DATABASE_URL pointing at a throwaway database (its name must
contain "test"). An empty database is provisioned automatically from
contract/schema.sql, the snapshot of the Prisma schema.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio

TEST_DB = os.environ.get("TEST_DATABASE_URL", "")
if not TEST_DB:
    pytest.skip("TEST_DATABASE_URL not set — skipping integration tests", allow_module_level=True)
_db_name = TEST_DB.split("?")[0].rsplit("/", 1)[-1]
if "test" not in _db_name:
    raise RuntimeError(f"Refusing to run integration tests against non-test database {_db_name!r}")

SCHEMA_SQL = Path(__file__).resolve().parents[2] / "contract" / "schema.sql"
SECRET = "test-service-secret"
TEST_KEY = base64.b64encode(bytes(range(32))).decode()
CRON = "test-cron-secret"
os.environ.update(
    {
        "DATABASE_URL": TEST_DB,
        "EXECUTIVE_SERVICE_SECRET": SECRET,
        "CRON_SECRET": CRON,
        "EXECUTIVE_AI_MOCK": "1",
        "APP_ENV": "test",
        "PLATFORM_ADMIN_EMAILS": "admin@example.com",
        "EXECUTIVE_MAX_SESSIONS_PER_HOUR": "100",
        "TOKEN_ENCRYPTION_KEY": TEST_KEY,
    }
)

from sqlalchemy import text  # noqa: E402

from executive_service.config import get_settings  # noqa: E402
from executive_service.crypto import SecretBox  # noqa: E402
from executive_service.db.session import dispose_engine, get_engine, init_engine, session_scope  # noqa: E402
from executive_service.main import app  # noqa: E402

OWNER = "itest_owner"
OTHER = "itest_other"
ADMIN = "itest_admin"


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


async def _seed() -> None:
    now = _now()
    users = [OWNER, OTHER, ADMIN]
    async with session_scope() as db:
        await db.execute(text('DELETE FROM "Lead" WHERE "assigneeId" = ANY(:u)'), {"u": users})
        await db.execute(text('DELETE FROM "Campaign" WHERE "userId" = ANY(:u)'), {"u": users})
        await db.execute(text("DELETE FROM \"Workspace\" WHERE id = 'itws'"))
        await db.execute(text('DELETE FROM "MarketingProject" WHERE "userId" = ANY(:u)'), {"u": users})
        await db.execute(text('DELETE FROM "User" WHERE id = ANY(:u)'), {"u": users})
        await db.execute(text('DELETE FROM "ExecutiveAgentConfig"'))
        for uid, email in [(OWNER, "owner@example.com"), (OTHER, "other@example.com"), (ADMIN, "admin@example.com")]:
            await db.execute(
                text(
                    'INSERT INTO "User" (id, email, "businessName", "businessCategory", "brandTone", "valueProposition", "updatedAt") '
                    "VALUES (:id, :email, :bn, 'E-Commerce', 'Warm, honest, expert', 'Cold-pressed shea skincare', :now)"
                ),
                {"id": uid, "email": email, "bn": f"Biz {uid}", "now": now},
            )
        await db.execute(
            text(
                'INSERT INTO "BusinessEconomics" (id, "userId", "grossMargin", "averageOrderValue", "targetCac", "customerLtv", "updatedAt") '
                "VALUES ('be1', :u, 0.58, 18500, 6000, 41000, :now)"
            ),
            {"u": OWNER, "now": now},
        )
        await db.execute(
            text(
                'INSERT INTO "AutonomySettings" (id, "userId", "autonomyLevel", "approvalThresholdAmount", "requireCopyApproval", '
                '"requireAdSpendApproval", "updatedAt") VALUES (\'as1\', :u, 70, 50000, true, true, :now)'
            ),
            {"u": OWNER, "now": now},
        )
        stages = [
            ("New Lead", 6),
            ("Contacted", 5),
            ("Discovery", 4),
            ("Proposal", 3),
            ("Negotiation", 2),
            ("Closed Won", 5),
            ("Closed Lost", 7),
        ]
        i = 0
        for stage, n in stages:
            for _ in range(n):
                await db.execute(
                    text(
                        'INSERT INTO "Lead" (id, name, company, email, phone, stage, value, source, "assigneeId", "createdAt", "updatedAt") '
                        "VALUES (:id, :name, :co, :email, :phone, :stage, :value, :src, :u, :created, :updated)"
                    ),
                    {
                        "id": f"itlead{i}",
                        "name": f"Customer {i}",
                        "co": f"Household {i}",
                        "email": f"c{i}@example.com",
                        "phone": f"2348000{i:05d}",
                        "stage": stage,
                        "value": 12000 + (i % 7) * 4500,
                        "src": ["Instagram", "WhatsApp", "Referral"][i % 3],
                        "u": OWNER,
                        "created": now - timedelta(days=i % 50),
                        "updated": now - timedelta(days=3 + i % 25),
                    },
                )
                i += 1
        # A lead belonging to ANOTHER merchant — must never be touched by OWNER's agents.
        await db.execute(
            text(
                'INSERT INTO "Lead" (id, name, company, phone, stage, value, "assigneeId", "updatedAt") '
                "VALUES ('itlead_other', 'Other', 'Other Co', '2340000', 'Contacted', 99999, :u, :now)"
            ),
            {"u": OTHER, "now": now - timedelta(days=30)},
        )
        for c, (name, platform, spend, roas) in enumerate(
            [("Meta Prospecting", "Meta Ads", 9000, 4.1), ("Google Search", "Google Ads", 5000, 6.3)]
        ):
            await db.execute(
                text(
                    'INSERT INTO "Campaign" (id, "userId", name, platform, status, budget, "startDate", "updatedAt") '
                    "VALUES (:id, :u, :n, :p, 'active', :b, :sd, :now)"
                ),
                {
                    "id": f"itcamp{c}",
                    "u": OWNER,
                    "n": name,
                    "p": platform,
                    "b": spend * 30,
                    "sd": now - timedelta(days=40),
                    "now": now,
                },
            )
            for d in range(30):
                await db.execute(
                    text(
                        'INSERT INTO "CampaignMetric" (id, "campaignId", date, spend, impressions, clicks, conversions, revenue) '
                        "VALUES (:id, :c, :date, :spend, :imp, :clk, :conv, :rev)"
                    ),
                    {
                        "id": f"itm{c}_{d}",
                        "c": f"itcamp{c}",
                        "date": (now - timedelta(days=d)).date(),
                        "spend": spend,
                        "imp": 9000,
                        "clk": 160,
                        "conv": 3,
                        "rev": spend * roas,
                    },
                )
        for k in range(20):
            await db.execute(
                text(
                    'INSERT INTO "AttributionConversion" (id, "userId", "visitorId", "orderId", "saleAmount", currency, "cogsAmount", '
                    '"netProfit", "paymentMethod", "deliveryStatus", "lastTouchChannel", "createdAt", "updatedAt") '
                    "VALUES (:id, :u, :v, :o, 18000, 'NGN', 7500, 8000, :pm, :ds, :ch, :created, :now)"
                ),
                {
                    "id": f"itconv{k}",
                    "u": OWNER,
                    "v": f"v{k}",
                    "o": f"o{k}",
                    "pm": "cod" if k % 3 == 0 else "paystack",
                    "ds": "failed" if k % 6 == 0 else "otp_verified_paid",
                    "ch": ["meta_ads", "google_ads", "whatsapp"][k % 3],
                    "created": now - timedelta(days=k),
                    "now": now,
                },
            )
        # Live (non-sandbox) credential stored ENCRYPTED, as the Next.js app now writes it.
        await db.execute(
            text(
                'INSERT INTO "WhatsAppAccount" (id, "userId", "phoneNumberId", "displayPhoneNumber", "accessToken", status, "updatedAt") '
                "VALUES ('itwa', :u, 'pn_live', '+234', :tok, 'active', :now)"
            ),
            {"u": OWNER, "now": now, "tok": SecretBox(TEST_KEY).encrypt("EAAB-live-token")},
        )
        # A workspace for OTHER (promo banners are workspace-scoped).
        await db.execute(text("DELETE FROM \"Workspace\" WHERE id = 'itws'"))
        await db.execute(
            text(
                'INSERT INTO "Workspace" (id, name, slug, "ownerId", "updatedAt") '
                "VALUES ('itws', 'Other WS', 'itest-other-ws', :u, :now)"
            ),
            {"u": OTHER, "now": now},
        )
        await db.execute(text('UPDATE "User" SET "activeWorkspaceId" = \'itws\' WHERE id = :u'), {"u": OTHER})


async def _ensure_schema() -> None:
    """Applies contract/schema.sql (the Prisma schema snapshot) to an empty test database."""
    async with get_engine().connect() as conn:
        exists = (await conn.execute(text("SELECT to_regclass('public.\"User\"') IS NOT NULL"))).scalar()
        if exists:
            return
        sql = await asyncio.to_thread(SCHEMA_SQL.read_text, encoding="utf-8")
        raw = await conn.get_raw_connection()
        await raw.driver_connection.execute(sql)  # type: ignore[union-attr]
        await conn.commit()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def client() -> AsyncIterator[httpx.AsyncClient]:
    init_engine(get_settings())
    await _ensure_schema()
    await _seed()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://svc", timeout=60) as c:
        yield c
    await dispose_engine()


def signed_headers(
    method: str, url: httpx.URL, user: str, body: bytes, *, secret: str = SECRET, ts: int | None = None
) -> dict[str, str]:
    t = str(ts if ts is not None else int(time.time()))
    msg = "\n".join(["v1", t, method.upper(), url.path, url.query.decode(), user, hashlib.sha256(body).hexdigest()])
    return {
        "X-Exec-Timestamp": t,
        "X-Exec-User": user,
        "X-Exec-Signature": hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest(),
        "Content-Type": "application/json",
    }


class Api:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.c = client

    def build(
        self, method: str, path: str, user: str, payload: Any = None, params: dict[str, Any] | None = None
    ) -> httpx.Request:
        body = json.dumps(payload).encode() if payload is not None else b""
        url = httpx.URL(f"http://svc{path}", params=params)
        return self.c.build_request(method, url, content=body, headers=signed_headers(method, url, user, body))

    async def call(
        self, method: str, path: str, user: str = OWNER, payload: Any = None, params: dict[str, Any] | None = None
    ) -> httpx.Response:
        return await self.c.send(self.build(method, path, user, payload, params))

    async def stream_events(
        self, path: str, payload: Any, user: str = OWNER
    ) -> tuple[httpx.Response, list[dict[str, Any]]]:
        resp = await self.c.send(self.build("POST", path, user, payload), stream=True)
        events: list[dict[str, Any]] = []
        if resp.status_code == 200:
            async for line in resp.aiter_lines():
                if line.strip():
                    events.append(json.loads(line))
        await resp.aclose()
        return resp, events


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def api(client: httpx.AsyncClient) -> Api:
    return Api(client)
