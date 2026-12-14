"""LLM access: strict structured outputs + a bounded tool-calling loop.

- Prompt caching: every call is laid out as
      [system: SHARED CONTEXT] [system: persona] [user: task]
  The shared context (ground rules + briefing) is byte-identical across every
  executive, round and the chair within a session, so the provider's automatic
  prefix cache serves it after the first call. Cached tokens are recorded.
- A process-wide semaphore caps in-flight calls (protects the account's rate
  limits); waiting longer than EXECUTIVE_LLM_QUEUE_TIMEOUT_S fails cleanly.
- Per-call timeout and SDK retries on 429/5xx/network; one schema-repair retry.
- Metrics + tracing on every call.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Generic, Protocol, TypeVar, cast

import openai
from openai import AsyncOpenAI, pydantic_function_tool
from pydantic import BaseModel, ValidationError

from executive_service.config import Settings
from executive_service.data.queries import Scope
from executive_service.data.tools import TOOLS, run_tool
from executive_service.domain.agents import ToolName
from executive_service.logging_setup import get_logger
from executive_service.observability import LLM_CALLS, LLM_INFLIGHT, LLM_QUEUE_SECONDS, LLM_SECONDS, LLM_TOKENS, span

log = get_logger(__name__)
T = TypeVar("T", bound=BaseModel)


class AIError(Exception):
    """A classified, user-safe AI failure."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        # Tokens consumed before the failure (so failed calls are still metered).
        self.usage: dict[str, int] = {}


class AIUnavailableError(AIError):
    def __init__(self) -> None:
        super().__init__("ai_unavailable", "The AI provider is not configured on this server.")


class _BadOutputError(Exception):
    pass


@dataclass
class LLMResult(Generic[T]):
    output: T
    model: str
    input_tokens: int
    output_tokens: int
    tool_calls: int
    latency_ms: int
    cached_input_tokens: int = 0


OnTool = Callable[[str], None]


class LLM(Protocol):
    async def structured(
        self,
        *,
        model: str,
        system: str,
        prompt: str,
        schema: type[T],
        context: str | None = None,
        temperature: float | None = None,
        tools: Sequence[ToolName] = (),
        scope: Scope | None = None,
        on_tool: OnTool | None = None,
        max_tool_steps: int | None = None,
    ) -> LLMResult[T]: ...


def classify_error(exc: BaseException) -> AIError:
    if isinstance(exc, AIError):
        return exc
    body = getattr(exc, "body", None)
    code = (body.get("code") if isinstance(body, dict) else None) or getattr(exc, "code", None)
    msg = str(exc)
    if (
        code == "insufficient_quota"
        or "insufficient_quota" in msg
        or "no credits remaining" in msg.lower()
        or "exceeded your current quota" in msg
    ):
        return AIError(
            "ai_quota",
            "The AI provider account has run out of credits. An administrator must top up the provider billing.",
        )
    if isinstance(exc, openai.NotFoundError):
        return AIError("ai_model_unavailable", "The AI model is not available.")
    if isinstance(exc, openai.AuthenticationError | openai.PermissionDeniedError):
        return AIError("ai_auth", "The AI provider rejected the API key.")
    if isinstance(exc, openai.RateLimitError):
        return AIError("ai_rate_limited", "The AI provider is rate-limiting requests. Try again shortly.")
    if isinstance(exc, openai.APITimeoutError | asyncio.TimeoutError):
        return AIError("ai_timeout", "The AI call timed out.")
    if isinstance(exc, openai.APIConnectionError):
        return AIError("ai_provider_error", "Could not reach the AI provider.")
    if isinstance(exc, openai.APIStatusError) and exc.status_code >= 500:
        return AIError("ai_provider_error", "The AI provider is temporarily unavailable.")
    if isinstance(
        exc, _BadOutputError | ValidationError | openai.LengthFinishReasonError | openai.ContentFilterFinishReasonError
    ):
        return AIError("ai_bad_output", "The AI returned an invalid response.")
    return AIError("ai_error", "The AI call failed.")


class ConcurrencyGate:
    """Process-wide cap on in-flight LLM calls with a bounded queue wait."""

    def __init__(self, limit: int, timeout_s: float) -> None:
        self._sem = asyncio.Semaphore(limit)
        self._timeout = timeout_s

    async def __aenter__(self) -> None:
        started = time.monotonic()
        try:
            await asyncio.wait_for(self._sem.acquire(), timeout=self._timeout)
        except TimeoutError:
            raise AIError("ai_busy", "The AI service is at capacity. Please try again in a moment.") from None
        finally:
            LLM_QUEUE_SECONDS.observe(time.monotonic() - started)
        LLM_INFLIGHT.inc()

    async def __aexit__(self, *_: object) -> None:
        LLM_INFLIGHT.dec()
        self._sem.release()


