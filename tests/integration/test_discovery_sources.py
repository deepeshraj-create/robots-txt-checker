"""Stage 7b: Certificate Transparency and the Common Crawl index, replayed from cassettes.

Every cassette in ``tests/cassettes/discovery/`` was recorded from the live
service on 2026-12-05 by ``tests/live/test_record_discovery_cassettes.py`` —
the successes *and* the 502/504 failures, which both services produced that
day. Nothing here reaches the network: ``CassetteTransport`` raises on any
request it does not hold. The few cases no live service could be made to
produce on demand (a 429, a redirect, an oversized answer) use
``httpx.MockTransport`` and say so.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.use_cases.analyse_origin import (
    AnalysisOptions,
    OriginAnalysis,
    interpret_execution,
)
from robots_intel.application.use_cases.discover_hosts import DiscoverHosts, DiscoveryOptions
from robots_intel.domain.errors import OutOfScopeUrlError
from robots_intel.domain.origins.models import Origin
from robots_intel.domain.status import DiscoverySource, DiscoveryStatus, ResourceKind
from robots_intel.infrastructure.discovery.client import (
    CC_ROBOTS_FILTER,
    EvidenceClient,
    check_evidence_request,
    is_domain_name,
)
from robots_intel.infrastructure.discovery.sources import (
    CertificateTransparencySource,
    CommonCrawlIndexSource,
)
from tests.conftest import FakeClock
from tests.fixtures.cassettes import CASSETTES, CassetteTransport
from tests.fixtures.sample_run import sample_execution

WWW = Origin("https", "www.example.com")
APEX = Origin("https", "example.com")
CT_OK = CASSETTES / "discovery" / "crt_sh_example_com.json"
CT_502 = CASSETTES / "discovery" / "crt_sh_502.json"
CC_OK = CASSETTES / "discovery" / "common_crawl_example_com.json"
CC_504 = CASSETTES / "discovery" / "common_crawl_504.json"


def client(transport: httpx.AsyncBaseTransport, clock: FakeClock | None = None) -> EvidenceClient:
    return EvidenceClient(clock=clock or FakeClock(), user_agent="TestBot/1.0", transport=transport)


# --------------------------------------------------------------------------- #
# the allow-list
# --------------------------------------------------------------------------- #

CC = "https://index.commoncrawl.org/CC-MAIN-2026-47-index"
CC_QUERY = f"url=example.com&matchType=domain&output=json&fl=url%2Cstatus&filter={CC_ROBOTS_FILTER}"


@pytest.mark.parametrize(
    "url",
    [
        "https://crt.sh/?q=%25.example.com&output=json&exclude=expired",
        "https://crt.sh/?q=%25.example.co.uk&output=json",
        "https://index.commoncrawl.org/collinfo.json",
        f"{CC}?{CC_QUERY}&limit=500",
    ],
)
def test_the_allowed_evidence_shapes(url: str) -> None:
    assert check_evidence_request(url) is None


@pytest.mark.parametrize(
    ("url", "why"),
    [
        ("http://crt.sh/?q=%25.example.com&output=json", "https only"),
        ("https://crt.sh/?id=123", "parameters other than"),
        ("https://crt.sh/?q=example.com&output=json", "not a subdomain search"),
        ("https://crt.sh/?q=%25.127.0.0.1&output=json", "not a subdomain search"),
        ("https://crt.sh/?q=%25.example.com&output=html", "parameters other than"),
        ("https://crt.sh/atom?q=%25.example.com&output=json", "not the search endpoint"),
        ("https://index.commoncrawl.org/CC-MAIN-2026-47/", "not a collection index"),
        (f"{CC}?url=example.com&matchType=domain&output=json&fl=url%2Cstatus", "robots.txt-only"),
        (f"{CC}?url=example.com&matchType=domain&output=json&fl=url&filter={CC_ROBOTS_FILTER}", "robots"),
        (f"{CC}?{CC_QUERY}&fl=filename", "robots.txt-only"),
        ("https://data.commoncrawl.org/crawl-data/x.warc.gz", "not an evidence source"),
        ("https://example.com/", "not an evidence source"),
        ("https://user:pw@crt.sh/?q=%25.example.com&output=json", "credentials"),
    ],
)
def test_anything_else_is_refused(url: str, why: str) -> None:
    reason = check_evidence_request(url)
    assert reason is not None
    assert why in reason


async def test_the_client_refuses_before_any_request() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    evidence = client(httpx.MockTransport(handler))
    with pytest.raises(OutOfScopeUrlError):
        await evidence.get("https://example.com/sitemap.xml")
    assert seen == []
    await evidence.aclose()


@pytest.mark.parametrize(
    ("value", "domain"),
    [
        ("example.com", True),
        ("a.example.co.uk", True),
        ("127.0.0.1", False),
        ("localhost", False),
        ("", False),
    ],
)
def test_is_domain_name(value: str, domain: bool) -> None:
    assert is_domain_name(value) is domain


# --------------------------------------------------------------------------- #
# Certificate Transparency, recorded
# --------------------------------------------------------------------------- #


async def test_ct_names_under_the_site_root_become_hosts() -> None:
    transport = CassetteTransport(CT_OK)
    evidence = client(transport)
    result = await CertificateTransparencySource(evidence).discover(WWW, limit=50)
    await evidence.aclose()

    raw = json.loads(json.loads(CT_OK.read_text(encoding="utf-8"))["interactions"][0]["response"]["body"])
    named = {
        n.strip().lower()
        for entry in raw
        for n in entry["name_value"].split("\n")
        if "*" not in n and n.strip().lower() != "www.example.com"
    }
    assert result.unavailable_reason is None
    # Certificates name more than hosts: the recorded answer carries an e-mail address and a
    # CA's descriptive name in name_value. Only real host names are kept.
    assert {"user@example.com", "as207960 test intermediate - example.com"} <= named
    assert {h.host for h in result.hosts} == {n for n in named if is_domain_name(n)} == {"example.com"}
    assert all(h.host.endswith("example.com") for h in result.hosts)
    assert all(h.source is DiscoverySource.CERTIFICATE_TRANSPARENCY for h in result.hosts)
    assert all(h.confidence == 0.7 for h in result.hosts)
    assert all(h.evidence.startswith("crt.sh certificate ") for h in result.hosts)
    assert transport.requests == ["https://crt.sh/?q=%25.example.com&output=json&exclude=expired"]


async def test_a_ct_gateway_error_is_unavailable_not_an_exception() -> None:
    evidence = client(CassetteTransport(CT_502))
    result = await CertificateTransparencySource(evidence).discover(WWW)
    await evidence.aclose()
    assert result.hosts == ()
    assert result.unavailable_reason == "crt.sh: HTTP 502"


async def test_ct_answers_are_cached() -> None:
    transport = CassetteTransport(CT_OK)
    clock = FakeClock()
    evidence = client(transport, clock)
    source = CertificateTransparencySource(evidence)
    await source.discover(WWW)
    await source.discover(APEX)  # same site root, same query
    assert len(transport.requests) == 1
    clock.advance(86_401)
    await source.discover(WWW)
    assert len(transport.requests) == 2
    await evidence.aclose()


async def test_ct_is_not_asked_about_an_ip_address() -> None:
    transport = CassetteTransport(CT_OK)
    evidence = client(transport)
    result = await CertificateTransparencySource(evidence).discover(Origin("http", "127.0.0.1", 8080))
    await evidence.aclose()
    assert transport.requests == []
    assert result.unavailable_reason is not None
    assert "not a domain name" in result.unavailable_reason


# --------------------------------------------------------------------------- #
# Common Crawl index, recorded
# --------------------------------------------------------------------------- #


async def test_cc_robots_captures_name_hosts() -> None:
    transport = CassetteTransport(CC_OK)
    evidence = client(transport)
    result = await CommonCrawlIndexSource(evidence, max_captures=50).discover(WWW)
    await evidence.aclose()
    assert result.unavailable_reason is None
    assert {h.host for h in result.hosts} == {"example.com"}
    (host,) = result.hosts
    assert host.confidence == 0.75
    assert host.evidence.startswith("Common Crawl CC-MAIN-2026-47: ")
    assert host.origin_hint is not None
    assert len(transport.requests) == 2
    assert transport.requests[0].endswith("/collinfo.json")
    assert "filter=" in transport.requests[1]


async def test_cc_no_captures_is_an_answer() -> None:
    evidence = client(CassetteTransport(CC_OK))
    result = await CommonCrawlIndexSource(evidence, max_captures=50).discover(
        Origin("https", "robots-intel-no-captures.example")
    )
    await evidence.aclose()
    assert result.unavailable_reason is None
    assert result.hosts == ()


async def test_a_cc_gateway_timeout_is_unavailable() -> None:
    evidence = client(CassetteTransport(CC_504))
    result = await CommonCrawlIndexSource(evidence, max_captures=50).discover(WWW)
    await evidence.aclose()
    assert result.unavailable_reason == "Common Crawl CC-MAIN-2026-47: HTTP 504"


async def test_cc_results_are_capped_deterministically() -> None:
    evidence = client(CassetteTransport(CT_OK))
    capped = await CertificateTransparencySource(evidence).discover(WWW, limit=1)
    await evidence.aclose()
    assert len(capped.hosts) <= 1
    assert capped.truncated


# --------------------------------------------------------------------------- #
# what no live service would produce on demand (constructed, MockTransport)
# --------------------------------------------------------------------------- #


class RecordingLimiter:
    def __init__(self) -> None:
        self.acquired: list[str] = []
        self.retry_after: list[tuple[str, float]] = []

    async def acquire(self, host: str) -> None:
        self.acquired.append(host)

    def note_retry_after(self, host: str, seconds: float) -> None:
        self.retry_after.append((host, seconds))


async def test_a_429_is_rate_limited_and_its_retry_after_goes_to_the_limiter() -> None:
    limiter = RecordingLimiter()
    evidence = EvidenceClient(
        clock=FakeClock(),
        rate_limiter=limiter,  # type: ignore[arg-type]
        transport=httpx.MockTransport(lambda _r: httpx.Response(429, headers={"retry-after": "30"})),
    )
    result = await CertificateTransparencySource(evidence).discover(WWW)
    await evidence.aclose()
    assert result.rate_limited
    assert limiter.acquired == ["crt.sh"]
    assert limiter.retry_after == [("crt.sh", 30.0)]


async def test_a_redirect_is_not_followed() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://elsewhere.example/"})

    evidence = client(httpx.MockTransport(handler))
    result = await CertificateTransparencySource(evidence).discover(WWW)
    await evidence.aclose()
    assert len(seen) == 1
    assert result.unavailable_reason == "crt.sh: HTTP 302"


async def test_an_oversized_answer_is_refused() -> None:
    evidence = EvidenceClient(
        clock=FakeClock(),
        max_bytes=10,
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=[{"name_value": "a.example.com"}])),
    )
    result = await CertificateTransparencySource(evidence).discover(WWW)
    await evidence.aclose()
    assert result.unavailable_reason is not None
    assert "larger than" in result.unavailable_reason


# --------------------------------------------------------------------------- #
# the use case, with both recorded sources
# --------------------------------------------------------------------------- #


def analysis_of_example_com() -> OriginAnalysis:
    resource = plan_origins(["https://example.com"]).resources[0]
    return interpret_execution(resource, sample_execution(with_redirect=False), AnalysisOptions())


class Both(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.ct = CassetteTransport(CT_OK)
        self.cc = CassetteTransport(CC_OK)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        target = self.ct if request.url.host == "crt.sh" else self.cc
        return await target.handle_async_request(request)


NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


async def test_sources_are_asked_only_when_switched_on() -> None:
    transport = Both()
    evidence = client(transport)
    discover = DiscoverHosts(
        (CertificateTransparencySource(evidence), CommonCrawlIndexSource(evidence, max_captures=50))
    )
    off = await discover(analysis_of_example_com(), DiscoveryOptions(enabled=True), now=NOW)
    assert transport.ct.requests == transport.cc.requests == []
    assert off.sources == ()

    on = await discover(
        analysis_of_example_com(),
        DiscoveryOptions(enabled=True, certificate_transparency=True, common_crawl_index=True),
        now=NOW,
    )
    await evidence.aclose()
    assert on.status is DiscoveryStatus.FOUND
    assert [r.source for r in on.sources] == [
        DiscoverySource.CERTIFICATE_TRANSPARENCY,
        DiscoverySource.COMMON_CRAWL_INDEX,
    ]
    # For the apex, the recorded certificates name only example.com itself and a wildcard, so
    # CT answers with no host; the Common Crawl robots.txt captures name www.example.com.
    assert [r.hosts for r in on.sources] == [0, 1]
    assert all(r.unavailable_reason is None for r in on.sources)
    assert [h.host for h in on.hosts if h.source is DiscoverySource.COMMON_CRAWL_INDEX] == ["www.example.com"]
    assert all(p.resource.kind is ResourceKind.ADDITIONAL for p in on.plan.planned)
    assert all(p.resource.url.endswith("/robots.txt") for p in on.plan.planned)


async def test_a_failing_source_makes_nothing_found_say_unavailable() -> None:
    evidence = client(CassetteTransport(CT_502))
    discover = DiscoverHosts((CertificateTransparencySource(evidence),))
    analysis = interpret_execution(
        plan_origins(["https://example.com"]).resources[0],
        sample_execution(with_redirect=False),
        AnalysisOptions(),
    )
    # The sample robots.txt names a sitemap on example.com itself, so no host comes from it.
    outcome = await discover(analysis, DiscoveryOptions(enabled=True, certificate_transparency=True), now=NOW)
    await evidence.aclose()
    assert outcome.hosts == ()
    assert outcome.status is DiscoveryStatus.SOURCE_UNAVAILABLE
    assert outcome.sources[0].unavailable_reason == "crt.sh: HTTP 502"
