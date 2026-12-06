"""Stage 9b: API-key enforcement, request IDs and secret handling (ADR 0005, ADR 0022).

The key is checked in the ASGI middleware, before any route or body parsing,
so these tests also prove a refused request learns nothing about validation.
The key must never appear in a response, a problem document or a log line.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from pydantic import SecretStr

from robots_intel.config import ServerSettings, Settings
from robots_intel.interfaces.api.app import create_app
from robots_intel.interfaces.api.middleware import accept_request_id, dashboard_session_token
from robots_intel.interfaces.composition import Container

pytestmark = pytest.mark.anyio

KEY = "k3y-for-tests-only-" + "q8Zr2xLm7Pw4Nv6Tb1Hs9Jd3"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {KEY}"}

PROTECTED = (
    ("GET", "/api/v1/runs"),
    ("POST", "/api/v1/runs"),
    ("GET", "/api/v1/runs/x"),
    ("POST", "/api/v1/runs/x/cancel"),
    ("POST", "/api/v1/runs/x/resume"),
    ("GET", "/api/v1/runs/x/origins"),
    ("GET", "/api/v1/runs/x/exports"),
    ("POST", "/api/v1/inputs/validate"),
    ("POST", "/api/v1/inputs/upload"),
    ("GET", "/api/v1/origins/x"),
    ("GET", "/api/v1/origins/x/raw"),
    ("POST", "/api/v1/origins/x/reanalyse"),
    ("GET", "/api/v1/origins/x/history"),
    ("GET", "/api/v1/adapters"),
    ("GET", "/api/v1/openapi.json"),
    ("GET", "/metrics"),
)


@pytest.fixture
async def keyed(local_container: Container) -> AsyncIterator[httpx.AsyncClient]:
    settings: Settings = local_container.settings.model_copy(
        update={"server": ServerSettings(api_key=SecretStr(KEY), run_worker=False)}
    )
    local_container.settings = settings
    app = create_app(container=local_container)
    app.state.container = local_container
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


@pytest.mark.parametrize(("method", "path"), PROTECTED)
async def test_every_protected_route_refuses_a_missing_key(
    keyed: httpx.AsyncClient, method: str, path: str
) -> None:
    response = await keyed.request(method, path, json={"bad": "body"})
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.headers["www-authenticate"].startswith("Bearer")
    assert response.json()["code"] == "auth_missing"
    assert "validation" not in response.text.lower(), "auth is decided before the body is read"


@pytest.mark.parametrize(
    ("header", "code"),
    [
        ("", "auth_missing"),
        ("Basic abc", "auth_malformed"),
        ("Bearer", "auth_malformed"),
        ("Bearer two words", "auth_malformed"),
        ("Bearer wrong-key", "auth_invalid"),
        (f"Bearer {KEY}x", "auth_invalid"),
        (f"Bearer {KEY[:-1]}", "auth_invalid"),
    ],
)
async def test_a_wrong_key_is_refused_with_a_stable_code(
    keyed: httpx.AsyncClient, header: str, code: str
) -> None:
    response = await keyed.get("/api/v1/runs", headers={"Authorization": header})
    assert response.status_code == 401
    assert response.json()["code"] == code
    assert KEY not in response.text


async def test_the_right_key_is_accepted_and_health_stays_open(keyed: httpx.AsyncClient) -> None:
    assert (await keyed.get("/api/v1/runs", headers=AUTH)).status_code == 200
    assert (await keyed.get("/api/v1/runs", headers={"Authorization": f"bearer {KEY}"})).status_code == 200
    assert (await keyed.get("/healthz")).status_code == 200
    assert (await keyed.get("/readyz")).status_code in (200, 503)


async def test_the_dashboard_redirects_to_login_without_a_session(keyed: httpx.AsyncClient) -> None:
    response = await keyed.get("/dashboard/runs", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/dashboard/login"
    cookie = {"Cookie": f"ri_session={dashboard_session_token(KEY)}"}
    with_session = await keyed.get("/dashboard/runs", headers=cookie, follow_redirects=False)
    assert with_session.status_code != 303, "a valid session passes the middleware"
    assert dashboard_session_token(KEY) != KEY, "the cookie is a digest, never the key"


async def test_the_key_never_reaches_a_response_or_a_log(
    keyed: httpx.AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    responses = [
        await keyed.get("/api/v1/runs", headers={"Authorization": f"Bearer {KEY}-nope"}),
        await keyed.post("/api/v1/runs", headers=AUTH, json={"urls": [], "note": KEY}),
        await keyed.get("/api/v1/runs/missing", headers=AUTH),
    ]
    for response in responses:
        assert KEY not in response.text
    captured = capsys.readouterr()
    assert KEY not in captured.out
    assert KEY not in captured.err
    assert KEY not in repr(keyed)


def test_the_key_is_a_secret_in_settings() -> None:
    settings = ServerSettings(api_key=SecretStr(KEY))
    assert KEY not in repr(settings)
    assert KEY not in str(settings.model_dump())
    assert settings.api_key is not None
    assert settings.api_key.get_secret_value() == KEY


# --------------------------------------------------------------------------- #
# Request IDs
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("incoming", "kept"),
    [
        ("abc-123", True),
        ("A.b_c-9", True),
        ("x" * 64, True),
        ("x" * 65, False),
        ("has space", False),
        ("new\nline", False),
        ("", False),
        ("<script>", False),
    ],
)
def test_only_a_safe_request_id_is_repeated(incoming: str, kept: bool) -> None:
    accepted = accept_request_id(incoming)
    assert (accepted == incoming) is kept
    assert 1 <= len(accepted) <= 64


async def test_a_request_id_is_echoed_and_put_in_every_problem(keyed: httpx.AsyncClient) -> None:
    ok = await keyed.get("/api/v1/runs", headers={**AUTH, "X-Request-ID": "trace-42"})
    assert ok.headers["x-request-id"] == "trace-42"

    refused = await keyed.get("/api/v1/runs", headers={"X-Request-ID": "trace-43"})
    assert refused.headers["x-request-id"] == "trace-43"
    assert refused.json()["request_id"] == "trace-43"

    missing = await keyed.get("/api/v1/runs/none", headers={**AUTH, "X-Request-ID": "trace-44"})
    assert missing.json()["request_id"] == "trace-44"

    generated = await keyed.get("/healthz", headers={"X-Request-ID": "bad id"})
    assert generated.headers["x-request-id"] != "bad id"
    assert len(generated.headers["x-request-id"]) == 32


async def test_an_unexpected_error_is_a_500_problem_without_a_traceback(
    local_container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(self: Container) -> object:
        msg = "boom with internal detail"
        raise RuntimeError(msg)

    app = create_app(container=local_container)
    app.state.container = local_container
    monkeypatch.setattr(Container, "validate_inputs", broken)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        response = await client.post(
            "/api/v1/inputs/validate", json={"urls": ["https://a.example"]}, headers={"X-Request-ID": "r-1"}
        )
    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    assert response.json()["request_id"] == "r-1"
    assert "boom" not in response.text
    assert "Traceback" not in response.text
