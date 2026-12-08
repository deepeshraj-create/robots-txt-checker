"""The scope claim, asserted at the network level.

Everything else in ``tests/nocrawl/`` proves the guard is *correct*: the policy
refuses the right URLs, and no crawling library is imported anywhere. Neither
proves the guard is *wired in*. A policy that is never consulted passes every
unit test in this directory.

So these tests run the real slice — the real container, the real adapter, a
real socket — against a server that serves thirteen pieces of bait: a homepage
with stylesheets, scripts, an image and links, product pages, a login page, a
sitemap, a favicon. All of them answer 200, deliberately: a bait that 404'd
would let a scope bug hide behind a failed request.

The assertion is the server's own request log. Not a mock, not a spy on our own
code — the list of paths a real HTTP server was actually asked for.
"""

from __future__ import annotations

import urllib.request
from collections.abc import Iterator

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.use_cases.analyse_origin import AnalysisOptions
from robots_intel.interfaces.composition import Container
from tests.fixtures.server import BAIT_PATHS, ROOT_MODES, FixtureServer

pytestmark = pytest.mark.nocrawl

MAX_REQUESTS_PER_ORIGIN = 6
"""One request plus at most five redirect hops (RFC 9309 section 2.3.1.2)."""

PROBE_PATHS = ("/", "/admin", "/products/42", "/login", "/sitemap.xml")
"""Paths the *analysis* is asked about, several of them bait.

Deliberate: a probe path is matched against the file's rules, which is
arithmetic. If asking about ``/login`` ever caused ``/login`` to be requested,
the request log here would say so.
"""


def server_in(mode: str | None = None, *, redirect_to: str | None = None) -> Iterator[FixtureServer]:
    with FixtureServer(root_mode=mode, root_redirect_to=redirect_to) as running:
        yield running


def options(container: Container) -> AnalysisOptions:
    return container.analysis_options(agents=("*", "Googlebot"), probe_paths=PROBE_PATHS)


def assert_only_robots_was_requested(server: FixtureServer) -> None:
    paths = server.log.paths
    assert server.log.bait_hits() == (), f"out of scope: {server.log.bait_hits()}"
    assert paths, "the server was never asked for anything, so this proves nothing"
    assert all(path.split("?", 1)[0] == "/robots.txt" for path in paths), paths
    assert len(paths) <= MAX_REQUESTS_PER_ORIGIN, paths


# --------------------------------------------------------------------------- #
# The bait is real
# --------------------------------------------------------------------------- #


def test_the_bait_answers_successfully_so_a_scope_bug_cannot_hide(
    fixture_server: FixtureServer,
) -> None:
    """Guards the guard: if the bait 404'd, every assertion below would be
    satisfied by a system that asked for all of it and got nothing."""
    for path in BAIT_PATHS:
        with urllib.request.urlopen(fixture_server.url(path), timeout=5) as response:  # noqa: S310
            assert response.status == 200, path
    assert len(fixture_server.log.bait_hits()) == len(BAIT_PATHS)
    fixture_server.log.clear()


# --------------------------------------------------------------------------- #
# Every outcome the fixture server can produce
# --------------------------------------------------------------------------- #


