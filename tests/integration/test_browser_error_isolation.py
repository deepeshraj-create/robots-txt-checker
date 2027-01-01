"""One site's browser error never reaches the next site (ADR 0036, Bug B).

The defect: a route handler that raised left its exception inside Playwright,
which throws it from the next call made on the same connection. One browser
serves many sites, so that call was usually ``new_context`` for the *next* site:
a healthy origin was sent no request and recorded as ``timeout``.

The first half needs no browser and runs by default. The second half drives the
real engines, Chromium under ``-m browser`` and Camoufox under ``-m camoufox``.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest

from robots_intel.domain.errors import SsrfBlockedError
from robots_intel.domain.status import AdapterName, RetrievalStatus
from robots_intel.infrastructure.network.policy import RobotsOnlyPolicy
from robots_intel.infrastructure.network.ssrf import SsrfGuard
from robots_intel.infrastructure.retrieval.browser import (
    NAVIGATION_GRACE_SECONDS,
    BrowserRetrievalAdapter,
    _Leash,
)
from robots_intel.infrastructure.retrieval.evidence import ExecutionBuilder
from tests.conftest import FakeClock
from tests.fixtures.broken import HEALTHY, BrokenServer, Reply, head
from tests.integration.rungs import BROWSERS, TEST_UA, request_for, rung
from tests.integration.test_browser_policy import StubEngine

TARGET = "http://a.example/robots.txt"
BOTH = pytest.mark.parametrize("name", [AdapterName.PLAYWRIGHT, AdapterName.CAMOUFOX])

# --------------------------------------------------------------------------- #
# The handler itself, without a browser
# --------------------------------------------------------------------------- #


@dataclass
class StubAnswer:
    status: int = 200
    peer: str | None = "93.184.215.14"
    headers_array: list[dict[str, str]] = field(
        default_factory=lambda: [{"name": "content-type", "value": "text/plain"}]
    )

    async def server_addr(self) -> dict[str, Any] | None:
        return None if self.peer is None else {"ipAddress": self.peer, "port": 80}

    async def body(self) -> bytes:
        return b"User-agent: *\nDisallow:\n"


@dataclass
class StubRoute:
    """A route whose every step can be made to fail."""

    url: str = TARGET
    fetch_error: Exception | None = None
    abort_error: Exception | None = None
    fulfill_error: Exception | None = None
    answer: StubAnswer = field(default_factory=StubAnswer)
    calls: list[str] = field(default_factory=list)

    @property
    def request(self) -> Any:
        return type("Request", (), {"url": self.url, "headers": {}})()

    async def fetch(self, **_: object) -> StubAnswer:
        self.calls.append("fetch")
        if self.fetch_error is not None:
            raise self.fetch_error
        return self.answer

    async def abort(self) -> None:
        self.calls.append("abort")
        if self.abort_error is not None:
            raise self.abort_error

    async def fulfill(self, **_: object) -> None:
        self.calls.append("fulfill")
        if self.fulfill_error is not None:
            raise self.fulfill_error


def leash(guard: SsrfGuard | None = None) -> _Leash:
    return _Leash(
        policy=RobotsOnlyPolicy(),
        guard=guard or SsrfGuard(),
        builder=ExecutionBuilder(
            adapter=AdapterName.PLAYWRIGHT,
            adapter_version="test",
            profile="stub",
            requested_url=TARGET,
            started_at=FakeClock().now(),
            started=time.perf_counter(),
        ),
        rate_limiter=None,
        allowed_hosts=None,
        target=TARGET,
        max_redirects=5,
        timeout_ms=1000,
        user_agent=TEST_UA,
    )


@pytest.mark.parametrize(
    "route",
    [
        StubRoute(fetch_error=TimeoutError("Route.fetch: Timeout 1000ms exceeded.")),
        StubRoute(fetch_error=RuntimeError("socket hang up"), abort_error=RuntimeError("already handled")),
        StubRoute(fulfill_error=RuntimeError("the page is gone")),
        StubRoute(url="http://a.example/favicon.ico", abort_error=RuntimeError("the page is gone")),
    ],
    ids=["fetch fails", "fetch and abort fail", "fulfil fails", "aborting a subresource fails"],
)
async def test_the_route_handler_never_raises(route: StubRoute) -> None:
    await leash().handle(route)  # type: ignore[arg-type]


async def test_the_error_is_kept_on_the_attempt_it_belongs_to() -> None:
    failed, healthy = leash(), leash()
    error = TimeoutError("Route.fetch: Timeout 1000ms exceeded.")
    await failed.handle(StubRoute(fetch_error=error))  # type: ignore[arg-type]
    await healthy.handle(StubRoute())  # type: ignore[arg-type]

    assert failed.refusal is error
    assert failed.captured is None
    assert healthy.refusal is None
    assert healthy.captured is not None


async def test_an_error_after_the_evidence_does_not_undo_it() -> None:
    one = leash()
    await one.handle(StubRoute(fulfill_error=RuntimeError("the page is gone")))  # type: ignore[arg-type]
    assert one.captured is not None
    assert one.captured.status == 200
    assert one.refusal is None


@pytest.mark.parametrize("peer", ["10.0.0.5", "127.0.0.1", "169.254.169.254", "::1", "192.168.1.1"])
async def test_an_answer_from_a_private_address_is_discarded(peer: str) -> None:
    """DNS rebinding: the name was public when it was approved and private when it was reached."""
    one = leash(SsrfGuard(allow_private=False))
    await one.handle(StubRoute(answer=StubAnswer(peer=peer)))  # type: ignore[arg-type]
    assert isinstance(one.refusal, SsrfBlockedError)
    assert one.captured is None


async def test_an_answer_from_another_public_address_is_kept_and_recorded() -> None:
    """A CDN may answer the second lookup differently; that is not an attack."""
    one = leash(SsrfGuard(allow_private=False))
    await one.handle(StubRoute(answer=StubAnswer(peer="93.184.215.15")))  # type: ignore[arg-type]
    assert one.captured is not None
    assert one.builder.addresses == ["93.184.215.15"]


# --------------------------------------------------------------------------- #
# The adapter, with a stub browser
# --------------------------------------------------------------------------- #


@dataclass
class StubContext:
    """A browser context that drives the real handler with a ``StubRoute``."""

    route_stub: StubRoute
    close_error: Exception | None = None
    timeouts: list[float] = field(default_factory=list)
    _handler: Callable[[Any], Any] | None = None

    async def route(self, _pattern: str, handler: Callable[[Any], Any]) -> None:
        self._handler = handler

    async def new_page(self) -> StubContext:
        return self

    async def goto(self, url: str, *, wait_until: str, timeout: float) -> None:  # noqa: ASYNC109 - Playwright's own signature
        assert self._handler is not None
        self.timeouts.append(timeout)
        self.route_stub.url = url
        await self._handler(self.route_stub)
        if "fulfill" not in self.route_stub.calls:
            message = "Page.goto: net::ERR_FAILED"
            raise RuntimeError(message)

    async def close(self) -> None:
        if self.close_error is not None:
            raise self.close_error


@dataclass
class StubBrowser:
    contexts: list[StubContext]
    version: str = "stub"

    async def new_context(self, **_: object) -> StubContext:
        return self.contexts.pop(0)


def stubbed(name: AdapterName, *contexts: StubContext) -> BrowserRetrievalAdapter:
    return BrowserRetrievalAdapter(
        policy_factory=RobotsOnlyPolicy,
        ssrf_factory=lambda: SsrfGuard(allow_private=True),
        clock=FakeClock(),
        engine=StubEngine(adapter=name, browser=StubBrowser(list(contexts))),
        allowed_hosts=frozenset(),
    )


LOOPBACK = "http://127.0.0.1:50123"


def local_answer() -> StubAnswer:
    return StubAnswer(peer=None)


@BOTH
async def test_a_failed_site_is_reported_once_and_the_next_one_is_clean(name: AdapterName) -> None:
    timed_out = StubRoute(fetch_error=TimeoutError("Route.fetch: Timeout 2000ms exceeded."))
    adapter = stubbed(name, StubContext(timed_out), StubContext(StubRoute(answer=local_answer())))

    first = await adapter.fetch(request_for(LOOPBACK))
    second = await adapter.fetch(request_for(LOOPBACK))

    assert first.status is RetrievalStatus.TIMEOUT
    assert first.error_detail == "Route.fetch: Timeout 2000ms exceeded."
    assert second.status is RetrievalStatus.SUCCESS
    assert second.error_detail is None


@BOTH
async def test_a_context_that_will_not_close_does_not_replace_the_result(name: AdapterName) -> None:
    context = StubContext(
        StubRoute(answer=local_answer()), close_error=RuntimeError("BrowserContext.close: failed")
    )
    execution = await stubbed(name, context).fetch(request_for(LOOPBACK))
    assert execution.status is RetrievalStatus.SUCCESS


@BOTH
async def test_the_navigation_clock_runs_out_after_the_requests(name: AdapterName) -> None:
    """Equal clocks raced, and the handler's error then surfaced with nobody left to take it."""
    context = StubContext(StubRoute(answer=local_answer()))
    await stubbed(name, context).fetch(request_for(LOOPBACK, timeout_seconds=2.0))
    assert context.timeouts == [(2.0 + NAVIGATION_GRACE_SECONDS) * 1000]