def build_messages(system: str, prompt: str, context: str | None) -> list[dict[str, Any]]:
    """Shared context FIRST so the cacheable prefix is identical across calls."""
    messages: list[dict[str, Any]] = []
    if context:
        messages.append({"role": "system", "content": context})
    messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    return messages


# Errors where another model may still answer (retired, busy, down, slow).
# Gemini quotas are per model, so running out on one is also a reason to try the next.
FALLBACK_CODES = frozenset({"ai_model_unavailable", "ai_rate_limited", "ai_quota", "ai_provider_error", "ai_timeout"})


class ChatLLM:
    """OpenAI-compatible chat completions; in production this is Gemini's endpoint."""

    def __init__(self, settings: Settings) -> None:
        if settings.gemini_api_key is None:
            raise AIUnavailableError()
        self._client = AsyncOpenAI(
            api_key=settings.gemini_api_key.get_secret_value(),
            base_url=settings.llm_base_url,
            timeout=settings.call_timeout_s,
            max_retries=settings.max_retries,
        )
        self._settings = settings
        self._max_tool_steps = settings.max_tool_steps
        self._gate = ConcurrencyGate(settings.max_concurrent_llm_calls, settings.llm_queue_timeout_s)

    async def structured(
        self,
        *,
        model: str,
        system: str,
        prompt: str,
        schema: type[T],
        context: str | None = None,
        temperature: float | None = None,
        tools: Sequence[ToolName] = (),
        scope: Scope | None = None,
        on_tool: OnTool | None = None,
        max_tool_steps: int | None = None,
    ) -> LLMResult[T]:
        models = self._settings.models_for(model)
        for i, candidate in enumerate(models):
            try:
                return await self._structured_once(
                    model=candidate, system=system, prompt=prompt, schema=schema, context=context,
                    temperature=temperature, tools=tools, scope=scope, on_tool=on_tool, max_tool_steps=max_tool_steps,
                )
            except AIError as err:
                if err.code not in FALLBACK_CODES or i == len(models) - 1:
                    raise
                log.warning(
                    "model fallback",
                    extra={"evt": "executive.llm_model_fallback", "from_model": candidate, "code": err.code},
                )
        raise AIError("ai_error", "The AI call failed.")  # unreachable: models is never empty

    async def _structured_once(
        self,
        *,
        model: str,
        system: str,
        prompt: str,
        schema: type[T],
        context: str | None,
        temperature: float | None,
        tools: Sequence[ToolName],
        scope: Scope | None,
        on_tool: OnTool | None,
        max_tool_steps: int | None,
    ) -> LLMResult[T]:
        started = time.monotonic()
        usage = {"in": 0, "cached": 0, "out": 0, "tools": 0}
        last: BaseException | None = None
        for attempt in range(2):
            try:
                retry_note = (
                    ""
                    if attempt == 0
                    else "\n\nIMPORTANT: Your previous answer did not match the required JSON schema. "
                    "Return ONLY a response that matches it exactly."
                )
                output = await self._run(
                    model=model,
                    messages=build_messages(system, prompt + retry_note, context),
                    schema=schema,
                    temperature=temperature,
                    tools=tools,
                    scope=scope,
                    on_tool=on_tool,
                    max_steps=max_tool_steps or self._max_tool_steps,
                    usage=usage,
                )
                return LLMResult(
                    output,
                    model,
                    usage["in"],
                    usage["out"],
                    usage["tools"],
                    int((time.monotonic() - started) * 1000),
                    usage["cached"],
                )
            except (_BadOutputError, ValidationError, openai.LengthFinishReasonError) as exc:
                last = exc
                log.warning(
                    "schema retry",
                    extra={"evt": "executive.llm_schema_retry", "schema": schema.__name__, "attempt": attempt},
                )
            except Exception as exc:
                err = classify_error(exc)
                err.usage = dict(usage)
                raise err from exc
        assert last is not None
        err = classify_error(last)
        err.usage = dict(usage)
        raise err from last

    async def _run(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        schema: type[T],
        temperature: float | None,
        tools: Sequence[ToolName],
        scope: Scope | None,
        on_tool: OnTool | None,
        max_steps: int,
        usage: dict[str, int],
    ) -> T:
        tool_params = (
            [pydantic_function_tool(TOOLS[t].args, name=t, description=TOOLS[t].description) for t in tools]
            if tools and scope
            else []
        )
        for step in range(max_steps + 1):
            kwargs: dict[str, Any] = {"model": model, "messages": messages, "response_format": schema}
            if tool_params and step < max_steps:
                kwargs["tools"] = tool_params
            if temperature is not None:
                kwargs["temperature"] = temperature
            async with self._gate:
                completion = await self._client.chat.completions.parse(**kwargs)
            if completion.usage:
                usage["in"] += completion.usage.prompt_tokens
                usage["out"] += completion.usage.completion_tokens
                details = completion.usage.prompt_tokens_details
                usage["cached"] += (details.cached_tokens or 0) if details else 0
            msg = completion.choices[0].message
            calls = [c for c in (msg.tool_calls or []) if c.type == "function"]
            if calls and scope is not None:
                messages.append(
                    {
                        "role": "assistant",
                        "content": msg.content,
                        "tool_calls": [
                            {
                                "id": c.id,
                                "type": "function",
                                "function": {"name": c.function.name, "arguments": c.function.arguments},
                                # Gemini 3 needs its thought signature sent back with each tool call.
                                **(
                                    {"extra_content": c.model_extra["extra_content"]}
                                    if (c.model_extra or {}).get("extra_content")
                                    else {}
                                ),
                            }
                            for c in calls
                        ],
                    }
                )
                for c in calls:
                    if on_tool:
                        on_tool(c.function.name)
                results = await asyncio.gather(*(run_tool(c.function.name, c.function.arguments, scope) for c in calls))
                usage["tools"] += len(calls)
                messages.extend(
                    {"role": "tool", "tool_call_id": c.id, "content": r} for c, r in zip(calls, results, strict=True)
                )
                continue
            if msg.refusal:
                raise AIError("ai_refusal", "The AI declined to answer this request.")
            if msg.parsed is None:
                raise _BadOutputError("no parsed output")
            return cast(T, msg.parsed)
        raise _BadOutputError("tool step limit reached without a final answer")


