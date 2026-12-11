"""Open issue 46: the loopback-only rule applies to the real client, not to a setting (ADR 0005).

``server.host`` is validated, but uvicorn's own ``--host`` decides the socket. The
middleware therefore refuses any request whose *client* is not on this machine, unless
the operator configured remote access (``allow_remote_bind`` and an API key). These
tests drive the ASGI app in process with chosen client addresses; no socket is opened
and nothing binds a non-loopback interface.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, MutableMapping
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from robots_intel.config import ServerSettings, Settings
from robots_intel.interfaces.api.app import PROBLEM_RESPONSES, create_app
from robots_intel.interfaces.api.middleware import client_is_local
from robots_intel.interfaces.composition import Container

pytestmark = pytest.mark.anyio

KEY = "k3y-for-tests-only-" + "R4mT8vQx2Lp6Wn9Yc3Hd7Js1"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {KEY}"}
REMOTE = ("192.168.1.77", 51515)
REFUSED_PATHS = ("/api/v1/runs", "/healthz", "/readyz", "/metrics", "/dashboard", "/dashboard/login")

ClientFactory = Callable[..., httpx.AsyncClient]


@pytest.fixture
async def make_client(local_container: Container) -> AsyncIterator[ClientFactory]:
    """A client whose requests arrive from ``client``, against an app with ``server`` settings."""
    opened: list[httpx.AsyncClient] = []

    def factory(client: tuple[str, int], server: ServerSettings | None = None) -> httpx.AsyncClient:
        settings: Settings = local_container.settings.model_copy(
            update={"server": server or ServerSettings(run_worker=False)}
        )
        local_container.settings = settings
        app = create_app(container=local_container)
        app.state.container = local_container
        transport = httpx.ASGITransport(app=app, client=client)
        c = httpx.AsyncClient(transport=transport, base_url="http://testserver")
        opened.append(c)
        return c

    yield factory
    for c in opened:
        await c.aclose()


def _remote_allowed() -> ServerSettings:
    return ServerSettings(api_key=SecretStr(KEY), allow_remote_bind=True, run_worker=False)


# --------------------------------------------------------------------------- #
# Which clients are local
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("client", "local"),
    [
        (("127.0.0.1", 5), True),
        (("127.8.9.10", 5), True),
        (("::1", 5), True),
        (("::ffff:127.0.0.1", 5), True),
        (None, True),  # a Unix domain socket has no peer address
        (("192.168.1.77", 5), False),
        (("10.0.0.1", 5), False),
        (("0.0.0.0", 5), False),  # noqa: S104 - the address under test, not a bind
        (("2001:db8::1", 5), False),
        (("::ffff:192.168.1.77", 5), False),
        (("fe80::1%eth0", 5), False),
        (("testclient", 50000), False),  # not an IP literal: fail closed
        (("localhost", 5), False),  # a name is never trusted, only an address
        (("", 5), False),
        ((), False),
        (("127.0.0.1",), True),
        ("127.0.0.1", False),  # malformed scope value
        ([None, 5], False),
    ],
)
def test_client_is_local(client: Any, local: bool) -> None:
    assert client_is_local(client) is local


# --------------------------------------------------------------------------- #
# Loopback clients: unchanged
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("client", [("127.0.0.1", 5), ("::1", 5), ("::ffff:127.0.0.1", 5)])
async def test_a_loopback_client_without_a_key_is_served(
    make_client: ClientFactory, client: tuple[str, int]
) -> None:
    c = make_client(client)
    assert (await c.get("/api/v1/runs")).status_code == 200
    assert (await c.get("/healthz")).status_code == 200


# --------------------------------------------------------------------------- #
# Remote clients
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("path", REFUSED_PATHS)
async def test_a_remote_client_is_refused_when_no_remote_access_is_configured(
    make_client: ClientFactory, path: str
) -> None:
    response = await make_client(REMOTE).get(path, headers={"X-Request-ID": "issue-46"})
    assert response.status_code == 403
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "remote_access_refused"
    assert body["request_id"] == "issue-46"
    assert response.headers["X-Request-ID"] == "issue-46"
    assert "allow_remote_bind" in body["detail"]


async def test_a_remote_client_is_refused_even_with_the_right_key_unless_remote_access_is_allowed(
    make_client: ClientFactory,
) -> None:
    c = make_client(REMOTE, ServerSettings(api_key=SecretStr(KEY), run_worker=False))
    response = await c.get("/api/v1/runs", headers=AUTH)
    assert response.status_code == 403
    assert response.json()["code"] == "remote_access_refused"


async def test_allow_remote_bind_without_a_key_is_still_refused(make_client: ClientFactory) -> None:
    c = make_client(REMOTE, ServerSettings(allow_remote_bind=True, run_worker=False))
    assert (await c.get("/api/v1/runs")).status_code == 403
    assert (await c.get("/healthz")).status_code == 403


async def test_configured_remote_access_still_requires_the_key(make_client: ClientFactory) -> None:
    c = make_client(REMOTE, _remote_allowed())
    missing = await c.get("/api/v1/runs")
    assert missing.status_code == 401
    assert missing.json()["code"] == "auth_missing"
    assert (await c.get("/api/v1/runs", headers=AUTH)).status_code == 200
    assert (await c.get("/healthz")).status_code == 200
    assert (await c.get("/dashboard", follow_redirects=False)).status_code == 303


@pytest.mark.parametrize("client", [("2001:db8::1", 5), ("testclient", 50000), ("10.1.2.3", 9)])
async def test_other_non_local_clients_are_refused(
    make_client: ClientFactory, client: tuple[str, int]
) -> None:
    assert (await make_client(client).get("/api/v1/runs")).status_code == 403


@pytest.mark.parametrize(
    "header",
    [
        {"X-Forwarded-For": "127.0.0.1"},
        {"Forwarded": "for=127.0.0.1"},
        {"X-Real-IP": "127.0.0.1"},
        {"X-Forwarded-For": "127.0.0.1", "X-Forwarded-Host": "localhost"},
    ],
)
async def test_forwarding_headers_are_ignored(make_client: ClientFactory, header: dict[str, str]) -> None:
    assert (await make_client(REMOTE).get("/api/v1/runs", headers=header)).status_code == 403


async def test_a_forwarding_header_cannot_make_a_local_client_remote(make_client: ClientFactory) -> None:
    c = make_client(("127.0.0.1", 5))
    assert (await c.get("/api/v1/runs", headers={"X-Forwarded-For": "203.0.113.9"})).status_code == 200


async def test_a_refused_remote_request_never_reads_the_body(local_container: Container) -> None:
    local_container.settings = local_container.settings.model_copy(
        update={"server": ServerSettings(run_worker=False)}
    )
    app = create_app(container=local_container)
    app.state.container = local_container
    sent: list[MutableMapping[str, Any]] = []

    async def receive() -> MutableMapping[str, Any]:
        raise AssertionError("the body was read")

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/runs",
        "raw_path": b"/api/v1/runs",
        "root_path": "",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json"), (b"content-length", b"2")],
        "client": REMOTE,
        "server": ("0.0.0.0", 8000),  # noqa: S104 - the bind under test, simulated
        "app": app,
    }
    await app(scope, receive, send)
    assert sent[0]["status"] == 403


async def test_the_contract_documents_403() -> None:
    assert 403 in PROBLEM_RESPONSES
    document = create_app(settings=Settings(environment="ci")).openapi()
    runs = document["paths"]["/api/v1/runs"]["get"]["responses"]
    assert "403" in runs
