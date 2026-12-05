"""Discovery from evidence already held: variants, directives, redirects. Stage 7a.

This use case makes no request. It reads one origin's finished analysis — the
parse of its robots.txt and the redirect chains of its attempts — and the
operator's variant switches, and decides which additional origins the run
should analyse. ``domain.origins.discovery`` holds the rules; this module only
gathers their inputs from the analysis and names the outcome.

Third-party sources (Stage 7b: Certificate Transparency and the Common Crawl
index) arrive through ``HostDiscoverySource`` and ``DiscoverHosts``. They are
asked only about input origins, only when switched on, and a source that fails
is reported as unavailable rather than ending the run.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from robots_intel.application.ports.sources import DiscoveryResult, HostDiscoverySource
from robots_intel.application.use_cases.analyse_origin import OriginAnalysis
from robots_intel.domain.errors import InputRejectedError
from robots_intel.domain.origins.discovery import (
    ANALYSE_THRESHOLD,
    DiscoveryPlan,
    hosts_from_redirects,
    hosts_from_robots,
    non_standard_candidates,
    plan_additional_origins,
    variants_for,
)
from robots_intel.domain.origins.models import DiscoveredHost, OriginVariant, RobotsResourceRef
from robots_intel.domain.status import DiscoverySource, DiscoveryStatus, ResourceKind
from robots_intel.domain.urls.normalization import normalize_url

__all__ = [
    "DiscoverHosts",
    "DiscoveryOptions",
    "DiscoveryOutcome",
    "SourceReport",
    "delivered_origin_keys",
    "discover_from_evidence",
]


@dataclass(frozen=True, slots=True)
class DiscoveryOptions:
    """Off unless asked for. Each variant switch is separate and off too."""

    enabled: bool = False
    scheme_variant: bool = False
    www_variant: bool = False
    default_port_variant: bool = False
    analyse_threshold: float = ANALYSE_THRESHOLD
    max_hosts_per_origin: int = 50
    certificate_transparency: bool = False
    common_crawl_index: bool = False

    @property
    def third_party(self) -> frozenset[DiscoverySource]:
        wanted: set[DiscoverySource] = set()
        if self.certificate_transparency:
            wanted.add(DiscoverySource.CERTIFICATE_TRANSPARENCY)
        if self.common_crawl_index:
            wanted.add(DiscoverySource.COMMON_CRAWL_INDEX)
        return frozenset(wanted)


@dataclass(frozen=True, slots=True)
class SourceReport:
    """What one third-party source answered, for the report."""

    source: DiscoverySource
    hosts: int
    truncated: bool = False
    unavailable_reason: str | None = None
    rate_limited: bool = False

    @classmethod
    def of(cls, result: DiscoveryResult) -> SourceReport:
        return cls(
            result.source,
            len(result.hosts),
            result.truncated,
            result.unavailable_reason,
            result.rate_limited,
        )


@dataclass(frozen=True, slots=True)
class DiscoveryOutcome:
    """What discovery found for one origin, and what it decided to analyse."""

    status: DiscoveryStatus
    hosts: tuple[DiscoveredHost, ...] = ()
    variants: tuple[OriginVariant, ...] = ()
    candidates: tuple[RobotsResourceRef, ...] = ()
    plan: DiscoveryPlan = field(default_factory=lambda: DiscoveryPlan((), ()))
    note: str = ""
    sources: tuple[SourceReport, ...] = ()

    @property
    def additional(self) -> tuple[RobotsResourceRef, ...]:
        return tuple(planned.resource for planned in self.plan.planned)


NOT_REQUESTED = DiscoveryOutcome(DiscoveryStatus.NOT_REQUESTED, note="discovery is off for this run")
ONE_HOP = DiscoveryOutcome(
    DiscoveryStatus.NOT_REQUESTED,
    note="an additional origin is analysed, and its own evidence is not followed (one hop)",
)


def _redirect_locations(analysis: OriginAnalysis) -> tuple[str, ...]:
    attempts = analysis.attempts or (analysis.execution,)
    return tuple(hop.location for attempt in attempts for hop in attempt.redirect_chain if hop.location)


def delivered_origin_keys(analysis: OriginAnalysis) -> frozenset[str]:
    """Origins whose robots.txt an attempt already received, as the chain's end.

    A redirect from ``a.example`` to ``www.a.example/robots.txt`` delivered
    ``www.a.example``'s file; analysing that origin again would fetch it twice.
    """
    keys: set[str] = set()
    for attempt in analysis.attempts or (analysis.execution,):
        if not attempt.final_url:
            continue
        try:
            url = normalize_url(attempt.final_url)
        except InputRejectedError:
            continue
        keys.add(url.origin)
    return frozenset(keys)


def discover_from_evidence(
    analysis: OriginAnalysis,
    options: DiscoveryOptions,
    *,
    now: datetime,
    already: Iterable[str] = (),
    external: Sequence[DiscoveryResult] = (),
) -> DiscoveryOutcome:
    """Variants, evidenced hosts, candidates and the plan for one input origin.

    ``external`` holds what third-party sources answered, already gathered.
    """
    if not options.enabled:
        return NOT_REQUESTED
    if analysis.resource.kind is not ResourceKind.AUTHORITATIVE:
        return ONE_HOP

    origin = analysis.resource.origin
    locations = _redirect_locations(analysis)
    hosts: tuple[DiscoveredHost, ...] = hosts_from_redirects(locations, origin, now=now)
    if analysis.parse is not None:
        hosts += hosts_from_robots(analysis.parse, origin, now=now)
    for result in external:
        hosts += result.hosts
    variants = variants_for(
        origin,
        scheme_variant=options.scheme_variant,
        www_variant=options.www_variant,
        default_port_variant=options.default_port_variant,
    )
    candidates = non_standard_candidates(analysis.parse, origin, redirect_locations=locations)
    plan = plan_additional_origins(
        origin,
        variants=variants,
        hosts=hosts,
        already=set(already) | delivered_origin_keys(analysis),
        threshold=options.analyse_threshold,
        limit=options.max_hosts_per_origin,
    )
    reports = tuple(SourceReport.of(result) for result in external)
    return DiscoveryOutcome(
        _status(hosts, candidates, reports), hosts, variants, candidates, plan, sources=reports
    )


def _status(
    hosts: Sequence[DiscoveredHost],
    candidates: Sequence[RobotsResourceRef],
    reports: Sequence[SourceReport],
) -> DiscoveryStatus:
    """``found`` when anything was found; otherwise why nothing was.

    "No evidence" is only claimed when every source asked actually answered: a
    source that was rate limited or down cannot be said to have found nothing.
    """
    if hosts or candidates:
        return DiscoveryStatus.FOUND
    if any(report.rate_limited for report in reports):
        return DiscoveryStatus.RATE_LIMITED
    if any(report.unavailable_reason for report in reports):
        return DiscoveryStatus.SOURCE_UNAVAILABLE
    return DiscoveryStatus.NO_EVIDENCE


@dataclass(slots=True)
class DiscoverHosts:
    """Ask the configured third-party sources, then decide from all the evidence."""

    sources: tuple[HostDiscoverySource, ...] = ()

    async def __call__(
        self,
        analysis: OriginAnalysis,
        options: DiscoveryOptions,
        *,
        now: datetime,
        already: Iterable[str] = (),
    ) -> DiscoveryOutcome:
        external: list[DiscoveryResult] = []
        if options.enabled and analysis.resource.kind is ResourceKind.AUTHORITATIVE:
            wanted = options.third_party
            for source in self.sources:
                if source.source in wanted and await source.is_configured():
                    external.append(
                        await source.discover(analysis.resource.origin, limit=options.max_hosts_per_origin)
                    )
        return discover_from_evidence(analysis, options, now=now, already=already, external=external)
