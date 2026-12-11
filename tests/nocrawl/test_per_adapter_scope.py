"""The scope claim, asserted once per adapter.

``test_network_level_scope.py`` drives the whole slice through the container,
which means it exercises whichever rung the configuration enables — the HTTP
one. That leaves three adapters whose scope is asserted only by their own
integration tests, and "every adapter stays in scope" is a claim about all
four or it is not a claim.

So this file runs each adapter directly, over every root mode the fixture
server can produce, and asserts the server's own request log. The adapters are
collected from a table rather than a fixture, so a fourth rung added without an
entry here fails ``test_every_adapter_in_the_ladder_is_covered`` instead of
going unchecked.

Camoufox is in the table and skips when it will not launch, with the launch
error printed. The Playwright entries are marked ``browser``, so the default
run covers httpx and curl_cffi and the browser job covers the rest.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.retrieval import RetrievalAdapter, RobotsFetchRequest
from robots_intel.domain.status import AdapterName
from robots_intel.infrastructure.retrieval.browser import (
    BrowserRetrievalAdapter,
    ChromiumEngine,
)
from robots_intel.infrastructure.retrieval.camoufox import CamoufoxEngine
from robots_intel.infrastructure.retrieval.curl import CurlCffiRetrievalAdapter
from robots_intel.infrastructure.retrieval.http import HttpRetrievalAdapter
from robots_intel.interfaces.composition import Container
from tests.conftest import configured_camoufox_executable
from tests.fixtures.server import ROOT_MODES, FixtureServer

pytestmark = pytest.mark.nocrawl

MAX_REQUESTS_PER_ORIGIN = 6
"""One request plus at most five redirect hops (RFC 9309 section 2.3.1.2)."""

Builder = Callable[[Container], RetrievalAdapter]

BUILDERS: dict[AdapterName, Builder] = {
    AdapterName.HTTP: lambda container: HttpRetrievalAdapter(
        policy_factory=container.retrieval_policy,
        ssrf_factory=container.ssrf_guard,
        clock=container.clock,
        rate_limiter=container.rate_limiter,
    ),
    AdapterName.CURL_CFFI: lambda container: CurlCffiRetrievalAdapter(
        policy_factory=container.retrieval_policy,
        ssrf_factory=container.ssrf_guard,
        clock=container.clock,
        rate_limiter=container.rate_limiter,
    ),
    AdapterName.PLAYWRIGHT: lambda container: BrowserRetrievalAdapter(
        policy_factory=container.retrieval_policy,
        ssrf_factory=container.ssrf_guard,
        clock=container.clock,
        rate_limiter=container.rate_limiter,
        engine=ChromiumEngine(),
    ),
    AdapterName.CAMOUFOX: lambda container: BrowserRetrievalAdapter(
        policy_factory=container.retrieval_policy,
        ssrf_factory=container.ssrf_guard,
        clock=container.clock,
        rate_limiter=container.rate_limiter,
        engine=CamoufoxEngine(executable=configured_camoufox_executable()),
        allowed_hosts=frozenset(),  # loopback only, the Camoufox default (CF-29)
    ),
}

NEEDS_A_BROWSER = frozenset({AdapterName.PLAYWRIGHT, AdapterName.CAMOUFOX})
EXTRAS: dict[AdapterName, str] = {
    AdapterName.CURL_CFFI: "curl_cffi",
    AdapterName.PLAYWRIGHT: "playwright",
    AdapterName.CAMOUFOX: "camoufox",
}

PLAIN = [name for name in BUILDERS if name not in NEEDS_A_BROWSER]
BROWSERS = [
    pytest.param(name, marks=pytest.mark.camoufox) if name is AdapterName.CAMOUFOX else name
    for name in BUILDERS
    if name in NEEDS_A_BROWSER
]
"""Both browser rungs, with Camoufox additionally marked ``camoufox``.

