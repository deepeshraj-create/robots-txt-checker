"""Stage 3 contract tests: the declared surface is real and the rules bite.

These do not test behaviour — there is none yet. They test that the contract
committed in this stage is internally consistent, so a later stage cannot
quietly change it without the diff showing up here.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from scripts.export_openapi import render

from robots_intel.config import DEFAULT_USER_AGENT, RetrievalSettings, ServerSettings
from robots_intel.interfaces.api.app import API_PREFIX, create_app
from robots_intel.interfaces.api.schemas import SCHEMA_VERSION

OPENAPI_PATH = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.json"

EXPECTED_PATHS = {
    "/healthz": {"get"},
    "/readyz": {"get"},
    "/metrics": {"get"},
    f"{API_PREFIX}/runs": {"get", "post"},
    f"{API_PREFIX}/runs/{{run_id}}": {"get"},
    f"{API_PREFIX}/runs/{{run_id}}/cancel": {"post"},
    f"{API_PREFIX}/runs/{{run_id}}/resume": {"post"},
    f"{API_PREFIX}/runs/{{run_id}}/origins": {"get"},
    f"{API_PREFIX}/runs/{{run_id}}/exports": {"get", "post"},
    f"{API_PREFIX}/runs/{{run_id}}/exports/{{export_id}}/download": {"get"},
    f"{API_PREFIX}/inputs/validate": {"post"},
    f"{API_PREFIX}/inputs/upload": {"post"},
    f"{API_PREFIX}/origins/{{origin_id}}": {"get"},
    f"{API_PREFIX}/origins/{{origin_id}}/attempts": {"get"},
    f"{API_PREFIX}/origins/{{origin_id}}/analysis": {"get"},
    f"{API_PREFIX}/origins/{{origin_id}}/bots": {"get"},
    f"{API_PREFIX}/origins/{{origin_id}}/warnings": {"get"},
    f"{API_PREFIX}/origins/{{origin_id}}/raw": {"get"},
    f"{API_PREFIX}/origins/{{origin_id}}/reanalyse": {"post"},
    f"{API_PREFIX}/origins/{{origin_id}}/history": {"get"},
    f"{API_PREFIX}/origins/{{origin_id}}/history/diff": {"get"},
    f"{API_PREFIX}/adapters": {"get"},
}


@pytest.fixture(scope="module")
def document() -> dict[str, Any]:
    app = create_app()
    schema: dict[str, Any] = app.openapi()
    return schema


def test_committed_openapi_matches_the_code() -> None:
    """``docs/api/openapi.json`` is generated, not hand-edited."""
    assert OPENAPI_PATH.read_text(encoding="utf-8") == render()


def test_the_declared_surface_is_exactly_what_stage_3_promised(document: dict[str, Any]) -> None:
    declared = {
        path: {method for method in operations if method in {"get", "post", "put", "patch", "delete"}}
        for path, operations in document["paths"].items()
    }
    assert declared == EXPECTED_PATHS


def test_every_route_declares_a_problem_response(document: dict[str, Any]) -> None:
    """Errors are RFC 9457 everywhere, so clients need one error shape only."""
    exempt = {"/healthz", "/readyz", "/metrics"}
    for path, operations in document["paths"].items():
        if path in exempt:
            continue
        for method, operation in operations.items():
            if method not in {"get", "post"}:
                continue
            assert "400" in operation["responses"], f"{method.upper()} {path} declares no 400"


def test_unimplemented_routes_answer_501_not_500(document: dict[str, Any]) -> None:
    """A declared-but-unbuilt route must say so, not crash.

    Since Stage 9c every declared route is built, so none may still declare a
    501: a placeholder left behind would be an unexplained 501 in the contract.
    """
    for path, operations in document["paths"].items():
        for method, operation in operations.items():
            assert "501" not in operation.get("responses", {}), f"{method.upper()} {path} still declares 501"


def test_healthz_is_live_without_any_dependency() -> None:
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_the_api_description_states_the_scope_and_no_circumvention_rules(document: dict[str, Any]) -> None:
    description = document["info"]["description"]
    for phrase in ("robots.txt", "never requests", "Sitemap:", "circumvent", "unknown"):
        assert phrase in description


def test_schema_version_is_pinned() -> None:
    assert SCHEMA_VERSION == "1.0.0"


def test_api_models_reject_unknown_fields(document: dict[str, Any]) -> None:
    """``extra="forbid"`` on every boundary model, so typos are caught."""
    for name, schema in document["components"]["schemas"].items():
        if schema.get("type") != "object" or "ValidationError" in name:
            continue
        assert schema.get("additionalProperties") is False, f"{name} accepts unknown fields"


# --------------------------------------------------------------------------- #
# Policy validators (ADR 0003, ADR 0005)
# --------------------------------------------------------------------------- #


def test_the_default_user_agent_is_honest() -> None:
    assert RetrievalSettings().user_agent == DEFAULT_USER_AGENT
    assert RetrievalSettings().user_agent_is_placeholder is True


@pytest.mark.parametrize(
    "disguise",
    [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "RobotsBot/1.0 Chrome/124.0.0.0 (+https://example.org/bot)",
        "Safari/537.36 (+https://example.org/bot)",
    ],
)
def test_a_browser_like_user_agent_is_refused(disguise: str) -> None:
    with pytest.raises(ValidationError, match="honestly"):
        RetrievalSettings(user_agent=disguise)


@pytest.mark.parametrize(
    ("bad", "expected"),
    [
        ("robots-intel", "product token"),
        ("RobotsIntelligenceBot/1.0", "contact URL"),
    ],
)
def test_an_unidentifiable_user_agent_is_refused(bad: str, expected: str) -> None:
    with pytest.raises(ValidationError, match=expected):
        RetrievalSettings(user_agent=bad)


def test_binding_beyond_loopback_needs_an_explicit_opt_in() -> None:
    with pytest.raises(ValidationError, match="allow_remote_bind"):
        ServerSettings(host="0.0.0.0")  # noqa: S104 - asserting this is refused


def test_binding_beyond_loopback_needs_a_real_api_key() -> None:
    with pytest.raises(ValidationError, match="api_key is required"):
        ServerSettings(host="0.0.0.0", allow_remote_bind=True)  # noqa: S104 - asserting this is refused
    with pytest.raises(ValidationError, match="at least 32"):
        ServerSettings(host="10.0.0.5", allow_remote_bind=True, api_key=SecretStr("short"))
    with pytest.raises(ValidationError, match="placeholder"):
        ServerSettings(host="10.0.0.5", allow_remote_bind=True, api_key=SecretStr("changeme-" + "0" * 32))


def test_a_loopback_bind_needs_nothing() -> None:
    assert ServerSettings().is_loopback is True


def test_the_openapi_document_contains_no_credential_looking_values() -> None:
    """The committed contract must never carry a real token or cookie value."""
    text = json.dumps(json.loads(OPENAPI_PATH.read_text(encoding="utf-8")))
    for marker in ("Bearer ", "ghp_", "AKIA", "-----BEGIN", "__cf_bm="):
        assert marker not in text