# --------------------------------------------------------------------------- #
# The real engines
# --------------------------------------------------------------------------- #

FAILURES = {
    "never answers": (Reply(hold=True), RetrievalStatus.TIMEOUT),
    "drops the connection": (Reply(), RetrievalStatus.CONNECTION_FAILURE),
    "403, then stalls": (Reply(head("403 Forbidden") + b"part", hold=True), RetrievalStatus.ACCESS_DENIED),
}


@pytest.mark.parametrize("failure", FAILURES)
@pytest.mark.parametrize("name", BROWSERS)
async def test_a_healthy_site_after_a_failing_one_is_healthy(name: AdapterName, failure: str) -> None:
    """Four rounds, because the leak was a race: it hit three rounds in eight before the fix."""
    reply, expected = FAILURES[failure]
    async with rung(name) as adapter:
        for _ in range(4):
            with BrokenServer((reply,)) as broken, BrokenServer((HEALTHY,)) as healthy:
                first = await adapter.fetch(request_for(broken.origin))
                second = await adapter.fetch(request_for(healthy.origin))

                assert first.status is expected, first.error_detail
                assert second.status is RetrievalStatus.SUCCESS, second.error_detail
                assert healthy.paths == ["/robots.txt"]


@pytest.mark.parametrize("name", BROWSERS)
async def test_sites_fetched_at_the_same_time_do_not_share_errors(name: AdapterName) -> None:
    """``browser_concurrency`` is 2: two sites share one browser at the same moment."""
    async with rung(name) as adapter:
        for _ in range(3):
            with BrokenServer((Reply(hold=True),)) as broken, BrokenServer((HEALTHY,)) as healthy:
                first, second = await asyncio.gather(
                    adapter.fetch(request_for(broken.origin)), adapter.fetch(request_for(healthy.origin))
                )
                assert first.status is RetrievalStatus.TIMEOUT, first.error_detail
                assert second.status is RetrievalStatus.SUCCESS, second.error_detail