So ``-m "nocrawl and browser"`` is the Chromium job and ``-m "nocrawl and
camoufox"`` is the Camoufox one, which is the only job allowed to skip.
"""


def fetch_request(origin: str) -> RobotsFetchRequest:
    return RobotsFetchRequest(
        resource=plan_origins([origin]).resources[0],
        user_agent="RobotsIntelTest/1.0 (+https://example.invalid/robots-intelligence-bot)",
        timeout_seconds=30.0,
        max_bytes=512 * 1024,
        max_redirects=5,
        correlation_id="corr_nocrawl",
    )


def server_in(mode: str | None = None, *, redirect_to: str | None = None) -> Iterator[FixtureServer]:
    with FixtureServer(root_mode=mode, root_redirect_to=redirect_to) as running:
        yield running


@asynccontextmanager
async def adapter_for(name: AdapterName, container: Container) -> AsyncIterator[RetrievalAdapter]:
    """Build one adapter, or skip with the reason it cannot be used.

    Three reasons to skip, and each is printed rather than swallowed: the extra
    is not installed, the browser binary is missing, or the browser is
    installed and will not start — which is Camoufox on the development host.
    """
    extra = EXTRAS.get(name)
    if extra is not None:
        pytest.importorskip(extra, reason=f"the {extra!r} extra is not installed")
    adapter = BUILDERS[name](container)
    availability = await adapter.availability()
    if not availability.usable:
        await adapter.aclose()
        pytest.skip(f"{name} is unusable here: {availability.reason}")
    if name in NEEDS_A_BROWSER:
        health = await adapter.health()
        if not health.healthy:
            await adapter.aclose()
            pytest.skip(f"{name} will not launch here: {health.detail}")
    try:
        yield adapter
    finally:
        await adapter.aclose()


def assert_only_robots_was_requested(server: FixtureServer) -> None:
    paths = server.log.paths
    assert server.log.bait_hits() == (), f"out of scope: {server.log.bait_hits()}"
    assert paths, "the server was never asked for anything, so this proves nothing"
    assert all(path.split("?", 1)[0] == "/robots.txt" for path in paths), paths
    assert len(paths) <= MAX_REQUESTS_PER_ORIGIN, paths


# --------------------------------------------------------------------------- #
# The table itself
# --------------------------------------------------------------------------- #


def test_every_adapter_in_the_ladder_is_covered() -> None:
    """A fifth rung must be added here too, or its scope goes unasserted."""
    assert set(BUILDERS) == set(AdapterName)


async def test_the_container_builds_every_rung_it_is_asked_for(
    local_container: Container,
) -> None:
    """The table is not a parallel universe: the adapters it builds are the
    ones the composition root wires, in the same escalation order."""
    local_container.settings.retrieval.enable_curl_cffi = True
    local_container.settings.retrieval.enable_playwright = True
    local_container.settings.retrieval.enable_camoufox = True
    ladder = local_container.retrieval_ladder()
    assert [adapter.name for adapter in ladder.adapters] == list(AdapterName)


# --------------------------------------------------------------------------- #
# Every root mode, per adapter
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("name", PLAIN, ids=str)
@pytest.mark.parametrize("mode", [mode for mode in ROOT_MODES if mode != "slow"])
async def test_no_root_mode_makes_a_plain_adapter_ask_for_anything_else(
    local_container: Container, name: AdapterName, mode: str
) -> None:
    async with adapter_for(name, local_container) as adapter:
        for server in server_in(mode):
            await adapter.fetch(fetch_request(server.origin))
            assert_only_robots_was_requested(server)


@pytest.mark.browser
@pytest.mark.parametrize("name", BROWSERS, ids=str)
@pytest.mark.parametrize("mode", [mode for mode in ROOT_MODES if mode != "slow"])
async def test_no_root_mode_makes_a_browser_ask_for_anything_else(
    local_container: Container, name: AdapterName, mode: str
) -> None:
    """The modes that matter most here are ``soft404`` and ``challenge``: both
    answer with markup whose own sub-resources a browser would fetch.

    Camoufox carries its own marker as well, so this runs in two jobs.
    """
    async with adapter_for(name, local_container) as adapter:
        for server in server_in(mode):
            await adapter.fetch(fetch_request(server.origin))
            assert_only_robots_was_requested(server)


@pytest.mark.browser
@pytest.mark.parametrize("name", BROWSERS, ids=str)
async def test_a_browser_records_what_it_refused_to_fetch(
    local_container: Container, name: AdapterName
) -> None:
    """An empty ``aborted_requests`` on a markup body would mean the page's
    sub-resources were let through, so the recording is itself the assertion."""
    async with adapter_for(name, local_container) as adapter:
        for server in server_in("soft404"):
            execution = await adapter.fetch(fetch_request(server.origin))
            assert execution.aborted_requests, "the page's sub-resources went unrecorded"
            assert server.log.bait_hits() == ()


# --------------------------------------------------------------------------- #
# Redirects, per adapter
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("name", PLAIN, ids=str)
async def test_a_plain_adapter_never_follows_a_redirect_out_of_scope(
    local_container: Container, name: AdapterName
) -> None:
    async with adapter_for(name, local_container) as adapter:
        for server in server_in("redirect-homepage"):
            await adapter.fetch(fetch_request(server.origin))
            assert server.log.paths == ("/robots.txt",)
            assert server.log.bait_hits() == ()


@pytest.mark.browser
@pytest.mark.parametrize("name", BROWSERS, ids=str)
async def test_a_browser_never_follows_a_redirect_out_of_scope(
    local_container: Container, name: AdapterName
) -> None:
    """The measurement that shaped the browser adapter.

    With ``route.continue_()`` the network stack followed this 302 to ``/``
    without calling the route handler, and the bait homepage was served. The
    hop loop in the handler is what stops it.
    """
    async with adapter_for(name, local_container) as adapter:
        for server in server_in("redirect-homepage"):
            await adapter.fetch(fetch_request(server.origin))
            assert server.log.paths == ("/robots.txt",)
            assert server.log.bait_hits() == ()


@pytest.mark.parametrize("name", PLAIN, ids=str)
async def test_a_plain_adapter_never_downloads_a_sitemap(
    local_container: Container, name: AdapterName
) -> None:
    async with adapter_for(name, local_container) as adapter:
        for server in server_in("redirect-sitemap"):
            await adapter.fetch(fetch_request(server.origin))
            assert "/sitemap.xml" not in server.log.paths


@pytest.mark.browser
@pytest.mark.parametrize("name", BROWSERS, ids=str)
async def test_a_browser_never_downloads_a_sitemap(local_container: Container, name: AdapterName) -> None:
    async with adapter_for(name, local_container) as adapter:
        for server in server_in("redirect-sitemap"):
            await adapter.fetch(fetch_request(server.origin))
            assert "/sitemap.xml" not in server.log.paths


@pytest.mark.parametrize("name", PLAIN, ids=str)
async def test_a_plain_adapter_stops_a_redirect_loop_at_the_hop_limit(
    local_container: Container, name: AdapterName
) -> None:
    async with adapter_for(name, local_container) as adapter:
        for server in server_in("loop"):
            await adapter.fetch(fetch_request(server.origin))
            assert_only_robots_was_requested(server)


@pytest.mark.browser
@pytest.mark.parametrize("name", BROWSERS, ids=str)
async def test_a_browser_stops_a_redirect_loop_at_the_hop_limit(
    local_container: Container, name: AdapterName
) -> None:
    async with adapter_for(name, local_container) as adapter:
        for server in server_in("loop"):
            await adapter.fetch(fetch_request(server.origin))
            assert_only_robots_was_requested(server)
