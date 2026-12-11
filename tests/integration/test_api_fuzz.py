"""Stage 9b: property-based fuzzing of the whole committed contract (schemathesis).

Every operation is called with generated inputs in-process. Two things must
hold for all of them:

* **no 5xx** other than the documented 503 of ``/readyz`` on this unmigrated database — a crash
  is a bug, whatever the input;
* **no outbound connection at all** — sockets are patched to refuse, and the
  job worker is off, so ``POST /runs`` may only enqueue. Fuzzing the API must
  never send a request to anything.
"""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

import pytest
import schemathesis
import sqlalchemy as sa
from hypothesis import HealthCheck, settings

from robots_intel.config import AnalysisSettings, DatabaseSettings, ServerSettings, Settings
from robots_intel.infrastructure.persistence.tables import Base
from robots_intel.infrastructure.retrieval.browser import BrowserRetrievalAdapter
from robots_intel.infrastructure.retrieval.curl import CurlCffiRetrievalAdapter
from robots_intel.infrastructure.retrieval.http import HttpRetrievalAdapter
from robots_intel.interfaces.api.app import create_app

pytestmark = pytest.mark.slow


class OutboundConnectionError(AssertionError):
    pass


@pytest.fixture(scope="module")
def fuzz_app(tmp_path_factory: pytest.TempPathFactory) -> Any:
    path: Path = tmp_path_factory.mktemp("fuzz") / "fuzz.db"
    sync = sa.create_engine(f"sqlite:///{path.as_posix()}")
    Base.metadata.create_all(sync)
    sync.dispose()
    config = Settings(
        environment="ci",
        database=DatabaseSettings(url=f"sqlite+aiosqlite:///{path.as_posix()}"),
        server=ServerSettings(run_worker=False),
        analysis=AnalysisSettings(export_dir=(path.parent / "exports").as_posix()),
    )
    return create_app(settings=config)


_LOOPBACK = ("127.0.0.1", "::1")


@pytest.fixture(autouse=True)
def refuse_outbound(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse every connection off this machine, and every retrieval at all.

    Loopback connections are allowed only because the Windows event loop builds
    its self-pipe from a loopback socket pair; no retrieval may happen even to
    loopback, which the adapter patches below enforce.
    """
    real_connect = socket.socket.connect

    def connect(sock: socket.socket, address: Any) -> None:
        host = address[0] if isinstance(address, tuple) else address
        if host not in _LOOPBACK:
            msg = f"outbound connection attempted during API fuzzing: {address!r}"
            raise OutboundConnectionError(msg)
        real_connect(sock, address)

    async def no_fetch(*args: object, **kwargs: object) -> None:
        msg = "a retrieval adapter was asked to fetch during API fuzzing"
        raise OutboundConnectionError(msg)

    monkeypatch.setattr(socket.socket, "connect", connect)
    for adapter in (HttpRetrievalAdapter, CurlCffiRetrievalAdapter, BrowserRetrievalAdapter):
        monkeypatch.setattr(adapter, "fetch", no_fetch)


schema = schemathesis.pytest.from_fixture("fuzz_schema")


@pytest.fixture(scope="module")
def fuzz_schema(fuzz_app: Any) -> Any:
    return schemathesis.openapi.from_asgi("/api/v1/openapi.json", _from_loopback(fuzz_app))


def _from_loopback(app: Any) -> Any:
    """Schemathesis loads the schema through Starlette's TestClient, whose peer is the
    string ``"testclient"``; the issue 46 guard refuses a peer that is not a loopback
    address. Present the loader's requests as coming from 127.0.0.1, as a real local
    client would. Test-only: production code trusts no such affordance."""

    async def wrapped(scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await app(scope, receive, send)

    return wrapped


@schema.parametrize()
@settings(max_examples=15, deadline=None, suppress_health_check=list(HealthCheck))
def test_no_input_crashes_the_api_or_leaves_the_process(case: Any, fuzz_app: Any) -> None:
    from starlette.testclient import TestClient  # noqa: PLC0415

    with TestClient(fuzz_app, client=("127.0.0.1", 50000)) as client:
        response = case.call(session=client)
    if case.path == "/readyz" and response.status_code == 503:
        return  # documented: this fuzz database is deliberately not migrated, so not ready
    assert response.status_code < 500, (case.method, case.path, response.status_code, response.text[:300])
    content_type = response.headers.get("content-type") or [""]
    if str(content_type[0] if isinstance(content_type, list) else content_type).startswith(
        "application/problem+json"
    ):
        assert response.json()["code"], "every problem carries a stable code"