class MeteredLLM:
    """Instrumentation boundary: metrics + tracing for ANY LLM implementation."""

    def __init__(self, inner: LLM) -> None:
        self._inner = inner

    async def structured(
        self,
        *,
        model: str,
        system: str,
        prompt: str,
        schema: type[T],
        context: str | None = None,
        temperature: float | None = None,
        tools: Sequence[ToolName] = (),
        scope: Scope | None = None,
        on_tool: OnTool | None = None,
        max_tool_steps: int | None = None,
    ) -> LLMResult[T]:
        started = time.monotonic()
        outcome, usage = "error", {"in": 0, "cached": 0, "out": 0}
        with span("llm.structured", model=model, schema=schema.__name__, cached_prefix=bool(context)):
            try:
                res = await self._inner.structured(
                    model=model,
                    system=system,
                    prompt=prompt,
                    schema=schema,
                    context=context,
                    temperature=temperature,
                    tools=tools,
                    scope=scope,
                    on_tool=on_tool,
                    max_tool_steps=max_tool_steps,
                )
                outcome = "ok"
                usage = {"in": res.input_tokens, "cached": res.cached_input_tokens, "out": res.output_tokens}
                return res
            except AIError as exc:
                outcome = exc.code
                usage = {k: exc.usage.get(k, 0) for k in ("in", "cached", "out")}
                raise
            finally:
                LLM_CALLS.labels(model, schema.__name__, outcome).inc()
                LLM_SECONDS.labels(model, schema.__name__).observe(time.monotonic() - started)
                LLM_TOKENS.labels(model, "input").inc(usage["in"])
                LLM_TOKENS.labels(model, "cached_input").inc(usage["cached"])
                LLM_TOKENS.labels(model, "output").inc(usage["out"])


_llm: LLM | None = None


def get_llm(settings: Settings) -> LLM:
    global _llm
    if _llm is None:
        if settings.mock_enabled:
            from executive_service.llm.mock import MockLLM

            _llm = MeteredLLM(MockLLM())
        else:
            _llm = MeteredLLM(ChatLLM(settings))
    return _llm


def reset_llm() -> None:
    global _llm
    _llm = None
