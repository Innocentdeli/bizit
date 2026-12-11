"""FastAPI application: lifespan, middleware, error mapping, ops endpoints."""

from __future__ import annotations

import hmac
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text

from executive_service import __version__
from executive_service.api import background
from executive_service.api.routes_admin import router as admin_router
from executive_service.api.routes_merchant import router as merchant_router
from executive_service.api.security import require_cron
from executive_service.config import get_settings
from executive_service.db.session import dispose_engine, get_engine, init_engine
from executive_service.domain.public import public_error
from executive_service.llm.client import AIError, get_llm, reset_llm
from executive_service.logging_setup import configure_logging, get_logger, request_id_var
from executive_service.observability import HTTP_SECONDS, render_metrics, setup_tracing
from executive_service.services.autopilot import run_tick
from executive_service.services.execution import ActionError
from executive_service.services.guard import GuardError

log = get_logger("executive_service")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    if settings.ai_mock and settings.is_production:
        log.warning("EXECUTIVE_AI_MOCK ignored in production", extra={"evt": "executive.mock_refused"})
    init_engine(settings)
    log.info(
        "service started",
        extra={
            "evt": "executive.started",
            "version": __version__,
            "env": settings.environment,
            "ai_configured": settings.ai_configured,
            "mock": settings.mock_enabled,
        },
    )
    try:
        yield
    finally:
        await background.drain(timeout_s=120)  # let in-flight deliberations finish
        await dispose_engine()
        reset_llm()
        log.info("service stopped", extra={"evt": "executive.stopped"})


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="MoniGrot Executive Service",
        version=__version__,
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )
    setup_tracing(app, endpoint=settings.otel_endpoint, service_name=settings.service_name, version=__version__)

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request) -> Response:
        token = settings.metrics_token.get_secret_value() if settings.metrics_token else None
        if token and not hmac.compare_digest(
            request.headers.get("authorization", "").encode(), f"Bearer {token}".encode()
        ):
            return Response(status_code=401)
        body, content_type = render_metrics()
        return Response(body, media_type=content_type)

    @app.middleware("http")
    async def request_context(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        token = request_id_var.set(rid)
        started = time.monotonic()
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)
        response.headers["X-Request-Id"] = rid
        route = request.scope.get("route")
        HTTP_SECONDS.labels(request.method, getattr(route, "path", "unmatched"), str(response.status_code)).observe(
            time.monotonic() - started
        )
        if request.url.path not in ("/healthz", "/readyz", "/metrics"):
            log.info(
                "request",
                extra={
                    "evt": "http.request",
                    "request_id": rid,
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "ms": int((time.monotonic() - started) * 1000),
                },
            )
        return response

    def err(request: Request, status: int, code: str, message: str) -> JSONResponse:
        """Platform-admin/ops routes get full detail; merchant-facing routes only the public policy."""
        path = request.url.path
        if not (path.startswith("/v1/admin") or path.startswith("/internal")):
            if code not in ("unauthorized", "forbidden"):
                log.info("public error", extra={"evt": "http.public_error", "code": code, "detail": message})
            code, message = public_error(code, message)
        return JSONResponse({"ok": False, "code": code, "error": message}, status_code=status)

    @app.exception_handler(GuardError)
    async def _guard(request: Request, exc: GuardError) -> JSONResponse:
        return err(request, exc.status, exc.code, exc.message)

    @app.exception_handler(ActionError)
    async def _action(request: Request, exc: ActionError) -> JSONResponse:
        return err(request, exc.status, exc.code, exc.message)

    @app.exception_handler(AIError)
    async def _ai(request: Request, exc: AIError) -> JSONResponse:
        return err(
            request, 503 if exc.code in ("ai_unavailable", "ai_quota", "ai_auth") else 502, exc.code, exc.message
        )

    @app.exception_handler(HTTPException)
    async def _http(request: Request, exc: HTTPException) -> JSONResponse:
        d = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "error": str(exc.detail)}
        return err(request, exc.status_code, str(d.get("code", "error")), str(d.get("error", "")))

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(x) for x in first.get("loc", ()) if x != "body")
        detail = f"{loc}: {first.get('msg', 'invalid request')}".strip(": ")
        if request.url.path.startswith("/v1/admin"):
            return err(request, 422, "bad_request", detail)
        log.info("validation error", extra={"evt": "http.validation_error", "detail": detail})
        return err(
            request, 422, "bad_request", "Some of the information sent was invalid. Please check it and try again."
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error", extra={"evt": "http.unhandled"})
        return err(request, 500, "internal_error", "Internal server error.")

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, Any]:
        return {"ok": True, "version": __version__}

    @app.get("/readyz", include_in_schema=False)
    async def readyz() -> JSONResponse:
        try:
            async with get_engine().connect() as conn:
                await conn.execute(text("SELECT 1"))
        except Exception:
            return JSONResponse({"ok": False, "db": "unreachable"}, status_code=503)
        return JSONResponse(
            {
                "ok": True,
                "db": "ok",
                "aiConfigured": get_settings().ai_configured,
                "runningSessions": background.running_count(),
            }
        )

    @app.post("/internal/cron/tick", dependencies=[Depends(require_cron)], tags=["ops"])
    async def cron_tick() -> dict[str, Any]:
        started = time.monotonic()
        settings = get_settings()
        result = (
            await run_tick(settings, get_llm(settings))
            if settings.ai_configured
            else await run_tick_without_ai(settings)
        )
        return {"ok": True, "durationMs": int((time.monotonic() - started) * 1000), **result}

    app.include_router(merchant_router)
    app.include_router(admin_router)
    return app


async def run_tick_without_ai(settings: Any) -> dict[str, Any]:
    """Still reap crashed sessions when no AI provider is configured; skip cycles."""
    from executive_service.services.guard import reap_stale_sessions
    from executive_service.services.outcomes import evaluate_due

    return {
        "reapedSessions": await reap_stale_sessions(settings),
        "claimed": 0,
        "results": [],
        "skipped": "ai_unavailable",
        "outcomesGraded": await evaluate_due(settings.outcome_batch_size),
    }


app = create_app()