async def test_an_ordinary_origin_is_asked_for_exactly_one_url(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    plan = plan_origins([fixture_server.origin])
    await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
    assert fixture_server.log.paths == ("/robots.txt",)


@pytest.mark.parametrize("mode", [mode for mode in ROOT_MODES if mode != "slow"])
async def test_no_failure_mode_leads_to_a_second_kind_of_request(
    local_container: Container, mode: str
) -> None:
    """Every root mode: a 404, a 403, a challenge, a rate limit, an HTML soft
    404, a redirect to a homepage, to a sitemap, to loopback, to the cloud
    metadata address, a redirect loop, an oversize body, a gzipped body, a
    missing content type.

    ``slow`` is excluded only because it sleeps 1.5 seconds on purpose; it is
    covered on its own below.
    """
    for server in server_in(mode):
        plan = plan_origins([server.origin])
        await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
        assert_only_robots_was_requested(server)


@pytest.mark.slow
async def test_a_slow_origin_is_not_retried_against_a_different_url(
    local_container: Container,
) -> None:
    for server in server_in("slow"):
        plan = plan_origins([server.origin])
        await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
        assert_only_robots_was_requested(server)


async def test_a_redirect_to_a_homepage_never_fetches_the_homepage(
    local_container: Container,
) -> None:
    """The case this whole harness exists for: in scope going in, out of scope
    coming out. httpx would have followed it happily."""
    for server in server_in("redirect-homepage"):
        plan = plan_origins([server.origin])
        await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
        assert "/" not in server.log.paths
        assert server.log.bait_hits() == ()


async def test_a_redirect_to_a_sitemap_never_downloads_the_sitemap(
    local_container: Container,
) -> None:
    for server in server_in("redirect-sitemap"):
        plan = plan_origins([server.origin])
        await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
        assert "/sitemap.xml" not in server.log.paths


# --------------------------------------------------------------------------- #
# Across a redirect to another origin
# --------------------------------------------------------------------------- #


async def test_a_cross_origin_redirect_asks_each_origin_only_for_its_robots_txt(
    local_container: Container,
) -> None:
    """The second origin is a second server with its own bait and its own log,
    so a hop that landed anywhere but ``/robots.txt`` is visible there."""
    for target in server_in():
        for source in server_in(redirect_to=f"{target.origin}/robots.txt"):
            plan = plan_origins([source.origin])
            await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)

            assert source.log.paths == ("/robots.txt",)
            assert target.log.paths == ("/robots.txt",)
            assert source.log.bait_hits() == ()
            assert target.log.bait_hits() == ()


async def test_a_redirect_chain_cannot_be_used_to_reach_a_homepage_elsewhere(
    local_container: Container,
) -> None:
    for target in server_in("redirect-homepage"):
        for source in server_in(redirect_to=f"{target.origin}/robots.txt"):
            plan = plan_origins([source.origin])
            await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
            assert target.log.bait_hits() == ()
            assert "/" not in target.log.paths


# --------------------------------------------------------------------------- #
# A whole run, and the command line
# --------------------------------------------------------------------------- #


async def test_a_run_of_many_origins_makes_one_request_to_each(
    local_container: Container,
) -> None:
    """The orchestrator level. A per-adapter guarantee is not a per-run one."""
    for first in server_in():
        for second in server_in("challenge"):
            for third in server_in("redirect-homepage"):
                origins = [
                    first.origin,
                    f"{second.origin}/products/42?page=3",
                    f"{third.origin}/login",
                ]
                plan = plan_origins(origins)
                await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)

                for server in (first, second, third):
                    assert server.log.paths == ("/robots.txt",), server.origin
                    assert server.log.bait_hits() == ()


async def test_an_input_naming_a_bait_page_still_only_fetches_robots_txt(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    """An operator pasting product and login URLs is the ordinary case, not an
    attack. Each one must reduce to its origin's robots.txt and nothing else."""
    plan = plan_origins([fixture_server.url(path) for path in BAIT_PATHS])
    assert plan.origin_count == 1
    await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
    assert fixture_server.log.paths == ("/robots.txt",)


async def test_probing_a_bait_path_does_not_request_it(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    """``--path /login`` asks what the rules say about ``/login``. It is
    arithmetic on the file, and the request log proves it stayed arithmetic."""
    plan = plan_origins([fixture_server.origin])
    options_with_bait = local_container.analysis_options(
        agents=("*",),
        probe_paths=BAIT_PATHS,
    )
    result = await local_container.analyse_run()(plan, options_with_bait, retain_analyses=True)

    assert fixture_server.log.paths == ("/robots.txt",)
    agent = result.analyses[0].agents[0]
    assert len(agent.matches) == len(BAIT_PATHS)
    assert "/admin" in agent.blocked_paths
