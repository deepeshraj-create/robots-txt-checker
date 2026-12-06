"""The Playwright adapter against a real server, in a real browser.

Marked ``browser``, so it is deselected by default and never runs in the
default CI job. What it has to prove that no other suite can:

* a browser that fetches **one** thing. Chromium asks for a favicon for a
  text/plain document without being told to, so the interception is not a
  precaution here, it is load-bearing — and ``aborted_requests`` has to show
  what was stopped rather than hiding it;
* a challenge page whose own scripts are aborted, classified as a challenge
  and not retried. This is the rung where "we do not solve challenges" either
  holds or quietly stops holding;
* redirect hops approved one at a time by the policy, even though the browser
  would follow them by itself.

CF-30: a throwaway context per visit, no cookie kept and offered back, no
cookie value in the evidence, and no stealth plugin anywhere in the tree
(``tests/nocrawl/test_tree_contains_no_crawler.py`` asserts the last).
"""

from __future__ import annotations

import builtins
from collections.abc import AsyncIterator, Iterator

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.retrieval import RobotsFetchRequest
from robots_intel.domain.status import AdapterName, ContentValidity, RetrievalStatus
from robots_intel.infrastructure.retrieval.browser import (
    ADAPTER_VERSION,
    BrowserRetrievalAdapter,
    ChromiumEngine,
    playwright_availability,
)
from robots_intel.interfaces.composition import Container
from tests.fixtures.server import FixtureServer

pytest.importorskip("playwright", reason="the 'browser' extra is not installed")

pytestmark = pytest.mark.browser

PARSE_LIMIT = 500 * 1024
TEST_UA = "RobotsIntelTest/1.0 (+https://example.invalid/robots-intelligence-bot)"


def fetch_request(origin: str, *, max_bytes: int = 512 * 1024) -> RobotsFetchRequest:
    resource = plan_origins([origin]).resources[0]
    return RobotsFetchRequest(
        resource=resource,
        user_agent=TEST_UA,
        timeout_seconds=20.0,
        max_bytes=max_bytes,
        max_redirects=5,
        correlation_id="corr_browser",
    )


@pytest.fixture
async def adapter(local_container: Container) -> AsyncIterator[BrowserRetrievalAdapter]:
    """One browser for the whole test, closed at the end.

    A launch costs about a second, which is why the adapter keeps one browser
    and takes a fresh context per fetch — the context is what holds cookies, so
    per-fetch contexts are both the cheap choice and the one that makes reuse
    impossible.
    """
    built = BrowserRetrievalAdapter(
        policy_factory=local_container.retrieval_policy,
        ssrf_factory=local_container.ssrf_guard,
        clock=local_container.clock,
        rate_limiter=local_container.rate_limiter,
        engine=ChromiumEngine(),
    )
    try:
        yield built
    finally:
        await built.aclose()


def server_in(mode: str | None = None, *, redirect_to: str | None = None) -> Iterator[FixtureServer]:
    with FixtureServer(root_mode=mode, root_redirect_to=redirect_to) as running:
        yield running


# --------------------------------------------------------------------------- #
# One request, and the rest aborted
# --------------------------------------------------------------------------- #


