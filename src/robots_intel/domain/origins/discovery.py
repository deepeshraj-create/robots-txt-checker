"""Variants and evidence-based hosts: brief §7.2, the part that needs no request.

Stage 7a. Everything here reads evidence this system already holds — the
operator's input, the robots.txt it fetched, the redirect chain that delivered
it — and none of it makes a request or can be made to. Third-party evidence
(Certificate Transparency, passive DNS, the Common Crawl index) comes through
the ``HostDiscoverySource`` port in a later sub-stage.

Four rules decide the shape:

1. **Evidence or nothing.** A host is discovered only when something names it:
   a ``Sitemap:`` or ``Host:`` line, or a redirect the origin itself sent.
   Nothing is guessed and no subdomain is ever enumerated. A *variant* — http
   versus https, apex versus www, the default port beside an explicit one — is
   different: it is configured by the operator, never inferred, and it says so.
2. **Confidence means "same site", not "exists".** A host named by a sitemap on
   an unrelated domain is real evidence that the domain exists, and weak
   evidence that it belongs to the same operator. The number is the second.
3. **Recorded is not analysed.** Every evidenced host is recorded with its
   source and the exact line. Only hosts at or above ``analyse_threshold`` are
   planned as additional origins, and then only up to a cap.
4. **One hop.** An additional origin is analysed, and its own evidence is not
   followed. Discovery that fed itself would be a crawler that happens to
   request only robots.txt files, and the scope rule is about more than paths.

A non-standard robots.txt such as ``/shop/robots.txt`` is recorded when evidence
mentions it, and is never fetched: ``RobotsResourceRef.is_fetchable_by_default``
is false for that kind and the retrieval policy refuses the path anyway.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from robots_intel.domain.errors import InputRejectedError
from robots_intel.domain.origins.models import DiscoveredHost, Origin, OriginVariant, RobotsResourceRef
from robots_intel.domain.robots.models import ParseResult
from robots_intel.domain.status import DiscoverySource, ResourceKind
from robots_intel.domain.urls.normalization import normalize_url

__all__ = [
    "ANALYSE_THRESHOLD",
    "CONFIDENCE",
    "DiscoveryPlan",
    "PlannedOrigin",
    "hosts_from_names",
    "hosts_from_redirects",
    "hosts_from_robots",
    "non_standard_candidates",
    "plan_additional_origins",
    "related_hosts",
    "site_root",
    "variants_for",
    "www_counterpart",
]

ANALYSE_THRESHOLD: Final = 0.5
"""Hosts below this are recorded and not analysed."""

CONFIDENCE: Final[dict[tuple[DiscoverySource, bool], float]] = {
    # (source, related to the origin) -> confidence that it is the same site.
    (DiscoverySource.REDIRECT_TARGET, True): 0.95,
    (DiscoverySource.REDIRECT_TARGET, False): 0.6,
    (DiscoverySource.HOST_DIRECTIVE, True): 0.9,
    (DiscoverySource.HOST_DIRECTIVE, False): 0.5,
    (DiscoverySource.SITEMAP_DIRECTIVE, True): 0.8,
    (DiscoverySource.SITEMAP_DIRECTIVE, False): 0.3,
    # Third-party evidence (Stage 7b). Asked about the site root, so a name
    # that is not under it is dropped rather than scored.
    (DiscoverySource.COMMON_CRAWL_INDEX, True): 0.75,
    (DiscoverySource.CERTIFICATE_TRANSPARENCY, True): 0.7,
    (DiscoverySource.PASSIVE_DNS, True): 0.6,
}
"""Why these numbers, in one line each:

* a redirect is the origin's own instruction, so it outranks a directive;
* ``Host:`` is the site declaring its main mirror (a Yandex extension), a
  deliberate statement about identity;
* a ``Sitemap:`` on another domain is very often a hosting service, so it is
  recorded and not analysed by default;
* a Common Crawl capture means a robots.txt was actually served at that host;
  a certificate name means a certificate was issued for it, which is weaker,
  since names are issued for hosts that never serve anything.

