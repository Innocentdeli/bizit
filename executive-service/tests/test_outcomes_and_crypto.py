"""Outcome grading, credential encryption, LLM client internals and contract freshness."""

import asyncio
import base64
import json
import os

import pytest
from cryptography.exceptions import InvalidTag

from executive_service.contract import CONTRACT_DIR, render
from executive_service.crypto import PREFIX, CryptoError, SecretBox
from executive_service.domain.metrics import METRICS, extract, grade, metrics_for_prompt
from executive_service.llm.client import AIError, ConcurrencyGate, build_messages

# ─── Outcome grading ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("direction", "baseline", "target", "observed", "expected"),
    [
        ("increase", 40, 45, 46, "hit"),
        ("increase", 40, 45, 45, "hit"),
        ("increase", 40, 50, 46, "partial"),  # covered 60% of the way
        ("increase", 40, 50, 42, "miss"),
        ("decrease", 10, 5, 4, "hit"),
        ("decrease", 10, 5, 7, "partial"),
        ("decrease", 10, 5, 12, "miss"),
        ("increase", 100, None, 106, "hit"),  # no target: ≥5% better
        ("increase", 100, None, 102, "partial"),
        ("increase", 100, None, 99, "miss"),
        ("decrease", 20, None, 18, "hit"),
        ("increase", None, None, 5, "unmeasurable"),
        ("increase", 40, 45, None, "unmeasurable"),
        ("increase", 0, None, 3, "hit"),
    ],
)
def test_grading(direction, baseline, target, observed, expected):
    status, note = grade(direction=direction, baseline=baseline, target=target, observed=observed)
    assert status == expected, note
    assert note


def test_extract_handles_missing_and_non_numeric():
    assert extract({"a": {"b": 3}}, ("a", "b")) == 3.0
    assert extract({"a": {"b": None}}, ("a", "b")) is None
    assert extract({"a": {"b": True}}, ("a", "b")) is None
    assert extract(None, ("a",)) is None


def test_metric_registry_prompt_lists_every_key_with_values():
    text = metrics_for_prompt({"win_rate_pct": 41.2})
    assert all(k in text for k in METRICS)
    assert "41.2" in text and "custom" in text


# ─── Credential encryption ───────────────────────────────────────────────────

KEY_A = base64.b64encode(os.urandom(32)).decode()
KEY_B = base64.b64encode(os.urandom(32)).decode()


def test_roundtrip_and_legacy_plaintext_passthrough():
    box = SecretBox(KEY_A)
    enc = box.encrypt("EAAB-live-token")
    assert enc.startswith(PREFIX) and "EAAB" not in enc
    assert box.decrypt(enc) == "EAAB-live-token"
    assert box.decrypt("legacy-plaintext") == "legacy-plaintext"
    assert box.decrypt(None) is None
    assert box.encrypt("x") != box.encrypt("x"), "random IV per encryption"


def test_key_rotation_reads_old_values():
    old = SecretBox(KEY_A).encrypt("token")
    rotated = SecretBox(KEY_B, previous=KEY_A)
    assert rotated.decrypt(old) == "token"
    assert rotated.encrypt("t").split(":")[2] != old.split(":")[2], "new writes use the new key"


def test_tampering_and_unknown_keys_fail_closed():
    enc = SecretBox(KEY_A).encrypt("token")
    tampered = enc[:-2] + ("A" if enc[-2] != "A" else "B") + enc[-1]
    with pytest.raises(InvalidTag):
        SecretBox(KEY_A).decrypt(tampered)
    with pytest.raises(CryptoError):
        SecretBox(KEY_B).decrypt(enc)
    with pytest.raises(CryptoError):
        SecretBox(base64.b64encode(b"short").decode())


def test_crypto_vectors_decrypt():
    v = json.loads((CONTRACT_DIR / "crypto_vectors.json").read_text(encoding="utf-8"))
    box = SecretBox(v["key"])
    for case in v["vectors"]:
        assert box.decrypt(case["encrypted"]) == case["plaintext"]


# ─── LLM client internals ────────────────────────────────────────────────────


def test_shared_context_is_the_cacheable_prefix():
    a = build_messages("persona A", "task", "SHARED")
    b = build_messages("persona B", "other task", "SHARED")
    assert a[0] == b[0] == {"role": "system", "content": "SHARED"}
    assert a[1]["content"] == "persona A"
    assert build_messages("p", "t", None)[0]["content"] == "p"


async def test_concurrency_gate_caps_inflight_and_times_out():
    gate = ConcurrencyGate(limit=2, timeout_s=0.2)
    inflight = peak = 0

    async def work():
        nonlocal inflight, peak
        async with gate:
            inflight += 1
            peak = max(peak, inflight)
            await asyncio.sleep(0.05)
            inflight -= 1

    await asyncio.gather(*(work() for _ in range(6)))
    assert peak == 2

    async def hold():
        async with gate:
            await asyncio.sleep(0.5)

    holders = [asyncio.create_task(hold()) for _ in range(2)]
    await asyncio.sleep(0.01)
    with pytest.raises(AIError) as ei:
        async with gate:
            pass
    assert ei.value.code == "ai_busy"
    await asyncio.gather(*holders)


# ─── Contract artifacts ──────────────────────────────────────────────────────


def test_contract_artifacts_are_fresh():
    for name, content in render().items():
        on_disk = (CONTRACT_DIR / name).read_text(encoding="utf-8")
        assert on_disk == content, f"contract/{name} is stale — run: python -m executive_service.contract"
