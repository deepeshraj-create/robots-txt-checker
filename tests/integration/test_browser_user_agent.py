"""Open issue 35: the browser rungs put **our** User-Agent on the wire, never the browser's.

Found by the first real Camoufox launch (2026-12-06): Camoufox applies the
context's User-Agent to ``navigator.userAgent`` but builds the request with its
generated identity's ``Mozilla/5.0 ... Firefox/158.0`` header, and the leash's
``route.fetch()`` reused it. The leash now sends every hop with
:func:`honest_request_headers`. These tests need no browser: they drive the
leash with a fake route that behaves the way Camoufox was measured to, and they
run in the default suite. The over-the-wire proofs, against a real browser and
the fixture server, are ``test_the_user_agent_on_the_wire_is_ours*`` and
``test_every_redirect_hop_carries_our_user_agent*`` in the Chromium and
Camoufox adapter suites.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.status import AdapterName
from robots_intel.infrastructure.network.policy import RobotsOnlyPolicy
from robots_intel.infrastructure.network.ssrf import SsrfGuard
from robots_intel.infrastructure.retrieval.browser import _Leash, honest_request_headers
from robots_intel.infrastructure.retrieval.evidence import ExecutionBuilder

OURS = "RobotsIntelTest/1.0 (+https://example.invalid/robots-intelligence-bot)"
CAMOUFOX_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:158.0) Gecko/20100101 Firefox/158.0"
TARGET = "https://approved.example/robots.txt"


# --------------------------------------------------------------------------- #
# honest_request_headers
# --------------------------------------------------------------------------- #


def test_the_generated_firefox_user_agent_is_replaced_and_the_rest_kept() -> None:
    sent = honest_request_headers({"user-agent": CAMOUFOX_UA, "accept": "text/plain"}, OURS)
    assert sent == {"accept": "text/plain", "user-agent": OURS}


@pytest.mark.parametrize("spelling", ["User-Agent", "USER-AGENT", "user-Agent"])
def test_every_spelling_of_the_header_is_dropped_so_there_is_exactly_one(spelling: str) -> None:
    sent = honest_request_headers({spelling: CAMOUFOX_UA, "user-agent": CAMOUFOX_UA}, OURS)
    assert [name for name in sent if name.lower() == "user-agent"] == ["user-agent"]
    assert sent["user-agent"] == OURS


def test_a_request_with_no_user_agent_gets_ours() -> None:
    assert honest_request_headers({}, OURS) == {"user-agent": OURS}


@pytest.mark.parametrize("missing", ["", "   ", "\t"])
def test_no_user_agent_of_ours_is_refused_rather_than_sending_the_browsers(missing: str) -> None:
    with pytest.raises(ConfigurationError, match="never sends the browser's own identity"):
        honest_request_headers({"user-agent": CAMOUFOX_UA}, missing)


_NAMES = st.sampled_from(["user-agent", "User-Agent", "accept", "Accept-Language", "x-custom", "referer"])


@given(st.dictionaries(_NAMES, st.text(min_size=1, max_size=20), max_size=6))
def test_whatever_the_browser_sends_only_ours_goes_out(browser: dict[str, str]) -> None:
    sent = honest_request_headers(browser, OURS)
    assert [value for name, value in sent.items() if name.lower() == "user-agent"] == [OURS]
    assert {k: v for k, v in sent.items() if k.lower() != "user-agent"} == {
        k: v for k, v in browser.items() if k.lower() != "user-agent"
    }


# --------------------------------------------------------------------------- #
# the leash, driven by a route that behaves like Camoufox's
# --------------------------------------------------------------------------- #


@dataclass
class _Request:
    url: str
    headers: dict[str, str]


@dataclass
class _Response:
    status: int = 200
    headers_array: list[dict[str, str]] = field(
        default_factory=lambda: [{"name": "content-type", "value": "text/plain"}]
    )

    async def server_addr(self) -> None:
        """Playwright reports none for some answers; the check is tested elsewhere."""

    async def body(self) -> bytes:
        return b"User-agent: *\nDisallow:\n"


@dataclass
class CamoufoxLikeRoute:
    """The intercepted request carries the generated Firefox identity, as measured."""

    url: str = TARGET
    fetches: list[dict[str, Any]] = field(default_factory=list)
    fulfilled: bool = False
    aborted: bool = False

    @property
    def request(self) -> _Request:
        return _Request(self.url, {"user-agent": CAMOUFOX_UA, "accept": "*/*"})

    async def fetch(self, **kwargs: Any) -> _Response:
        self.fetches.append(kwargs)
        return _Response()

    async def fulfill(self, **_: Any) -> None:
        self.fulfilled = True

    async def abort(self) -> None:
        self.aborted = True


def leash(user_agent: str) -> _Leash:
    return _Leash(
        policy=RobotsOnlyPolicy(),
        guard=SsrfGuard(resolver=lambda *_: pytest.fail("no hop in these tests is resolved")),
        builder=ExecutionBuilder(
            adapter=AdapterName.CAMOUFOX,
            adapter_version="test",
            profile="stub",
            requested_url=TARGET,
            started_at=datetime(2026, 12, 6, tzinfo=UTC),
            started=0.0,
        ),
        rate_limiter=None,
        allowed_hosts=frozenset({"approved.example"}),
        target=TARGET,
        max_redirects=5,
        timeout_ms=5000,
        user_agent=user_agent,
    )


async def test_the_leash_sends_our_user_agent_when_the_browser_built_another() -> None:
    route = CamoufoxLikeRoute()
    await leash(OURS).handle(route)  # type: ignore[arg-type]

    (sent,) = route.fetches
    assert sent["headers"]["user-agent"] == OURS
    assert "Firefox/" not in sent["headers"]["user-agent"]
    assert sent["headers"]["accept"] == "*/*"
    assert sent["max_redirects"] == 0  # the hop loop is unchanged
    assert route.fulfilled


async def test_a_leash_with_no_user_agent_cannot_be_built_so_nothing_is_sent() -> None:
    route = CamoufoxLikeRoute()
    with pytest.raises(ConfigurationError):
        await leash("").handle(route)  # type: ignore[arg-type]
    assert route.fetches == []


async def test_a_subresource_is_still_aborted_and_never_fetched() -> None:
    route = CamoufoxLikeRoute(url="https://approved.example/favicon.ico")
    await leash(OURS).handle(route)  # type: ignore[arg-type]
    assert route.aborted
    assert route.fetches == []
