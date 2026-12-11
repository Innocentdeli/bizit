"""Cross-language contract artifacts (run: python -m executive_service.contract).

Writes, under ./contract:
  - wire.schema.json   JSON Schema of every model on the wire (source for the
                       generated TypeScript types in dima/src/lib/executive/wire.generated.ts)
  - hmac_vectors.json  request-signing test vectors verified by the TypeScript client tests
  - crypto_vectors.json credential-encryption vectors verified by the TypeScript secrets tests

tests/test_contract_artifacts.py fails if any artifact is stale.
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from typing import Annotated, Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import Field, RootModel

from executive_service.api.security import sign
from executive_service.crypto import PREFIX, SecretBox, key_id
from executive_service.domain.schemas import (
    ActionItemView,
    ActionsCreated,
    AgentFailed,
    AgentPositionEvent,
    AgentRebuttalEvent,
    AgentThinking,
    AgentTool,
    CamelModel,
    ChairResolution,
    CmoPlan,
    ConsensusEvent,
    ConsensusResult,
    ExecutivePosition,
    ExecutiveRebuttal,
    LeadSelected,
    OutcomeReviewView,
    ResolutionEvent,
    SessionCompleted,
    SessionFailed,
    SessionStarted,
    SnapshotReady,
)

CONTRACT_DIR = Path(__file__).resolve().parents[2] / "contract"


class BoardEvent(
    RootModel[
        Annotated[
            SessionStarted
            | SnapshotReady
            | AgentThinking
            | AgentTool
            | AgentPositionEvent
            | AgentRebuttalEvent
            | AgentFailed
            | LeadSelected
            | ConsensusEvent
            | ResolutionEvent
            | ActionsCreated
            | SessionCompleted
            | SessionFailed,
            Field(discriminator="type"),
        ]
    ]
):
    """One NDJSON line of a board session stream (each line also carries a `seq`)."""


class WireContract(CamelModel):
    """Root container — exists only so every wire model lands in one schema document."""

    board_event: BoardEvent
    action_item_view: ActionItemView
    outcome_review_view: OutcomeReviewView
    consensus_result: ConsensusResult
    chair_resolution: ChairResolution
    executive_position: ExecutivePosition
    executive_rebuttal: ExecutiveRebuttal
    cmo_plan: CmoPlan


def _strip_property_titles(node: Any) -> Any:
    """Keep model titles (they become TS type names) but drop per-property titles (they'd become noise aliases)."""
    if isinstance(node, dict):
        out = {k: _strip_property_titles(v) for k, v in node.items()}
        if isinstance(out.get("properties"), dict):
            for prop in out["properties"].values():
                if isinstance(prop, dict):
                    prop.pop("title", None)
        return out
    if isinstance(node, list):
        return [_strip_property_titles(v) for v in node]
    return node


def wire_schema() -> dict[str, Any]:
    schema: dict[str, Any] = _strip_property_titles(WireContract.model_json_schema(mode="serialization", by_alias=True))
    return schema


def hmac_vectors() -> list[dict[str, str]]:
    cases = [
        {
            "secret": "s3cr3t",
            "ts": "1700000000",
            "method": "POST",
            "path": "/v1/boardroom/sessions",
            "query": "",
            "user": "u1",
            "body": '{"topic":"Grow repeat sales"}',
        },
        {
            "secret": "s3cr3t",
            "ts": "1700000001",
            "method": "GET",
            "path": "/v1/sessions",
            "query": "kind=boardroom&limit=20",
            "user": "u1",
            "body": "",
        },
        {
            "secret": "ünïcødé-🔑",
            "ts": "1700000002",
            "method": "PATCH",
            "path": "/v1/admin/agents/sales",
            "query": "",
            "user": "admin_1",
            "body": '{"promptAddendum":"Naira ₦ pricing — focus"}',
        },
        {
            "secret": "s3cr3t",
            "ts": "1700000003",
            "method": "PUT",
            "path": "/v1/autopilot",
            "query": "",
            "user": "",
            "body": "{}",
        },
    ]
    return [
        {
            **c,
            "signature": sign(
                c["secret"],
                ts=c["ts"],
                method=c["method"],
                path=c["path"],
                query=c["query"],
                user=c["user"],
                body=c["body"].encode(),
            ),
        }
        for c in cases
    ]


def crypto_vectors() -> dict[str, Any]:
    key = bytes(range(32))
    key_b64 = base64.b64encode(key).decode()
    iv = bytes(range(12))
    out = []
    for plaintext in ["EAAB-sandbox_token", "sk_live_51Hx…", "ünïcødé-🔑 token"]:
        ct = AESGCM(key).encrypt(iv, plaintext.encode(), None)
        encoded = f"{PREFIX}{key_id(key)}:{base64.urlsafe_b64encode(iv).rstrip(b'=').decode()}:{base64.urlsafe_b64encode(ct).rstrip(b'=').decode()}"
        assert SecretBox(key_b64).decrypt(encoded) == plaintext
        out.append({"plaintext": plaintext, "encrypted": encoded})
    return {"key": key_b64, "keyId": key_id(key), "vectors": out}


def _dump(o: Any) -> str:
    return json.dumps(o, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def render() -> dict[str, str]:
    return {
        "wire.schema.json": _dump(wire_schema()),
        "hmac_vectors.json": _dump(hmac_vectors()),
        "crypto_vectors.json": _dump(crypto_vectors()),
    }


def main() -> int:
    CONTRACT_DIR.mkdir(exist_ok=True)
    for name, content in render().items():
        (CONTRACT_DIR / name).write_text(content, encoding="utf-8")
        print(f"wrote contract/{name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
