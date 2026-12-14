"""The LLM client tries the next model when one is busy or retired, and sends
Gemini's thought signature back with tool calls."""

import asyncio
from types import SimpleNamespace

import httpx
import openai
from pydantic import BaseModel

from executive_service.config import Settings
from executive_service.llm.client import AIError, ChatLLM

REQ = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")


class Answer(BaseModel):
    summary: str


def _settings():
    return Settings(
        DATABASE_URL="postgresql://u:p@localhost/x",
        EXECUTIVE_SERVICE_SECRET="s" * 32,
        GEMINI_API_KEY="test-key",
        EXECUTIVE_FALLBACK_MODELS="model-b,model-c",
        EXECUTIVE_MAX_RETRIES=0,
    )


def _completion(parsed=None, tool_calls=None):
    msg = SimpleNamespace(content=None, parsed=parsed, refusal=None, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None)


class FakeCompletions:
    def __init__(self, script):
        self.script = script  # model -> list of results/exceptions, consumed in order
        self.calls = []

    async def parse(self, **kwargs):
        self.calls.append(kwargs)
        item = self.script[kwargs["model"]].pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _llm(script):
    llm = ChatLLM(_settings())
    fake = FakeCompletions(script)
    llm._client = SimpleNamespace(chat=SimpleNamespace(completions=fake))
    return llm, fake


def test_falls_back_when_a_model_is_busy_or_retired():
    busy = openai.InternalServerError("busy", response=httpx.Response(503, request=REQ), body=None)
    gone = openai.NotFoundError("gone", response=httpx.Response(404, request=REQ), body=None)
    llm, fake = _llm({"model-a": [busy], "model-b": [gone], "model-c": [_completion(Answer(summary="ok"))]})
    res = asyncio.run(llm.structured(model="model-a", system="s", prompt="p", schema=Answer))
    assert res.output.summary == "ok" and res.model == "model-c"
    assert [c["model"] for c in fake.calls] == ["model-a", "model-b", "model-c"]


def test_does_not_fall_back_on_a_bad_key():
    bad = openai.AuthenticationError("bad key", response=httpx.Response(401, request=REQ), body=None)
    llm, fake = _llm({"model-a": [bad], "model-b": [_completion(Answer(summary="never"))]})
    try:
        asyncio.run(llm.structured(model="model-a", system="s", prompt="p", schema=Answer))
        raise AssertionError("expected AIError")
    except AIError as err:
        assert err.code == "ai_auth"
    assert [c["model"] for c in fake.calls] == ["model-a"]


def test_thought_signature_is_sent_back_with_tool_calls(monkeypatch):
    import executive_service.llm.client as client

    async def fake_tool(name, args, scope):
        return '{"revenue": 1}'
    monkeypatch.setattr(client, "run_tool", fake_tool)

    call = SimpleNamespace(
        id="call_1", type="function",
        function=SimpleNamespace(name="get_unit_economics", arguments="{}"),
        model_extra={"extra_content": {"google": {"thought_signature": "sig123"}}},
    )
    llm, fake = _llm({"model-a": [_completion(tool_calls=[call]), _completion(Answer(summary="done"))]})
    res = asyncio.run(llm.structured(
        model="model-a", system="s", prompt="p", schema=Answer,
        tools=["get_unit_economics"], scope=SimpleNamespace(),
    ))
    assert res.output.summary == "done"
    sent = fake.calls[1]["messages"]
    assistant = next(m for m in sent if m["role"] == "assistant")
    assert assistant["tool_calls"][0]["extra_content"] == {"google": {"thought_signature": "sig123"}}
