"""The curl_cffi adapter against a real server on a real socket.

This rung exists for *reach* — a second TLS stack for origins that reject
Python's — so the tests that matter are the ones proving it behaves like the
HTTP rung rather than like curl_cffi's marketing. Three in particular:

* the User-Agent on the wire is ours, not the impersonation profile's Chrome
  one, which is the whole of the "honest identification" claim;
* ``CURLOPT_RESOLVE`` really pins, and ``CURLINFO_PRIMARY_IP`` says so, so the
  SSRF decision is checkable after the fact rather than merely intended;
* no cookie survives a request, because a kept cookie is challenge replay.

Every test asserts on ``server.log`` too: an adapter that produced the right
answer by requesting the wrong thing must fail here.
"""

from __future__ import annotations

import builtins
import hashlib
import time
from collections.abc import Iterator
from dataclasses import dataclass

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.retrieval import RobotsFetchRequest
from robots_intel.domain.errors import SsrfBlockedError
from robots_intel.domain.status import (
    AdapterName,
    ContentValidity,
    RetrievalStatus,
    may_escalate,
)
from robots_intel.infrastructure.retrieval.curl import (
    ADAPTER_VERSION,
    CurlCffiRetrievalAdapter,
    curl_cffi_availability,
)
from robots_intel.interfaces.composition import Container
from tests.fixtures.server import FixtureServer

pytest.importorskip("curl_cffi", reason="the 'curl' extra is not installed")

PARSE_LIMIT = 500 * 1024
TEST_UA = "RobotsIntelTest/1.0 (+https://example.invalid/robots-intelligence-bot)"


def fetch_request(
    origin: str, *, max_bytes: int = 512 * 1024, timeout_seconds: float = 5.0
) -> RobotsFetchRequest:
    resource = plan_origins([origin]).resources[0]
    return RobotsFetchRequest(
        resource=resource,
        user_agent=TEST_UA,
        timeout_seconds=timeout_seconds,
        max_bytes=max_bytes,
        max_redirects=5,
        correlation_id="corr_curl",
    )


@pytest.fixture
def adapter(local_container: Container) -> CurlCffiRetrievalAdapter:
    """Built from the container's own policy and guard factories.

    Not from the container's ``retrieval_adapter()``, which is the HTTP rung;
    the factories are what the ladder will hand every adapter, so passing them
    here keeps this test on the same wiring the orchestrator will use.
    """
    return CurlCffiRetrievalAdapter(
        policy_factory=local_container.retrieval_policy,
        ssrf_factory=local_container.ssrf_guard,
        clock=local_container.clock,
        rate_limiter=local_container.rate_limiter,
    )


def server_in(mode: str | None = None, *, redirect_to: str | None = None) -> Iterator[FixtureServer]:
    with FixtureServer(root_mode=mode, root_redirect_to=redirect_to) as running:
        yield running


# --------------------------------------------------------------------------- #
# The successful path
# --------------------------------------------------------------------------- #


