"""Metrics (Prometheus) and tracing (OpenTelemetry).

- Metrics are always on and exposed at GET /metrics (optionally bearer-protected
  with METRICS_TOKEN). Multi-worker deployments set PROMETHEUS_MULTIPROC_DIR so
  every uvicorn worker's counters are aggregated.
- Tracing activates only when OTEL_EXPORTER_OTLP_ENDPOINT is set; otherwise
  `span()` is a zero-cost no-op.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram, generate_latest

from executive_service.logging_setup import get_logger

log = get_logger(__name__)

SESSIONS = Counter("executive_sessions_total", "Board sessions by kind and final status", ["kind", "status"])
SESSION_SECONDS = Histogram(
    "executive_session_duration_seconds",
    "End-to-end session duration",
    ["kind"],
    buckets=(5, 10, 20, 30, 45, 60, 90, 120, 180, 300),
)
LLM_CALLS = Counter("executive_llm_calls_total", "LLM calls by schema and outcome", ["model", "schema", "outcome"])
LLM_TOKENS = Counter("executive_llm_tokens_total", "LLM tokens by type", ["model", "type"])
LLM_SECONDS = Histogram(
    "executive_llm_call_seconds",
    "LLM call latency (incl. tool loop)",
    ["model", "schema"],
    buckets=(0.5, 1, 2, 4, 8, 15, 30, 60, 120),
)
LLM_QUEUE_SECONDS = Histogram(
    "executive_llm_queue_wait_seconds",
    "Time waiting for an LLM concurrency slot",
    buckets=(0.01, 0.1, 0.5, 1, 2, 5, 10, 30, 60, 90),
)
LLM_INFLIGHT = Gauge("executive_llm_inflight", "LLM calls currently in flight", multiprocess_mode="livesum")
ACTIONS = Counter("executive_actions_total", "Action items by type and resulting status", ["type", "status"])
OUTCOMES = Counter("executive_outcome_reviews_total", "Outcome reviews graded", ["status"])
GUARD_REJECTIONS = Counter("executive_guard_rejections_total", "Requests refused by a guard", ["code"])
HTTP_SECONDS = Histogram("executive_http_request_seconds", "HTTP latency", ["method", "route", "status"])


def render_metrics() -> tuple[bytes, str]:
    mp_dir = os.environ.get("PROMETHEUS_MULTIPROC_DIR")
    if mp_dir:
        from prometheus_client import multiprocess

        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)  # type: ignore[no-untyped-call]
        return generate_latest(registry), CONTENT_TYPE_LATEST
    return generate_latest(), CONTENT_TYPE_LATEST


# ─── Tracing ─────────────────────────────────────────────────────────────────

_tracer: Any = None


def setup_tracing(app: Any, *, endpoint: str | None, service_name: str, version: str) -> None:
    global _tracer
    if not endpoint:
        return
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(resource=Resource.create({"service.name": service_name, "service.version": version}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces")))
        trace.set_tracer_provider(provider)
        FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,readyz,metrics")
        _tracer = trace.get_tracer("executive_service")
        log.info("tracing enabled", extra={"evt": "executive.tracing_enabled", "endpoint": endpoint})
    except Exception as exc:  # tracing must never take the service down
        log.error("tracing setup failed", extra={"evt": "executive.tracing_failed", "error": str(exc)})


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[Any]:
    if _tracer is None:
        yield None
        return
    with _tracer.start_as_current_span(name) as s:
        for k, v in attributes.items():
            if v is not None:
                s.set_attribute(k, v if isinstance(v, str | int | float | bool) else str(v))
        yield s
