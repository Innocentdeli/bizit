"""Typed runtime configuration (12-factor: everything comes from the environment)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: str = Field("development", alias="APP_ENV")
    host: str = Field("127.0.0.1", alias="EXECUTIVE_HOST")
    port: int = Field(8010, alias="EXECUTIVE_PORT")
    log_level: str = Field("INFO", alias="LOG_LEVEL")

    # Same PostgreSQL database as the Next.js app. Prisma owns the schema.
    database_url: SecretStr = Field(..., alias="DATABASE_URL")
    db_pool_size: int = Field(10, alias="DB_POOL_SIZE")
    db_max_overflow: int = Field(10, alias="DB_MAX_OVERFLOW")

    # Service-to-service auth (Next.js -> this service). HMAC-SHA256 shared secret.
    service_secret: SecretStr = Field(..., alias="EXECUTIVE_SERVICE_SECRET")
    # Zero-downtime rotation: the previous secret is still ACCEPTED (never used to sign).
    service_secret_previous: SecretStr | None = Field(None, alias="EXECUTIVE_SERVICE_SECRET_PREVIOUS")
    signature_max_skew_s: int = Field(300, alias="EXECUTIVE_SIGNATURE_MAX_SKEW_S")
    # Bearer secret for the scheduler endpoint (system cron).
    cron_secret: SecretStr | None = Field(None, alias="CRON_SECRET")
    platform_admin_emails: str = Field("", alias="PLATFORM_ADMIN_EMAILS")

    # LLM: Google Gemini through its OpenAI-compatible endpoint (same models as Pulse).
    gemini_api_key: SecretStr | None = Field(None, alias="GEMINI_API_KEY")
    llm_base_url: str = Field(
        "https://generativelanguage.googleapis.com/v1beta/openai/", alias="EXECUTIVE_LLM_BASE_URL"
    )
    agent_model: str = Field("gemini-3.5-flash-lite", alias="EXECUTIVE_AGENT_MODEL")
    # The chair's synthesis is the highest-leverage call: default to the stronger model.
    chair_model: str = Field("gemini-3.5-flash", alias="EXECUTIVE_CHAIR_MODEL")
    # Tried in order when a model is retired, busy or down.
    fallback_models: str = Field("gemini-3.5-flash-lite,gemini-3.1-flash-lite", alias="EXECUTIVE_FALLBACK_MODELS")
    call_timeout_s: float = Field(60.0, alias="EXECUTIVE_CALL_TIMEOUT_S")
    max_retries: int = Field(2, alias="EXECUTIVE_MAX_RETRIES")
    max_tool_steps: int = Field(4, alias="EXECUTIVE_MAX_TOOL_STEPS")
    # Process-wide cap on in-flight LLM calls (protects the provider account's rate limits).
    max_concurrent_llm_calls: int = Field(8, alias="EXECUTIVE_MAX_CONCURRENT_LLM_CALLS")
    llm_queue_timeout_s: float = Field(90.0, alias="EXECUTIVE_LLM_QUEUE_TIMEOUT_S")
    # Deterministic fake LLM for tests/offline dev. Refused when APP_ENV=production.
    ai_mock: bool = Field(False, alias="EXECUTIVE_AI_MOCK")

    # Deliberation protocol
    enabled: bool = Field(True, alias="EXECUTIVE_AGENTS_ENABLED")
    debate_rounds: int = Field(2, alias="EXECUTIVE_DEBATE_ROUNDS")
    quorum: int = Field(4, alias="EXECUTIVE_QUORUM")

    # Abuse / cost guards
    max_sessions_per_hour: int = Field(20, alias="EXECUTIVE_MAX_SESSIONS_PER_HOUR")
    max_topic_chars: int = Field(1500, alias="EXECUTIVE_MAX_TOPIC_CHARS")
    stale_session_s: int = Field(600, alias="EXECUTIVE_STALE_SESSION_S")
    # Monthly token budget per merchant (input+output). 0 = unlimited. Admins can override per merchant.
    monthly_token_budget: int = Field(0, alias="EXECUTIVE_MONTHLY_TOKEN_BUDGET")
    boardroom_credit_cost: int = Field(0, alias="EXECUTIVE_BOARDROOM_CREDIT_COST")
    cmo_credit_cost: int = Field(0, alias="EXECUTIVE_CMO_CREDIT_COST")

    # Autopilot scheduler
    cron_batch_size: int = Field(3, alias="EXECUTIVE_CRON_BATCH_SIZE")
    cron_lease_s: int = Field(900, alias="EXECUTIVE_CRON_LEASE_S")
    autopilot_max_failures: int = Field(3, alias="EXECUTIVE_AUTOPILOT_MAX_FAILURES")
    outcome_batch_size: int = Field(50, alias="EXECUTIVE_OUTCOME_BATCH_SIZE")

    # Observability
    metrics_token: SecretStr | None = Field(None, alias="METRICS_TOKEN")
    otel_endpoint: str | None = Field(None, alias="OTEL_EXPORTER_OTLP_ENDPOINT")
    service_name: str = Field("monigrot-executive", alias="OTEL_SERVICE_NAME")

    # Credentials at rest (shared with Next.js; AES-256-GCM, base64 32-byte keys)
    token_encryption_key: SecretStr | None = Field(None, alias="TOKEN_ENCRYPTION_KEY")
    token_encryption_key_previous: SecretStr | None = Field(None, alias="TOKEN_ENCRYPTION_KEY_PREVIOUS")

    # Whether a platform-wide email provider is configured in Next.js (EMAIL_PROVIDER).
    platform_email_enabled: bool = Field(False, alias="EXECUTIVE_PLATFORM_EMAIL_ENABLED")

    @field_validator("debate_rounds")
    @classmethod
    def _rounds(cls, v: int) -> int:
        return min(2, max(1, v))

    @field_validator("quorum", "max_tool_steps", "max_concurrent_llm_calls")
    @classmethod
    def _positive(cls, v: int) -> int:
        return max(1, v)

    @property
    def is_production(self) -> bool:
        return self.environment.lower() == "production"

    @property
    def mock_enabled(self) -> bool:
        return self.ai_mock and not self.is_production

    @property
    def ai_configured(self) -> bool:
        return self.mock_enabled or self.gemini_api_key is not None

    def models_for(self, model: str) -> list[str]:
        """The requested model first, then the fallbacks, without repeats."""
        chain = [model, *(m.strip() for m in self.fallback_models.split(","))]
        return list(dict.fromkeys(m for m in chain if m))

    @property
    def service_secrets(self) -> list[str]:
        out = [self.service_secret.get_secret_value()]
        if self.service_secret_previous:
            out.append(self.service_secret_previous.get_secret_value())
        return out

    @property
    def admin_emails(self) -> set[str]:
        return {e.strip().lower() for e in self.platform_admin_emails.split(",") if e.strip()}

    @property
    def async_database_url(self) -> str:
        """Prisma-style URL -> SQLAlchemy asyncpg URL (drops Prisma-only query params)."""
        url = self.database_url.get_secret_value()
        base, _, query = url.partition("?")
        if base.startswith("postgresql://"):
            base = "postgresql+asyncpg://" + base[len("postgresql://") :]
        elif base.startswith("postgres://"):
            base = "postgresql+asyncpg://" + base[len("postgres://") :]
        kept = [p for p in query.split("&") if p and not p.startswith(("schema=", "connection_limit=", "pgbouncer="))]
        return base + ("?" + "&".join(kept) if kept else "")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # values come from the environment
