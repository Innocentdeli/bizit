"""LLM contracts, sanitizers, action-payload validation, ids and request signing."""

import json

import pytest
from openai.lib._pydantic import to_strict_json_schema

from executive_service.actions.catalog import CATALOG, Validated, catalog_for_prompt, validate_proposed_action
from executive_service.api.security import sign
from executive_service.domain.schemas import (
    ChairResolution,
    CmoPlan,
    ExecutivePosition,
    ExecutiveRebuttal,
    GrowthLoopCopy,
    PlanReview,
    ProposedAction,
    sanitize_actions,
    sanitize_position,
)
from executive_service.ids import new_id


@pytest.mark.parametrize(
    "model", [ExecutivePosition, ExecutiveRebuttal, ChairResolution, CmoPlan, PlanReview, GrowthLoopCopy]
)
def test_llm_models_are_strict_schema_compatible(model):
    schema = to_strict_json_schema(model)
    assert set(schema["required"]) == set(schema["properties"])
    assert schema.get("additionalProperties") is False


def test_wire_format_is_camel_case():
    keys = set(to_strict_json_schema(ExecutivePosition)["properties"])
    assert "questionsForBoard" in keys
    assert "questions_for_board" not in keys


def test_sanitizer_clamps_and_truncates():
    p = ExecutivePosition(
        stance="support",
        headline="x" * 1000,
        analysis="a",
        evidence=[],
        risks=[],
        recommendations=["r"] * 20,
        conditions=[],
        questions_for_board=[],
        confidence=85,  # percent -> fraction
        relevance=-3,
    )
    s = sanitize_position(p)
    assert len(s.headline) == 240
    assert len(s.recommendations) == 5
    assert s.confidence == 0.85
    assert s.relevance == 0


def test_sanitize_actions_bounds_values():
    a = ProposedAction(
        owner_agent_id="finance",
        type="advisory",
        title="t",
        rationale="r",
        priority="low",
        kpi="k",
        target="t",
        due_in_days=9999,
        estimated_cost=-50,
        payload_json="x" * 30_000,
    )
    out = sanitize_actions([a] * 10, 3)
    assert len(out) == 3
    assert out[0].due_in_days == 365
    assert out[0].estimated_cost == 0
    assert out[0].payload_json == "{}"


def test_catalog_validation_paths():
    assert validate_proposed_action("advisory", "{}") == "advisory"
    assert "Unknown action type" in validate_proposed_action("drop_tables", "{}")
    assert validate_proposed_action("create_internal_memo", "{not json") == "Payload was not valid JSON"
    assert "Invalid payload" in validate_proposed_action("create_internal_memo", json.dumps({"title": "x"}))
    ok = validate_proposed_action(
        "create_marketing_project",
        json.dumps({"title": "Test", "objectiveType": "revenue", "budgetTotal": 5000}),
    )
    assert isinstance(ok, Validated)
    assert ok.estimated_cost == 5000


def test_enroll_requires_a_target():
    assert "sequenceId or sequenceName" in validate_proposed_action("enroll_leads_in_sequence", "{}")


def test_catalog_prompt_lists_every_action():
    text = catalog_for_prompt()
    assert all(t in text for t in CATALOG)
    assert "advisory" in text


def test_signature_binds_every_field():
    base = {"ts": "1", "method": "POST", "path": "/v1/x", "query": "a=1", "user": "u1", "body": b"{}"}
    sig = sign("secret", **base)
    for field, value in [
        ("ts", "2"),
        ("method", "GET"),
        ("path", "/v1/y"),
        ("query", "a=2"),
        ("user", "u2"),
        ("body", b"[]"),
    ]:
        assert sign("secret", **{**base, field: value}) != sig
    assert sign("other", **base) != sig


def test_ids_are_unique_and_prisma_shaped():
    ids = {new_id() for _ in range(5000)}
    assert len(ids) == 5000
    assert all(i.startswith("c") and len(i) == 25 for i in ids)