async def test_the_browser_requests_the_robots_txt_and_nothing_else(
    adapter: BrowserRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    execution = await adapter.fetch(fetch_request(fixture_server.origin))

    assert execution.status is RetrievalStatus.SUCCESS
    assert execution.http_status == 200
    assert fixture_server.log.bait_hits() == ()
    assert fixture_server.log.paths == ("/robots.txt",)


async def test_a_plain_text_robots_txt_makes_the_page_want_nothing(
    adapter: BrowserRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    """Measured, not assumed: Chromium's plain-text viewer asks for nothing.

    Not even a favicon, which is why the aborting is proved on an HTML body
    instead. Asserted here so that if a future Chromium starts asking for
    something, this fails rather than the claim quietly becoming false.
    """
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    assert execution.aborted_requests == ()


async def test_what_the_page_would_have_fetched_is_recorded(
    adapter: BrowserRetrievalAdapter,
) -> None:
    """The soft-404 body is a homepage, with a stylesheet, a script and an image.

    Those are what a crawl would start from, and they are the proof the
    interception is load-bearing: each one appears in ``aborted_requests`` and
    none of them reaches the server, which serves them successfully on purpose.
    """
    for server in server_in("soft404"):
        execution = await adapter.fetch(fetch_request(server.origin))

        wanted = execution.aborted_requests
        assert any(url.endswith("/assets/app.css") for url in wanted), wanted
        assert any(url.endswith("/assets/app.js") for url in wanted), wanted
        assert any(url.endswith("/assets/hero.png") for url in wanted), wanted
        assert server.log.bait_hits() == ()
        assert server.log.paths == ("/robots.txt",)


async def test_the_evidence_records_the_adapter_and_its_fixed_profile(
    adapter: BrowserRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    assert execution.adapter is AdapterName.PLAYWRIGHT
    assert execution.adapter_version == ADAPTER_VERSION
    assert execution.profile == "playwright-chromium-headless"


async def test_the_user_agent_on_the_wire_is_ours(
    adapter: BrowserRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    """A browser's default User-Agent is a browser's. Ours replaces it, so a
    server that wants to refuse this bot by name still can."""
    await adapter.fetch(fetch_request(fixture_server.origin))

    sent = fixture_server.log.entries[0].headers
    assert sent["user-agent"] == TEST_UA
    assert "Chrome/" not in sent["user-agent"]


async def test_every_redirect_hop_carries_our_user_agent(adapter: BrowserRetrievalAdapter) -> None:
    """Open issue 35: the leash sends each hop's headers itself, so each hop carries ours."""
    for target in server_in():
        for source in server_in(redirect_to=f"{target.origin}/robots.txt"):
            execution = await adapter.fetch(fetch_request(source.origin))

            assert execution.status is RetrievalStatus.REDIRECTED_SUCCESS
            sent = [entry.headers["user-agent"] for entry in (*source.log.entries, *target.log.entries)]
            assert sent == [TEST_UA, TEST_UA]


async def test_the_body_and_its_validation_match_the_other_rungs(
    adapter: BrowserRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    body = execution.body
    assert body is not None
    assert b"Disallow: /admin" in body.content
    assert execution.validation is not None
    assert execution.validation.validity is ContentValidity.VALID_ROBOTS


async def test_the_approved_address_is_recorded_though_it_is_not_a_pin(
    adapter: BrowserRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    """What the guard approved, not what Chromium connected to.

    Chromium resolves names itself and Playwright exposes no per-request pin,
    so for this rung the approval is pre-flight only and there is no peer
    address to check it against (docs/LIMITATIONS.md). Recording the approval
    is still what makes the decision auditable.
    """
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    assert execution.resolved_ips == ("127.0.0.1",)
    assert execution.tls is None


async def test_no_cookie_is_offered_back_on_the_next_fetch(
    adapter: BrowserRetrievalAdapter,
) -> None:
    """The challenge route sets ``__cf_bm``. A fresh context per fetch is what
    makes replaying it impossible rather than merely unintended."""
    for server in server_in("challenge"):
        await adapter.fetch(fetch_request(server.origin))
        await adapter.fetch(fetch_request(server.origin))

        robots = [entry for entry in server.log.entries if entry.path == "/robots.txt"]
        assert len(robots) == 2
        assert "cookie" not in robots[1].headers


async def test_a_redirect_the_browser_would_have_followed_is_ours_to_decide(
    adapter: BrowserRetrievalAdapter,
) -> None:
    """The measurement that shaped this adapter, kept as a test.

    ``route.continue_()`` hands the request to Chromium's network stack, which
    follows redirects without calling the route handler — and with that
    implementation this origin's 302 to ``/`` was served. The hop loop in the
    handler is what stops it, so this asserts on the server's log and not only
    on the status.
    """
    for server in server_in("redirect-homepage"):
        execution = await adapter.fetch(fetch_request(server.origin))

        assert execution.status is RetrievalStatus.BLOCKED_BY_POLICY
        assert server.log.paths == ("/robots.txt",)
        assert "/" not in server.log.paths


async def test_a_cookie_value_never_reaches_the_evidence(
    adapter: BrowserRetrievalAdapter,
) -> None:
    for server in server_in("challenge"):
        execution = await adapter.fetch(fetch_request(server.origin))
        headers = dict(execution.headers)
        assert "__cf_bm" in headers["set-cookie"]
        assert "fixture-value" not in headers["set-cookie"]
        assert "fixture-value" not in repr(execution)


# --------------------------------------------------------------------------- #
# The challenge, which is the reason this rung exists and the line it holds
# --------------------------------------------------------------------------- #


async def test_a_challenge_is_classified_and_its_own_scripts_are_aborted(
    adapter: BrowserRetrievalAdapter,
) -> None:
    """Running the page is how the classification gets made. It is not how the
    challenge gets solved: the page's scripts are aborted like everything
    else, so this stops at ``CHALLENGE_DETECTED``."""
    for server in server_in("challenge"):
        execution = await adapter.fetch(fetch_request(server.origin))

        assert execution.status is RetrievalStatus.CHALLENGE_DETECTED
        assert execution.error_detail is not None
        assert server.log.paths == ("/robots.txt",)
        assert server.log.bait_hits() == ()


@pytest.mark.parametrize(
    ("mode", "status", "http_status"),
    [
        ("missing", RetrievalStatus.NOT_FOUND, 404),
        ("forbidden", RetrievalStatus.ACCESS_DENIED, 403),
        ("error", RetrievalStatus.SERVER_ERROR, 500),
        ("ratelimited", RetrievalStatus.RATE_LIMITED, 429),
        ("challenge", RetrievalStatus.CHALLENGE_DETECTED, 403),
        ("soft404", RetrievalStatus.INVALID_CONTENT, 200),
        ("wrongtype", RetrievalStatus.SUCCESS, 200),
        ("notype", RetrievalStatus.SUCCESS, 200),
    ],
)
async def test_each_failure_mode_is_classified_identically_to_the_http_rung(
    adapter: BrowserRetrievalAdapter,
    mode: str,
    status: RetrievalStatus,
    http_status: int,
) -> None:
    """Which adapter fetched it must not change the answer."""
    for server in server_in(mode):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is status, f"{mode}: {execution.status}"
        assert execution.http_status == http_status
        assert server.log.bait_hits() == (), f"{mode} requested something else"


async def test_an_html_soft_404_is_not_accepted_as_a_robots_txt(
    adapter: BrowserRetrievalAdapter,
) -> None:
    """The browser renders it, which is exactly the trap: a rendered "not
    found" page parses to a robots.txt with no rules at all."""
    for server in server_in("soft404"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.INVALID_CONTENT
        assert execution.validation is not None
        assert execution.validation.looks_like_html is True


# --------------------------------------------------------------------------- #
# Redirects, which the browser would follow on its own
# --------------------------------------------------------------------------- #


async def test_a_redirect_to_another_origins_robots_txt_is_followed_and_audited(
    adapter: BrowserRetrievalAdapter,
) -> None:
    for target in server_in():
        for source in server_in(redirect_to=f"{target.origin}/robots.txt"):
            execution = await adapter.fetch(fetch_request(source.origin))

            assert execution.status is RetrievalStatus.REDIRECTED_SUCCESS
            assert execution.final_url == f"{target.origin}/robots.txt"
            assert len(execution.redirect_chain) == 1
            hop = execution.redirect_chain[0]
            assert hop.status == 301
            assert hop.policy_checked is True
            assert hop.ssrf_checked is True
            assert hop.resolved_ip == "127.0.0.1"
            assert source.log.paths == ("/robots.txt",)
            assert target.log.paths == ("/robots.txt",)


async def test_a_redirect_to_a_homepage_is_refused_and_the_homepage_is_not_fetched(
    adapter: BrowserRetrievalAdapter,
) -> None:
    """The hop is aborted in the route handler, so Chromium never requests it.

    A browser follows redirects by itself; this asserts the policy is still
    the thing that decides.
    """
    for server in server_in("redirect-homepage"):
        execution = await adapter.fetch(fetch_request(server.origin))

        assert execution.status is RetrievalStatus.BLOCKED_BY_POLICY
        assert execution.body is None
        assert server.log.bait_hits() == ()
        assert server.log.paths == ("/robots.txt",)


async def test_a_redirect_to_a_sitemap_is_refused(
    adapter: BrowserRetrievalAdapter,
) -> None:
    for server in server_in("redirect-sitemap"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.BLOCKED_BY_POLICY
        assert "/sitemap.xml" not in server.log.paths


async def test_a_redirect_loop_stops_at_the_hop_limit(
    adapter: BrowserRetrievalAdapter,
) -> None:
    for server in server_in("loop"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status in (
            RetrievalStatus.TOO_MANY_REDIRECTS,
            RetrievalStatus.BLOCKED_BY_POLICY,
        )
        assert len(server.log.paths) <= 6
        assert server.log.bait_hits() == ()


async def test_a_redirect_to_the_cloud_metadata_address_is_blocked(
    adapter: BrowserRetrievalAdapter,
) -> None:
    for server in server_in("redirect-metadata"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.BLOCKED_BY_POLICY
        assert execution.error_class is not None


# --------------------------------------------------------------------------- #
# The byte cap, which this rung can only apply after the fact
# --------------------------------------------------------------------------- #


async def test_an_oversize_body_is_truncated_for_storage(
    adapter: BrowserRetrievalAdapter,
) -> None:
    """``Response.body()`` hands over the whole body, so the cap bounds what is
    stored and parsed, not what was transferred (docs/LIMITATIONS.md)."""
    for server in server_in("oversize"):
        execution = await adapter.fetch(fetch_request(server.origin, max_bytes=PARSE_LIMIT))
        body = execution.body
        assert body is not None
        assert body.length == PARSE_LIMIT
        assert body.truncated is True
        assert execution.status is RetrievalStatus.SUCCESS


async def test_truncating_below_the_parse_limit_is_reported_as_oversize(
    adapter: BrowserRetrievalAdapter,
) -> None:
    for server in server_in("oversize"):
        execution = await adapter.fetch(fetch_request(server.origin, max_bytes=4096))
        assert execution.status is RetrievalStatus.OVERSIZE
        assert execution.body is not None
        assert execution.body.length == 4096


# --------------------------------------------------------------------------- #
# Availability and health
# --------------------------------------------------------------------------- #


async def test_availability_finds_the_browser_without_launching_it(
    adapter: BrowserRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    availability = await adapter.availability()
    assert availability.installed is True
    assert availability.browser_present is True
    assert availability.browser_path is not None
    assert availability.usable is True
    assert fixture_server.log.paths == ()


async def test_availability_names_the_extra_when_playwright_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_import = builtins.__import__

    def refuse(name: str, *args: object, **kwargs: object) -> object:
        if name.startswith("playwright"):
            msg = "No module named 'playwright'"
            raise ImportError(msg)
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", refuse)

    availability = await playwright_availability()
    assert availability.installed is False
    assert availability.usable is False
    assert availability.install_hint is not None
    assert "playwright install" in availability.install_hint


async def test_availability_reports_a_missing_browser_binary_as_unusable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Installed library, absent browser: the two failures have different
    fixes, so they are not collapsed into one flag."""
    availability = await playwright_availability(browser="firefox")
    if availability.browser_present:  # pragma: no cover - a fuller install than this host
        pytest.skip("firefox is installed here, so its absence cannot be observed")
    assert availability.installed is True
    assert availability.usable is False
    assert availability.reason is not None


async def test_health_launches_the_browser_and_fetches_from_the_fixture_only(
    adapter: BrowserRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    health = await adapter.health(fixture_server.origin)
    assert health.healthy is True
    assert health.adapter is AdapterName.PLAYWRIGHT
    assert health.detail is not None
    assert "launched" in health.detail
    assert fixture_server.log.paths[0] == "/robots.txt"


async def test_a_host_that_does_not_resolve_is_a_dns_failure(
    adapter: BrowserRetrievalAdapter,
) -> None:
    execution = await adapter.fetch(fetch_request("http://does-not-exist.invalid"))
    assert execution.status is RetrievalStatus.DNS_FAILURE
    assert execution.body is None
