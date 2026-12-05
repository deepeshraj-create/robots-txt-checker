"""A finished run, built by hand, for tests about shape rather than behaviour.

Hand-built rather than fetched: the report tests are about the document's
shape, and a test that needed a server to check a field name would be slow and
would fail for the wrong reasons. The end-to-end tests cover the real path.

Everything here is a real domain object — a real :func:`parse_robots` result, a
real :class:`AdapterExecution` — so a field renamed in the domain breaks these
tests too, which is the point.
"""

from __future__ import annotations

from datetime import UTC, datetime

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.retrieval import (
    AdapterExecution,
    ContentValidation,
    RawBody,
    RedirectHop,
    TimingBreakdown,
    TlsInfo,
)
from robots_intel.application.use_cases.analyse_origin import (
    AnalysisOptions,
    OriginAnalysis,
    interpret_execution,
)
from robots_intel.application.use_cases.analyse_run import RunResult
from robots_intel.domain.robots.validation import classify_content
from robots_intel.domain.status import AdapterName, RetrievalStatus, RunState
from robots_intel.infrastructure.bots.catalogue import load_catalogue

ROBOTS_BYTES = b"""# a sample file
User-agent: *
Crawl-delay: 2
Disallow: /admin
Allow: /admin/public
Disallow: /*?sort=

User-agent: Googlebot
Disallow:

Sitemap: https://example.com/sitemap.xml
"""

STARTED = datetime(2026, 12, 5, 9, 0, 0, tzinfo=UTC)
FINISHED = datetime(2026, 12, 5, 9, 0, 1, tzinfo=UTC)
PROBE_PATHS = ("/", "/admin", "/admin/public", "/catalogue?sort=price")
AGENTS = ("*", "Googlebot")


def sample_execution(*, with_redirect: bool = True) -> AdapterExecution:
    """One attempt, with every optional part of the evidence populated.

    Every field filled on purpose: a report test is only worth something if the
    fixture exercises the branches that are ``None`` in the easy case.
    """
    classification = classify_content(ROBOTS_BYTES, "text/plain; charset=utf-8")
    hops = (
        RedirectHop(
            index=0,
            url="https://example.com/robots.txt",
            status=301,
            location="https://www.example.com/robots.txt",
            headers=(("location", "https://www.example.com/robots.txt"),),
            resolved_ip="203.0.113.10",
            elapsed_ms=12.3456,
            policy_checked=True,
            ssrf_checked=True,
        ),
    )
    return AdapterExecution(
        adapter=AdapterName.HTTP,
        adapter_version="1.0.0",
        profile="httpx-default",
        requested_url="https://example.com/robots.txt",
        final_url="https://www.example.com/robots.txt" if with_redirect else "https://example.com/robots.txt",
        started_at=STARTED,
        finished_at=FINISHED,
        status=RetrievalStatus.REDIRECTED_SUCCESS if with_redirect else RetrievalStatus.SUCCESS,
        http_status=200,
        headers=(
            ("content-type", "text/plain; charset=utf-8"),
            ("server", "cloudflare"),
            ("set-cookie", "__cf_bm=[redacted]"),
        ),
        redirect_chain=hops if with_redirect else (),
        resolved_ips=("203.0.113.10",),
        timing=TimingBreakdown(dns_ms=1.5, connect_ms=4.0, tls_ms=9.0, ttfb_ms=40.25, total_ms=101.5),
        tls=TlsInfo(
            version="TLSv1.3",
            cipher="TLS_AES_128_GCM_SHA256",
            alpn="h2",
            certificate_subject="CN=example.com",
            certificate_issuer="CN=Example CA",
            subject_alt_names=("example.com", "www.example.com"),
            not_before="2026-01-01T00:00:00Z",
            not_after="2027-01-01T00:00:00Z",
        ),
        body=RawBody(
            content=ROBOTS_BYTES,
            sha256="0" * 64,
            truncated=False,
            declared_length=len(ROBOTS_BYTES),
        ),
        validation=ContentValidation(
            validity=classification.validity,
            content_type="text/plain; charset=utf-8",
            declared_charset=classification.declared_charset,
            detected_charset="utf-8",
            looks_like_html=classification.looks_like_html,
            notes=classification.notes,
        ),
        error_class=None,
        error_detail=None,
        aborted_requests=(),
    )


def sample_options() -> AnalysisOptions:
    return AnalysisOptions(agents=AGENTS, probe_paths=PROBE_PATHS, catalogue=load_catalogue())


def sample_analysis() -> OriginAnalysis:
    """One origin whose rules were read, matched for two agents.

    Interpreted by :func:`interpret_execution`, the same function the live path
    uses, so the fixture cannot drift away from real behaviour — which a
    hand-written verdict in here certainly would.
    """
    plan = plan_origins(["https://example.com/products/42?page=3"])
    return interpret_execution(
        plan.resources[0],
        sample_execution(),
        sample_options(),
        correlation_id="corr_0001",
    )


def sample_run() -> RunResult:
    """A run of one analysed origin, one duplicate and one rejected row."""
    plan = plan_origins(
        [
            "https://example.com/products/42?page=3",
            "example.com",
            "not a url at all",
        ]
    )
    analysis = sample_analysis()
    return RunResult(
        run_id="run_0001",
        state=RunState.COMPLETED,
        analyses=(analysis,),
        plan=plan,
        origin_ids={analysis.resource.origin.key: "org_0001"},
        catalogue=sample_options().catalogue,
    )


def unreadable_run() -> RunResult:
    """A run whose one origin answered with a challenge, so no rules were read."""
    plan = plan_origins(["https://example.com"])
    resource = plan.resources[0]
    execution = AdapterExecution(
        adapter=AdapterName.HTTP,
        adapter_version="1.0.0",
        profile="httpx-default",
        requested_url=resource.url,
        final_url=resource.url,
        started_at=STARTED,
        finished_at=FINISHED,
        status=RetrievalStatus.CHALLENGE_DETECTED,
        http_status=403,
        headers=(("cf-mitigated", "challenge"),),
        redirect_chain=(),
        resolved_ips=("203.0.113.10",),
        timing=TimingBreakdown(total_ms=55.0),
        tls=None,
        body=None,
        validation=None,
        error_class=None,
        error_detail="a managed challenge was served",
    )
    analysis = interpret_execution(
        resource,
        execution,
        sample_options(),
        correlation_id="corr_0002",
    )
    return RunResult(
        run_id="run_0002",
        state=RunState.COMPLETED_WITH_FAILURES,
        analyses=(analysis,),
        plan=plan,
        origin_ids={resource.origin.key: "org_0002"},
    )
