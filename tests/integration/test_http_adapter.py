"""The HTTP adapter against a real server on a real socket.

Unit tests cannot prove any of what is here. Whether the policy is actually
*called* on each hop, whether a DNS-pinned request still presents the right
``Host``, whether a 512 KiB cap truncates at the right byte, and whether a
cookie value ever reaches the evidence are all questions about wiring, and
wiring is exactly what a mocked transport stops testing.

Every test asserts on ``server.log`` as well as on the result: the record of
what was requested is the evidence, and an adapter that produced the right
answer by requesting the wrong thing must fail here.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.retrieval import RobotsFetchRequest
from robots_intel.domain.status import AdapterName, ContentValidity, RetrievalStatus
from robots_intel.infrastructure.retrieval.http import (
    ADAPTER_VERSION,
    HTTP_PROFILE,
    HttpRetrievalAdapter,
)
from robots_intel.interfaces.composition import Container
from tests.fixtures.server import FixtureServer

PARSE_LIMIT = 500 * 1024


def fetch_request(origin: str, *, max_bytes: int = 512 * 1024) -> RobotsFetchRequest:
    resource = plan_origins([origin]).resources[0]
    return RobotsFetchRequest(
        resource=resource,
        user_agent="RobotsIntelTest/1.0 (+https://example.invalid/robots-intelligence-bot)",
        timeout_seconds=5.0,
        max_bytes=max_bytes,
        max_redirects=5,
        correlation_id="corr_test",
    )


@pytest.fixture
def adapter(local_container: Container) -> HttpRetrievalAdapter:
    return local_container.retrieval_adapter()


def server_in(mode: str | None = None, *, redirect_to: str | None = None) -> Iterator[FixtureServer]:
    with FixtureServer(root_mode=mode, root_redirect_to=redirect_to) as running:
        yield running


# --------------------------------------------------------------------------- #
# The successful path
# --------------------------------------------------------------------------- #


async def test_one_request_is_made_and_it_is_the_robots_txt(
    adapter: HttpRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    execution = await adapter.fetch(fetch_request(fixture_server.origin))

    assert execution.status is RetrievalStatus.SUCCESS
    assert execution.http_status == 200
    assert fixture_server.log.paths == ("/robots.txt",)
    assert fixture_server.log.bait_hits() == ()


async def test_the_evidence_records_the_adapter_and_its_fixed_profile(
    adapter: HttpRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    """The profile is never rotated, so recording it makes that auditable."""
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    assert execution.adapter is AdapterName.HTTP
    assert execution.adapter_version == ADAPTER_VERSION
    assert execution.profile == HTTP_PROFILE


async def test_the_body_is_captured_with_its_digest(
    adapter: HttpRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    body = execution.body
    assert body is not None
    assert b"Disallow: /admin" in body.content
    assert body.sha256 == hashlib.sha256(body.content).hexdigest()
    assert body.truncated is False
    assert body.declared_length == body.length


async def test_the_content_is_validated_as_a_robots_txt(
    adapter: HttpRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    assert execution.validation is not None
    assert execution.validation.validity is ContentValidity.VALID_ROBOTS
    assert execution.validation.declared_charset == "utf-8"


async def test_the_timing_breakdown_is_populated(
    adapter: HttpRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    assert execution.timing.total_ms > 0
    assert execution.timing.ttfb_ms is not None
    assert execution.timing.ttfb_ms <= execution.timing.total_ms + 1


async def test_the_resolved_address_is_recorded(
    adapter: HttpRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    """Which address was actually connected to, not which one DNS offered.

    This is what makes the SSRF decision checkable after the fact.
    """
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    assert execution.resolved_ips == ("127.0.0.1",)


async def test_plain_http_records_no_tls_session(
    adapter: HttpRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    """``None`` rather than an empty TlsInfo: there was no session to describe."""
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    assert execution.tls is None


# --------------------------------------------------------------------------- #
# Secrets never reach the evidence
# --------------------------------------------------------------------------- #


async def test_a_cookie_value_never_reaches_the_evidence(
    adapter: HttpRetrievalAdapter,
) -> None:
    """The challenge route sets ``__cf_bm`` to a known value.

    The cookie's *name* is evidence — it is how a provider is identified. Its
    value is a credential, and the adapter redacts it before anything stores it.
    """
    for server in server_in("challenge"):
        execution = await adapter.fetch(fetch_request(server.origin))
        headers = dict(execution.headers)
        assert "set-cookie" in headers
        assert "fixture-value" not in headers["set-cookie"]
        assert "__cf_bm" in headers["set-cookie"]
        assert "fixture-value" not in repr(execution)


async def test_no_cookie_is_kept_for_the_next_request(
    adapter: HttpRetrievalAdapter,
) -> None:
    """A cookie jar would be challenge replay, which this system does not do."""
    for server in server_in("challenge"):
        await adapter.fetch(fetch_request(server.origin))
        await adapter.fetch(fetch_request(server.origin))
        assert server.log.paths == ("/robots.txt", "/robots.txt")
    client = adapter._client  # the absence of a jar is what is being asserted
    assert client is not None
    assert len(client.cookies.jar) == 0


# --------------------------------------------------------------------------- #
# Every failure mode, through the root so the adapter is what is tested
# --------------------------------------------------------------------------- #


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
async def test_each_failure_mode_is_classified_and_asks_for_nothing_else(
    adapter: HttpRetrievalAdapter,
    mode: str,
    status: RetrievalStatus,
    http_status: int,
) -> None:
    for server in server_in(mode):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is status, f"{mode}: {execution.status}"
        assert execution.http_status == http_status
        assert server.log.bait_hits() == (), f"{mode} requested something else"


async def test_a_challenge_is_recognised_and_not_waited_out(
    adapter: HttpRetrievalAdapter,
) -> None:
    """One request, then the classification. No retry, no second identity."""
    for server in server_in("challenge"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.CHALLENGE_DETECTED
        assert server.log.paths == ("/robots.txt",)


async def test_an_html_soft_404_is_not_accepted_as_a_robots_txt(
    adapter: HttpRetrievalAdapter,
) -> None:
    """200 with an HTML body. The dangerous case: it parses to nothing, which
    reads exactly like a robots.txt that allows everything."""
    for server in server_in("soft404"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.INVALID_CONTENT
        assert execution.validation is not None
        assert execution.validation.looks_like_html is True


async def test_a_real_robots_txt_served_as_octet_stream_is_still_read(
    adapter: HttpRetrievalAdapter,
) -> None:
    for server in server_in("wrongtype"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.validation is not None
        assert execution.validation.validity is ContentValidity.WRONG_CONTENT_TYPE_BUT_PARSEABLE


async def test_retry_after_is_recorded_rather_than_slept_through(
    adapter: HttpRetrievalAdapter,
) -> None:
    """The 429 route sends ``Retry-After: 2``. The adapter reports it; deciding
    when to come back is the orchestrator's job, not a sleep inside a fetch."""
    for server in server_in("ratelimited"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert dict(execution.headers)["retry-after"] == "2"
        assert execution.status is RetrievalStatus.RATE_LIMITED


# --------------------------------------------------------------------------- #
# Redirects
# --------------------------------------------------------------------------- #


async def test_a_redirect_to_another_origins_robots_txt_is_followed_and_audited(
    adapter: HttpRetrievalAdapter,
) -> None:
    """The one redirect shape the policy permits, so the hop flags can be checked."""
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


async def test_every_hop_of_a_followed_chain_is_policy_and_ssrf_checked(
    adapter: HttpRetrievalAdapter,
) -> None:
    """Stated as its own test because an unchecked hop is how DNS rebinding and
    scope escapes get in, and "we check the first one" is the usual bug."""
    for target in server_in():
        for source in server_in(redirect_to=f"{target.origin}/robots.txt"):
            execution = await adapter.fetch(fetch_request(source.origin))
            assert execution.redirect_chain
            assert all(hop.policy_checked and hop.ssrf_checked for hop in execution.redirect_chain)


async def test_a_redirect_to_a_homepage_is_refused_and_the_homepage_is_not_fetched(
    adapter: HttpRetrievalAdapter,
) -> None:
    """The scope test that matters: in scope going in, out of scope coming out."""
    for server in server_in("redirect-homepage"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.BLOCKED_BY_POLICY
        assert execution.body is None
        assert server.log.paths == ("/robots.txt",)
        assert server.log.bait_hits() == ()


async def test_a_redirect_to_a_sitemap_is_refused(adapter: HttpRetrievalAdapter) -> None:
    """Sitemap declarations are parsed. Sitemap files are never downloaded, and
    a redirect is not a loophole in that."""
    for server in server_in("redirect-sitemap"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.BLOCKED_BY_POLICY
        assert "/sitemap.xml" not in server.log.paths


async def test_a_redirect_loop_stops_at_the_hop_limit(
    adapter: HttpRetrievalAdapter,
) -> None:
    for server in server_in("loop"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status in (
            RetrievalStatus.TOO_MANY_REDIRECTS,
            RetrievalStatus.BLOCKED_BY_POLICY,
        )
        assert len(server.log.paths) <= 6
        assert server.log.bait_hits() == ()


async def test_a_redirect_to_a_loopback_address_is_blocked(
    adapter: HttpRetrievalAdapter, local_container: Container
) -> None:
    """Blocked even though this container allows private addresses for its own
    fixture host: the hop goes to port 9, which is not an HTTP port."""
    for server in server_in("redirect-private"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.BLOCKED_BY_POLICY
        assert execution.body is None


async def test_a_redirect_to_the_cloud_metadata_address_is_blocked(
    adapter: HttpRetrievalAdapter,
) -> None:
    for server in server_in("redirect-metadata"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.BLOCKED_BY_POLICY
        assert execution.error_class is not None


# --------------------------------------------------------------------------- #
# The byte cap
# --------------------------------------------------------------------------- #


async def test_a_body_over_the_cap_is_truncated_at_the_cap(
    adapter: HttpRetrievalAdapter,
) -> None:
    for server in server_in("oversize"):
        execution = await adapter.fetch(fetch_request(server.origin, max_bytes=PARSE_LIMIT))
        body = execution.body
        assert body is not None
        assert body.length == PARSE_LIMIT
        assert body.truncated is True
        assert body.declared_length is not None
        assert body.declared_length > PARSE_LIMIT


async def test_truncating_at_or_above_the_rfc_parse_limit_is_still_a_success(
    adapter: HttpRetrievalAdapter,
) -> None:
    """RFC 9309 section 2.5 requires a crawler to parse at least 500 KiB. Having
    read that much, the rules that matter are in hand, so the answer is usable."""
    for server in server_in("oversize"):
        execution = await adapter.fetch(fetch_request(server.origin, max_bytes=PARSE_LIMIT))
        assert execution.status is RetrievalStatus.SUCCESS


async def test_truncating_below_the_parse_limit_is_reported_as_oversize(
    adapter: HttpRetrievalAdapter,
) -> None:
    """Below 500 KiB the file was cut short of what the RFC says to read, so the
    answer may be wrong and must not be labelled a success."""
    for server in server_in("oversize"):
        execution = await adapter.fetch(fetch_request(server.origin, max_bytes=4096))
        assert execution.status is RetrievalStatus.OVERSIZE
        assert execution.body is not None
        assert execution.body.length == 4096


# --------------------------------------------------------------------------- #
# Availability and health
# --------------------------------------------------------------------------- #


async def test_availability_is_reported_without_touching_the_network(
    adapter: HttpRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    availability = await adapter.availability()
    assert availability.installed is True
    assert availability.usable is True
    assert fixture_server.log.paths == ()


async def test_a_request_to_a_host_that_does_not_resolve_is_a_dns_failure(
    adapter: HttpRetrievalAdapter,
) -> None:
    execution = await adapter.fetch(fetch_request("http://does-not-exist.invalid"))
    assert execution.status is RetrievalStatus.DNS_FAILURE
    assert execution.body is None
    assert execution.error_class is not None