async def test_one_request_is_made_and_it_is_the_robots_txt(
    adapter: CurlCffiRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    execution = await adapter.fetch(fetch_request(fixture_server.origin))

    assert execution.status is RetrievalStatus.SUCCESS
    assert execution.http_status == 200
    assert fixture_server.log.paths == ("/robots.txt",)
    assert fixture_server.log.bait_hits() == ()


async def test_the_evidence_records_the_adapter_and_its_fixed_profile(
    adapter: CurlCffiRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    """The profile names the impersonation target, so an audit can see which
    one was used without reading the configuration that was live that day."""
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    assert execution.adapter is AdapterName.CURL_CFFI
    assert execution.adapter_version == ADAPTER_VERSION
    assert execution.profile == f"curl_cffi-{adapter.impersonate}"


async def test_the_user_agent_on_the_wire_is_ours_and_not_the_profiles(
    adapter: CurlCffiRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    """The one test that distinguishes this adapter from a disguise.

    ``impersonate="chrome124"`` would otherwise send Chrome's User-Agent. The
    adapter puts ours back on top, so the server sees who is asking and can
    refuse us by name.
    """
    await adapter.fetch(fetch_request(fixture_server.origin))

    sent = fixture_server.log.entries[0].headers
    assert sent["user-agent"] == TEST_UA
    assert "Chrome/" not in sent["user-agent"]
    assert "Mozilla" not in sent["user-agent"]


async def test_the_body_is_captured_with_its_digest(
    adapter: CurlCffiRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    body = execution.body
    assert body is not None
    assert b"Disallow: /admin" in body.content
    assert body.sha256 == hashlib.sha256(body.content).hexdigest()
    assert body.truncated is False


async def test_the_content_is_validated_as_a_robots_txt(
    adapter: CurlCffiRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    assert execution.validation is not None
    assert execution.validation.validity is ContentValidity.VALID_ROBOTS
    assert execution.validation.declared_charset == "utf-8"


async def test_the_timing_breakdown_is_populated(
    adapter: CurlCffiRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    assert execution.timing.total_ms > 0
    assert execution.timing.ttfb_ms is not None
    assert execution.timing.ttfb_ms <= execution.timing.total_ms + 1


# --------------------------------------------------------------------------- #
# DNS pinning, which curl does differently from httpx
# --------------------------------------------------------------------------- #


async def test_the_address_curl_connected_to_is_recorded(
    adapter: CurlCffiRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    assert execution.resolved_ips == ("127.0.0.1",)


async def test_the_host_header_is_not_rewritten_by_the_pin(
    adapter: CurlCffiRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    """``CURLOPT_RESOLVE`` pins the connection and leaves the URL alone.

    The httpx rung has to rewrite the URL's host to the approved address and
    patch the ``Host`` header and the SNI back; this one does not, and the
    header the server received is the proof.
    """
    await adapter.fetch(fetch_request(fixture_server.origin))

    sent = fixture_server.log.entries[0].headers
    expected = fixture_server.origin.removeprefix("http://")
    assert sent["host"] == expected


async def test_the_pin_is_what_decides_where_curl_connects(
    adapter: CurlCffiRetrievalAdapter,
    fixture_server: FixtureServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Does ``CURLOPT_RESOLVE`` actually bind the connection, or is it a comment?

    The approval is faked to an address nothing is listening on while the URL
    still names the fixture server. If the option were silently dropped, curl
    would resolve the URL itself, reach the server and the request would
    succeed. It fails to connect and the server logs nothing, which is the pin
    doing its job.
    """
    monkeypatch.setattr(
        CurlCffiRetrievalAdapter,
        "_approve",
        staticmethod(lambda *_args, **_kwargs: ("127.0.0.2",)),
    )

    execution = await adapter.fetch(fetch_request(fixture_server.origin))

    assert execution.status is RetrievalStatus.CONNECTION_FAILURE
    assert execution.body is None
    assert fixture_server.log.paths == ()


async def test_a_peer_the_guard_never_approved_is_refused(
    adapter: CurlCffiRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    """The check that runs after the response, against a guard that approved
    somewhere else.

    Unreachable through ``fetch`` while the pin works, and that is the point:
    it is the backstop for the pin being ignored by some future libcurl, so it
    is exercised directly rather than left as an unproven claim.
    """
    guard = adapter.ssrf_factory()
    guard.check_literal("127.0.0.1", port=fixture_server.port)
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    response = _StubResponse(peer=b"203.0.113.9")

    with pytest.raises(SsrfBlockedError):
        adapter._verify_peer(guard, response, "127.0.0.1")  # type: ignore[arg-type]

    assert execution.status is RetrievalStatus.SUCCESS


@dataclass(frozen=True)
class _StubResponse:
    """Just enough of a curl_cffi ``Response`` for the peer check.

    A real mismatch cannot be produced over a working pin, so the address
    libcurl reports is the one thing substituted here.
    """

    peer: bytes

    @property
    def infos(self) -> dict[object, object]:
        from curl_cffi import CurlInfo  # noqa: PLC0415 - optional dependency

        return {CurlInfo.PRIMARY_IP: self.peer}


# --------------------------------------------------------------------------- #
# Secrets never reach the evidence, and no cookie is kept
# --------------------------------------------------------------------------- #


async def test_a_cookie_value_never_reaches_the_evidence(
    adapter: CurlCffiRetrievalAdapter,
) -> None:
    for server in server_in("challenge"):
        execution = await adapter.fetch(fetch_request(server.origin))
        headers = dict(execution.headers)
        assert "set-cookie" in headers
        assert "fixture-value" not in headers["set-cookie"]
        assert "__cf_bm" in headers["set-cookie"]
        assert "fixture-value" not in repr(execution)


async def test_no_cookie_is_offered_back_on_the_next_request(
    adapter: CurlCffiRetrievalAdapter,
) -> None:
    """A cookie jar would be challenge replay, which this system does not do.

    ``discard_cookies=True`` is asserted here on the wire rather than on the
    session's jar, because a session per hop would make an empty jar true for
    the wrong reason.
    """
    for server in server_in("challenge"):
        await adapter.fetch(fetch_request(server.origin))
        await adapter.fetch(fetch_request(server.origin))

        assert server.log.paths == ("/robots.txt", "/robots.txt")
        assert "cookie" not in server.log.entries[1].headers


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
async def test_each_failure_mode_is_classified_identically_to_the_http_rung(
    adapter: CurlCffiRetrievalAdapter,
    mode: str,
    status: RetrievalStatus,
    http_status: int,
) -> None:
    """The same table as ``test_http_adapter.py``, deliberately duplicated.

    The classifier is shared code, but "which adapter fetched it" must not
    change the answer, and a shared table in a helper would hide a divergence
    behind one failing parametrisation rather than naming the adapter.
    """
    for server in server_in(mode):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is status, f"{mode}: {execution.status}"
        assert execution.http_status == http_status
        assert server.log.bait_hits() == (), f"{mode} requested something else"


async def test_a_challenge_is_recognised_and_not_waited_out(
    adapter: CurlCffiRetrievalAdapter,
) -> None:
    """One request, then the classification. No retry, no second identity."""
    for server in server_in("challenge"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.CHALLENGE_DETECTED
        assert server.log.paths == ("/robots.txt",)


async def test_an_html_soft_404_is_not_accepted_as_a_robots_txt(
    adapter: CurlCffiRetrievalAdapter,
) -> None:
    for server in server_in("soft404"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.INVALID_CONTENT
        assert execution.validation is not None
        assert execution.validation.looks_like_html is True


async def test_retry_after_is_recorded_rather_than_slept_through(
    adapter: CurlCffiRetrievalAdapter,
) -> None:
    for server in server_in("ratelimited"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert dict(execution.headers)["retry-after"] == "2"
        assert execution.status is RetrievalStatus.RATE_LIMITED


# --------------------------------------------------------------------------- #
# Redirects
# --------------------------------------------------------------------------- #


async def test_a_redirect_to_another_origins_robots_txt_is_followed_and_audited(
    adapter: CurlCffiRetrievalAdapter,
) -> None:
    """Also the test that a session per hop is enough: the pin on the second
    hop names the second host, and the request succeeds."""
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
    adapter: CurlCffiRetrievalAdapter,
) -> None:
    """``allow_redirects=False`` and our own hop loop, so the policy sees every
    hop. Leaving curl to follow redirects itself would bypass it entirely."""
    for server in server_in("redirect-homepage"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.BLOCKED_BY_POLICY
        assert execution.body is None
        assert server.log.paths == ("/robots.txt",)
        assert server.log.bait_hits() == ()


async def test_a_redirect_to_a_sitemap_is_refused(adapter: CurlCffiRetrievalAdapter) -> None:
    for server in server_in("redirect-sitemap"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.BLOCKED_BY_POLICY
        assert "/sitemap.xml" not in server.log.paths


async def test_a_redirect_loop_stops_at_the_hop_limit(
    adapter: CurlCffiRetrievalAdapter,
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
    adapter: CurlCffiRetrievalAdapter,
) -> None:
    for server in server_in("redirect-metadata"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.BLOCKED_BY_POLICY
        assert execution.error_class is not None


# --------------------------------------------------------------------------- #
# The byte cap
# --------------------------------------------------------------------------- #


async def test_a_body_over_the_cap_is_truncated_at_the_cap(
    adapter: CurlCffiRetrievalAdapter,
) -> None:
    """Streamed and capped, not read whole: a 2 GB answer costs 500 KiB."""
    for server in server_in("oversize"):
        execution = await adapter.fetch(fetch_request(server.origin, max_bytes=PARSE_LIMIT))
        body = execution.body
        assert body is not None
        assert body.length == PARSE_LIMIT
        assert body.truncated is True


async def test_truncating_at_or_above_the_rfc_parse_limit_is_still_a_success(
    adapter: CurlCffiRetrievalAdapter,
) -> None:
    for server in server_in("oversize"):
        execution = await adapter.fetch(fetch_request(server.origin, max_bytes=PARSE_LIMIT))
        assert execution.status is RetrievalStatus.SUCCESS


async def test_truncating_below_the_parse_limit_is_reported_as_oversize(
    adapter: CurlCffiRetrievalAdapter,
) -> None:
    for server in server_in("oversize"):
        execution = await adapter.fetch(fetch_request(server.origin, max_bytes=4096))
        assert execution.status is RetrievalStatus.OVERSIZE
        assert execution.body is not None
        assert execution.body.length == 4096


# --------------------------------------------------------------------------- #
# Availability and health
# --------------------------------------------------------------------------- #


async def test_availability_is_reported_without_touching_the_network(
    adapter: CurlCffiRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    availability = await adapter.availability()
    assert availability.installed is True
    assert availability.usable is True
    assert availability.version is not None
    assert fixture_server.log.paths == ()


def test_availability_names_the_extra_when_curl_cffi_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A minimal install must still run the HTTP rung, so a missing optional
    dependency is a reported fact rather than an import-time crash."""
    real_import = builtins.__import__

    def refuse(name: str, *args: object, **kwargs: object) -> object:
        if name == "curl_cffi":
            msg = "No module named 'curl_cffi'"
            raise ImportError(msg)
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", refuse)

    availability = curl_cffi_availability()
    assert availability.installed is False
    assert availability.usable is False
    assert availability.install_hint is not None
    assert "--extra curl" in availability.install_hint


async def test_health_self_tests_against_the_fixture_server_only(
    adapter: CurlCffiRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    health = await adapter.health(fixture_server.origin)
    assert health.healthy is True
    assert health.adapter is AdapterName.CURL_CFFI
    assert health.latency_ms is not None
    assert fixture_server.log.paths == ("/robots.txt",)


async def test_health_without_a_fixture_server_runs_no_request(
    adapter: CurlCffiRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    """No default URL, so there is no real origin to accidentally probe."""
    health = await adapter.health()
    assert health.healthy is False
    assert health.detail is not None
    assert fixture_server.log.paths == ()


async def test_a_request_to_a_host_that_does_not_resolve_is_a_dns_failure(
    adapter: CurlCffiRetrievalAdapter,
) -> None:
    execution = await adapter.fetch(fetch_request("http://does-not-exist.invalid"))
    assert execution.status is RetrievalStatus.DNS_FAILURE
    assert execution.body is None
    assert execution.error_class is not None


# --------------------------------------------------------------------------- #
# The timeout, which curl does not enforce for us
# --------------------------------------------------------------------------- #


@pytest.mark.slow
async def test_the_configured_timeout_actually_bounds_a_slow_origin(
    adapter: CurlCffiRetrievalAdapter,
) -> None:
    """The regression test for a defect a Gate 5b demonstration exposed.

    ``session.request(..., timeout=0.5, stream=True)`` does not bound the
    transfer in curl_cffi 0.17.0. Measured against this same fixture, which
    sleeps 1.5 s before responding: with ``stream=False`` curl raised error 28
    after 0.52 s; with ``stream=True`` it returned 200 after 1.504 s. So the
    configured timeout was silently not enforced on this rung, and the ladder
    reported a clean escalation that was really curl ignoring the deadline.

    ``asyncio.timeout`` in ``_attempt`` is the fix, and this asserts both
    halves: the status is ``TIMEOUT``, and the attempt took closer to the
    deadline than to the server's sleep.
    """
    for server in server_in("slow"):
        started = time.perf_counter()
        execution = await adapter.fetch(fetch_request(server.origin, timeout_seconds=0.5))
        elapsed = time.perf_counter() - started

        assert execution.status is RetrievalStatus.TIMEOUT
        assert execution.body is None
        assert elapsed < 1.4, f"the deadline did not bind: {elapsed:.3f}s"


@pytest.mark.slow
async def test_a_timeout_does_not_stop_the_ladder(adapter: CurlCffiRetrievalAdapter) -> None:
    """A timeout is inconclusive, so it is one of the three statuses the ladder
    escalates past. Asserted here, next to the adapter that produces it,
    because the pair is what makes the escalation honest: the origin refused
    nothing."""
    for server in server_in("slow"):
        execution = await adapter.fetch(fetch_request(server.origin, timeout_seconds=0.5))
        assert may_escalate(execution.status) is True
