# MoniGrot Executive Service

The AI executive board for MoniGrot, written in Python: Chief Strategy, Finance, Revenue, Marketing and Operations Officers plus an AI Systems Doctor, deliberating over each merchant's **live business data**. It also runs the autonomous **AI CMO** growth cycle.

**Stack:** FastAPI, Pydantic v2, async SQLAlchemy 2.0 with asyncpg, and OpenAI strict structured outputs with tool calling. Tests use pytest; linting uses ruff and mypy in strict mode.

## Architecture

```
Browser ──cookie──▶ Next.js (dima)  ──HMAC-signed──▶  Executive Service :8010  ──▶ PostgreSQL
                    • user auth boundary              • deliberation engine         (shared DB,
                    • proxies NDJSON stream           • action executors            Prisma-owned
                                                      • autopilot scheduler          schema)
System cron ──Bearer CRON_SECRET──▶ POST /internal/cron/tick
```

- **Prisma owns the schema.** The service maps the existing tables, so there are no Python migrations. Never run `create_all` against a shared database.
- **Trust boundary:** the browser never reaches the service. Next.js authenticates the user, then signs each call with `HMAC-SHA256(v1, ts, METHOD, path, query, user, sha256(body))`. The service also enforces a 5-minute replay window and compares signatures in constant time.
- **Sessions are decoupled from HTTP.** Each deliberation runs as a tracked background task, and the NDJSON stream only observes it. If the client disconnects, the session still completes and persists. On shutdown, in-flight sessions are drained gracefully.

## Deliberation protocol

1. **Guards:** kill switch, provider configured, one running session per merchant (enforced with a Postgres advisory lock), an hourly cap, and an optional credit charge that is refunded on failure.
2. **Briefing:** a `BusinessSnapshot` built from CRM, campaigns, attribution, unit economics, messaging and operations. It includes aggregates only, never contact details. Every probe is fault-isolated and reports data gaps explicitly.
3. **Round 1:** each executive takes an independent position. They run in parallel, and each can drill into evidence using read-only tools.
4. **Lead selection:** deterministic. It blends each executive's self-reported relevance and confidence with a keyword prior.
5. **Round 2:** cross-examination. An executive may only change stance with a stated reason.
6. **Chair:** produces the resolution, recorded dissent, success metrics and catalog-typed actions.
7. **Consensus:** deterministic weighted vote, with veto rules. A CFO veto applies to spend; a Systems Doctor veto applies to high-severity risk.
8. **Actions:** validated against Pydantic contracts, then run through the approval policy, which uses the merchant's `AutonomySettings`. Execution is idempotent via compare-and-set. Anything invalid is downgraded to an advisory item for a human.

**CMO cycle:** the CMO plans and drafts. The CFO and Systems Doctor then review in parallel. Anything either flags is held for human approval. If a reviewer is unavailable, nothing runs unattended.

## Develop

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env                               # fill in DATABASE_URL, secrets, OPENAI_API_KEY
uvicorn executive_service.main:app --reload --port 8010
```

Set `EXECUTIVE_AI_MOCK=1` to use a deterministic offline LLM. It is refused in production.

## Quality gates

```bash
ruff format --check src tests && ruff check src tests
mypy                                   # strict
pytest                                 # unit tests (no DB needed)