Judgement, not measurement, and documented as such in ADR 0015.
"""

_TWO_LETTER_SECOND_LEVELS: Final = frozenset({"co", "com", "net", "org", "gov", "edu", "ac", "or", "ne"})
"""Second-level labels under a country code that act as a public suffix, such as
``co.uk`` or ``com.au``. A heuristic, not the Public Suffix List; see
``site_root``."""

_REGISTRABLE_LABELS: Final = 2
_COUNTRY_CODE_LENGTH: Final = 2

_ABSOLUTE_MENTION: Final = re.compile(
    r"https?://([^/\s#\"'<>]+)(/[^\s#\"'<>?]+/robots\.txt)(?![\w./-])",
    re.IGNORECASE,
)
_RELATIVE_MENTION: Final = re.compile(
    r"(?<![\w:/.])(/[^\s#\"'<>?/][^\s#\"'<>?]*/robots\.txt)(?![\w./-])",
    re.IGNORECASE,
)
"""A path ending in ``/robots.txt`` below the root: at least one segment before
it. The root form is the authoritative resource and is not a candidate."""


# --------------------------------------------------------------------------- #
# Relatedness
# --------------------------------------------------------------------------- #


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def site_root(host: str) -> str:
    """The host with any leading ``www.`` removed, reduced to a registrable guess.

    No Public Suffix List is shipped (no new dependency without an ADR, and the
    list goes stale), so the registrable domain is approximated: the last two
    labels, or the last three when the second-to-last is a short label such as
    ``co`` under a two-letter country code. Wrong for some private suffixes
    (``github.io`` hosts are each their own site); the error makes unrelated
    hosts look related, which only raises a confidence, and analysis remains
    capped. ``docs/LIMITATIONS.md`` records it.
    """
    host = host.lower().rstrip(".")
    if _is_ip(host) or "." not in host:
        return host
    labels = host.split(".")
    keep = _REGISTRABLE_LABELS
    country_code = len(labels[-1]) == _COUNTRY_CODE_LENGTH
    if len(labels) > keep and country_code and labels[-2] in _TWO_LETTER_SECOND_LEVELS:
        keep += 1
    return ".".join(labels[-keep:])


def related_hosts(first: str, second: str) -> bool:
    """Do two hosts share a site root? An IP address is related only to itself."""
    if _is_ip(first) or _is_ip(second):
        return first == second
    return site_root(first) == site_root(second)


def www_counterpart(host: str) -> str | None:
    """``www.`` added or removed, or ``None`` when that would not be a site's apex.

    Only for a registrable domain or its ``www`` form: ``www.blog.example`` is
    not proposed, because nothing says it exists.
    """
    host = host.lower().rstrip(".")
    if _is_ip(host) or "." not in host or host == "localhost":
        return None
    if host.startswith("www."):
        rest = host[4:]
        return rest if site_root(rest) == rest else None
    return f"www.{host}" if site_root(host) == host else None


# --------------------------------------------------------------------------- #
# Variants
# --------------------------------------------------------------------------- #


def variants_for(
    origin: Origin,
    *,
    scheme_variant: bool = False,
    www_variant: bool = False,
    default_port_variant: bool = False,
) -> tuple[OriginVariant, ...]:
    """The configured variants of one origin. Every switch defaults to off.

    The variants are not combined with each other: http *and* www gives two
    variants, not three. A combination nobody asked about is a guess.
    """
    found: list[OriginVariant] = []
    if scheme_variant and origin.port is None and origin.scheme in {"http", "https"}:
        other = "http" if origin.scheme == "https" else "https"
        found.append(
            OriginVariant(
                Origin(other, origin.host),
                origin,
                f"configured scheme variant: {other} beside {origin.scheme}",
            )
        )
    if www_variant:
        counterpart = www_counterpart(origin.host)
        if counterpart is not None:
            found.append(
                OriginVariant(
                    Origin(origin.scheme, counterpart, origin.port),
                    origin,
                    f"configured www variant: {counterpart} beside {origin.host}",
                )
            )
    if default_port_variant and origin.port is not None:
        found.append(
            OriginVariant(
                Origin(origin.scheme, origin.host),
                origin,
                f"configured port variant: the default port beside the explicit :{origin.port}",
            )
        )
    return tuple(found)


# --------------------------------------------------------------------------- #
# Hosts named by evidence already held
# --------------------------------------------------------------------------- #


def _normalised(value: str, *, default_scheme: str) -> Origin | None:
    """The origin a URL or bare host names, or ``None`` when it names none."""
    try:
        url = normalize_url(value, default_scheme=default_scheme)
    except InputRejectedError:
        return None
    if url.scheme not in {"http", "https"}:
        return None
    return Origin(url.scheme, url.host, url.port)


def _host(
    named: Origin,
    origin: Origin,
    source: DiscoverySource,
    evidence: str,
    now: datetime,
) -> DiscoveredHost:
    related = related_hosts(named.host, origin.host)
    return DiscoveredHost(
        host=named.host,
        source=source,
        evidence=evidence[:500],
        discovered_at=now,
        confidence=CONFIDENCE[(source, related)],
        origin_hint=named,
    )


def hosts_from_robots(parse: ParseResult, origin: Origin, *, now: datetime) -> tuple[DiscoveredHost, ...]:
    """Hosts named by ``Sitemap:`` and ``Host:`` lines, other than the origin's own.

    Only the host is taken. The sitemap URL itself is recorded as evidence, as
    text: it is never requested, and nothing here could request it.
    """
    found: list[DiscoveredHost] = []
    for sitemap in parse.sitemaps:
        if not sitemap.is_absolute:
            continue
        named = _normalised(sitemap.url, default_scheme=origin.scheme)
        if named is None or named.host == origin.host:
            continue
        found.append(
            _host(
                named,
                origin,
                DiscoverySource.SITEMAP_DIRECTIVE,
                f"line {sitemap.line}: Sitemap: {sitemap.url}",
                now,
            )
        )
    for directive in parse.directives:
        if directive.key != "host" or not directive.value:
            continue
        named = _normalised(directive.value, default_scheme=origin.scheme)
        if named is None or named.host == origin.host:
            continue
        found.append(
            _host(
                named,
                origin,
                DiscoverySource.HOST_DIRECTIVE,
                f"line {directive.line}: {directive.raw.strip()}",
                now,
            )
        )
    return _first_per_host(found)


def hosts_from_redirects(
    locations: Sequence[str], origin: Origin, *, now: datetime
) -> tuple[DiscoveredHost, ...]:
    """Hosts the origin redirected to while serving its robots.txt.

    ``locations`` are the ``Location`` values of the chain, in order. A relative
    location stays on the origin and names no new host.
    """
    found: list[DiscoveredHost] = []
    for hop, location in enumerate(locations, start=1):
        if "://" not in location:
            continue
        named = _normalised(location, default_scheme=origin.scheme)
        if named is None or named.host == origin.host:
            continue
        found.append(
            _host(
                named,
                origin,
                DiscoverySource.REDIRECT_TARGET,
                f"redirect hop {hop}: Location: {location}",
                now,
            )
        )
    return _first_per_host(found)


def hosts_from_names(
    names: Sequence[tuple[str, str]],
    origin: Origin,
    *,
    source: DiscoverySource,
    now: datetime,
) -> tuple[DiscoveredHost, ...]:
    """Hosts named by a third-party source: ``(name or URL, evidence)`` pairs.

    A wildcard certificate name (``*.example.com``) names no host and is
    skipped. A name outside the origin's site root, or the origin itself, is
    dropped: the source was asked about this site and nothing else.
    """
    found: list[DiscoveredHost] = []
    for name, evidence in names:
        value = name.strip().lower().rstrip(".")
        if not value or "*" in value:
            continue
        scheme = origin.scheme
        if "://" in value:
            scheme = value.split("://", 1)[0]
        named = _normalised(value, default_scheme=scheme)
        if named is None or named.host == origin.host or not related_hosts(named.host, origin.host):
            continue
        hint = (
            Origin(named.scheme, named.host, named.port)
            if "://" in value
            else Origin(origin.scheme, named.host)
        )
        found.append(
            DiscoveredHost(
                host=named.host,
                source=source,
                evidence=evidence[:500],
                discovered_at=now,
                confidence=CONFIDENCE[(source, True)],
                origin_hint=hint,
            )
        )
    return _first_per_host(found)


def _first_per_host(hosts: Iterable[DiscoveredHost]) -> tuple[DiscoveredHost, ...]:
    seen: dict[tuple[str, DiscoverySource], DiscoveredHost] = {}
    for host in hosts:
        seen.setdefault((host.host, host.source), host)
    return tuple(seen.values())


def non_standard_candidates(
    parse: ParseResult | None,
    origin: Origin,
    *,
    redirect_locations: Sequence[str] = (),
) -> tuple[RobotsResourceRef, ...]:
    """robots.txt URLs below the root that evidence mentions. Recorded, never fetched.

    Read from directive values and comments, and from redirect locations. Only
    candidates on the origin's own host are kept: a path on another host is
    that host's business, and this function does not discover hosts.
    """
    texts: list[tuple[str, str]] = []
    if parse is not None:
        for directive in parse.directives:
            for text in (directive.value, directive.comment or ""):
                if text:
                    texts.append((text, f"line {directive.line}"))
    texts.extend((location, f"redirect hop {hop}") for hop, location in enumerate(redirect_locations, 1))

    found: dict[str, RobotsResourceRef] = {}
    for text, where in texts:
        mentions = [(m.start(), m.group(0), m.group(2)) for m in _ABSOLUTE_MENTION.finditer(text)]
        mentions += [(m.start(), "", m.group(1)) for m in _RELATIVE_MENTION.finditer(text)]
        for _, whole, path in sorted(mentions):
            if "//" in path:
                continue
            named = _normalised(whole, default_scheme=origin.scheme) if whole else origin
            if named is None or named.host != origin.host:
                continue
            url = f"{named.key}{path}"
            found.setdefault(
                url,
                RobotsResourceRef(
                    url=url,
                    origin=named,
                    kind=ResourceKind.NON_STANDARD_CANDIDATE,
                    notes=(f"mentioned at {where}; recorded, not fetched",),
                ),
            )
    return tuple(found.values())


# --------------------------------------------------------------------------- #
# Planning
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class PlannedOrigin:
    """An additional origin to analyse, and why."""

    resource: RobotsResourceRef
    reason: str


@dataclass(frozen=True, slots=True)
class DiscoveryPlan:
    """What discovery decided for one origin."""

    planned: tuple[PlannedOrigin, ...]
    not_analysed: tuple[tuple[str, str], ...]
    """``(origin key, reason)`` for every evidenced host or variant left alone."""


def plan_additional_origins(
    origin: Origin,
    *,
    variants: Sequence[OriginVariant] = (),
    hosts: Sequence[DiscoveredHost] = (),
    already: Iterable[str] = (),
    threshold: float = ANALYSE_THRESHOLD,
    limit: int = 50,
) -> DiscoveryPlan:
    """Which variants and hosts become additional origins.

    Variants first (the operator asked for them), then hosts by confidence,
    highest first, ties by host name so the plan is deterministic. ``already``
    holds origin keys the run analyses anyway — the inputs, and the robots.txt
    URLs a redirect chain already delivered — so nothing is fetched twice.
    """
    taken = set(already) | {origin.key}
    planned: list[PlannedOrigin] = []
    skipped: list[tuple[str, str]] = []

    def consider(candidate: Origin, reason: str, discovered: DiscoveredHost | None) -> None:
        if candidate.key in taken:
            skipped.append((candidate.key, "already analysed in this run"))
            return
        if len(planned) >= limit:
            skipped.append((candidate.key, f"over the cap of {limit} additional origins"))
            return
        taken.add(candidate.key)
        planned.append(
            PlannedOrigin(
                RobotsResourceRef(
                    url=candidate.robots_url,
                    origin=candidate,
                    kind=ResourceKind.ADDITIONAL,
                    discovered_from=discovered,
                    notes=(reason,),
                ),
                reason,
            )
        )

    for variant in variants:
        consider(variant.origin, variant.reason, None)
    for host in sorted(hosts, key=lambda h: (-h.confidence, h.host, h.source.value)):
        candidate = host.origin_hint or Origin(origin.scheme, host.host)
        if host.confidence < threshold:
            skipped.append(
                (candidate.key, f"confidence {host.confidence:.2f} is below {threshold:.2f}: recorded only")
            )
            continue
        consider(candidate, f"{host.source.value}: {host.evidence}", host)
    return DiscoveryPlan(tuple(planned), tuple(skipped))
