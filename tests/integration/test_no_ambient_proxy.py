"""An ambient proxy setting never redirects the bot's own requests.

``HTTP_PROXY``, ``HTTPS_PROXY`` and ``ALL_PROXY`` are read by httpx (``trust_env``) and by libcurl
unless told otherwise. A VPN client, a shell profile or a corporate policy can set them, and then
every robots.txt request would leave through a proxy the operator never chose: a different
egress, a different identity, and an address the SSRF guard never approved (the adapters pin the
approved address and verify the peer). CLAUDE.md allows no proxy at all, so each HTTP adapter
must ignore those variables and connect directly.

The proxy named here is a closed loopback port: if an adapter honoured it, the request would fail
with a connection error instead of reaching the fixture.
"""

from __future__ import annotations

import socket

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.retrieval import RetrievalAdapter, RobotsFetchRequest
from robots_intel.domain.status import RetrievalStatus
from robots_intel.interfaces.composition import Container
from tests.fixtures.server import FixtureServer

PROXY_VARIABLES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")


def closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.fixture
def ambient_proxy(monkeypatch: pytest.MonkeyPatch) -> str:
    proxy = f"http://127.0.0.1:{closed_port()}"
    for name in PROXY_VARIABLES:
        monkeypatch.setenv(name, proxy)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    return proxy


def fetch_request(origin: str) -> RobotsFetchRequest:
    return RobotsFetchRequest(
        resource=plan_origins([origin]).resources[0],
        user_agent="RobotsIntelTest/1.0 (+https://example.invalid/robots-intelligence-bot)",
        timeout_seconds=5.0,
        max_bytes=512 * 1024,
        max_redirects=5,
        correlation_id="corr_proxy",
    )


async def _fetch_directly(adapter: RetrievalAdapter, fixture_server: FixtureServer) -> None:
    try:
        execution = await adapter.fetch(fetch_request(fixture_server.origin))
    finally:
        await adapter.aclose()
    assert execution.status is RetrievalStatus.SUCCESS, execution.error_detail
    assert fixture_server.log.paths == ("/robots.txt",)


@pytest.mark.usefixtures("ambient_proxy")
async def test_the_http_adapter_ignores_proxy_variables(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    await _fetch_directly(local_container.retrieval_adapter(), fixture_server)


@pytest.mark.usefixtures("ambient_proxy")
async def test_the_curl_cffi_adapter_ignores_proxy_variables(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    pytest.importorskip("curl_cffi")
    adapter = next(a for a in await local_container.all_adapters() if str(a.name) == "curl_cffi")
    await _fetch_directly(adapter, fixture_server)