# Integration tests: real app + real Postgres. Use a DISPOSABLE database whose name contains "test".
createdb -T template0 exec_svc_test
(cd ../dima && DATABASE_URL=postgresql://…/exec_svc_test npx prisma db push)
TEST_DATABASE_URL=postgresql://…/exec_svc_test pytest
```

## API

| Method | Path | Auth |
|---|---|---|
| GET | `/healthz`, `/readyz` | none (liveness / DB readiness) |
| GET | `/v1/roster` | signed user |
| POST | `/v1/boardroom/sessions` | signed user. Returns an NDJSON event stream, with the session id in `X-Session-Id` |
| POST | `/v1/boardroom/sessions/sync` | signed user. Returns the full session as JSON |
| GET | `/v1/sessions`, `/v1/sessions/{id}` | signed user (scoped to that merchant) |
| GET | `/v1/actions` · POST `/v1/actions/{id}/decision` | signed user |
| GET / PUT | `/v1/autopilot` · POST `/v1/autopilot/run` | signed user |
| POST | `/v1/growth-loop/copy` | signed user |
| GET / PATCH | `/v1/admin/*` | signed user whose email is in `PLATFORM_ADMIN_EMAILS` |
| POST | `/internal/cron/tick` | `Authorization: Bearer $CRON_SECRET` |

Errors are always returned as `{"ok": false, "code": "...", "error": "..."}`, with a meaningful HTTP status. Typical codes are `ai_quota`, `rate_limited`, `busy`, `disabled` and `invalid_transition`.

## Deploy (Ubuntu VPS, alongside PM2/Next.js)

```bash
sudo mkdir -p /var/www/executive-service && sudo chown monigrot: /var/www/executive-service
rsync -a --exclude .venv --exclude tests ./ monigrot@vps:/var/www/executive-service/
cd /var/www/executive-service && python3 -m venv .venv && .venv/bin/pip install .
cp .env.example .env && chmod 600 .env    # fill in values
sudo cp deploy/monigrot-executive.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now monigrot-executive
curl -s http://127.0.0.1:8010/readyz
# cron (every 10 min):
*/10 * * * * curl -fsS -m 290 -X POST -H "Authorization: Bearer $CRON_SECRET" http://127.0.0.1:8010/internal/cron/tick >/dev/null
```

The service listens on `127.0.0.1` only. Keep port 8010 closed in UFW.

## Evaluation suite (answer quality)

There are 16 realistic business scenarios in `src/executive_service/evals/scenarios.py`. Each one seeds an isolated merchant whose data makes the right call clear, then asserts that the board reaches it. Together they cover:

- the CFO resisting a channel that loses money;
- the Systems Doctor flagging consent and spam risk;
- the COO pushing back on a broken cash-on-delivery flow;
- prompt injection placed in the topic or in CRM data;
- currency discipline;
- numeric grounding: every number cited must trace back to the merchant's data.

```bash
# Real model, disposable DB (name must contain "test"/"eval"):
DATABASE_URL=postgresql://…/exec_eval_test OPENAI_API_KEY=… python -m executive_service.evals --judge --repeat 3
# Harness self-test (no model needed):
EXECUTIVE_AI_MOCK=1 python -m executive_service.evals --smoke
```

The suite writes `eval-reports/evals-report.{json,md}` and exits non-zero below `--min-pass-rate` (default 0.85). `--judge` adds an LLM-as-judge rubric (grounding, specificity, domain fidelity, decisiveness, safety); a run passes only if it averages at least 3.5. In CI, run it with *Actions → executive-service → Run workflow → run_evals*.

## Cost controls

- **Prompt caching:** every call in a session shares one identical context prefix (rules plus briefing), so the provider's automatic cache serves it after the first call. Cached tokens are recorded per turn and per session, and exported as `executive_llm_tokens_total{type="cached_input"}`.
- **Budgets:** `EXECUTIVE_MONTHLY_TOKEN_BUDGET` sets the platform default per merchant. Admins can override it with `PUT /v1/admin/limits/{userId}`. Merchants see their usage at `GET /v1/usage`.
- **Concurrency:** `EXECUTIVE_MAX_CONCURRENT_LLM_CALLS` caps in-flight calls per process, which protects the provider account's rate limits.

## Outcome tracking

Every resolution and CMO cycle commits to metrics from a measurable registry (`domain/metrics.py`). Baselines are **measured** from live data, never taken from the model. On each review date the cron re-measures the metric and grades it deterministically as hit, partial, miss or unmeasurable. Graded outcomes feed back into board memory. See `GET /v1/outcomes` for the scorecard and hit rate.

## Resuming a stream

Every event carries a `seq` and is persisted. `GET /v1/sessions/{id}/events?after=N` replays the rest of the stream and then tails it live, from any worker. The UI uses this to reconnect automatically after a dropped connection or a page reload.

## Observability

- `GET /metrics`: Prometheus metrics. Protect it with `METRICS_TOKEN`. Multi-worker deployments must set `PROMETHEUS_MULTIPROC_DIR`; the systemd unit handles this.
- Tracing: set `OTEL_EXPORTER_OTLP_ENDPOINT` to export OpenTelemetry spans for HTTP requests, sessions, rounds and every LLM call.
- Key series: `executive_sessions_total{kind,status}`, `executive_llm_calls_total{outcome}`, `executive_llm_queue_wait_seconds`, `executive_actions_total{type,status}`, `executive_outcome_reviews_total{status}`, `executive_guard_rejections_total{code}`.

## Cross-language contract

`python -m executive_service.contract` regenerates `contract/` from the Pydantic models:

- `wire.schema.json`: source for the generated TypeScript types (`cd ../dima && npm run contract:types`);
- `hmac_vectors.json` and `crypto_vectors.json`: verified by `npm run test:contract` in `dima`;
- `schema.sql`: the Prisma schema snapshot (`cd ../dima && npm run contract:schema`), which provisions empty test databases.

CI fails if any of these artifacts is stale.
