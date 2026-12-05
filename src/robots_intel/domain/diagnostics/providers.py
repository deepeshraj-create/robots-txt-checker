"""Which CDN, WAF or bot-management product sits in front of an origin.

Detection for reporting only. Nothing here is used to hide automation, no bot
*score* is reported or estimated — a score is not visible to a client, and
inventing one would be the most convincing kind of lie this system could tell —
and knowing which product is in front of an origin never changes how it is
requested.

``docs/AUDIT.md`` CF-04, CF-05, CF-06, CF-07. The signal tables are ported from
``cloudflare-master-agent/src/diagnose/bot_detection.js`` ``VENDORS`` and
``src/diagnostics/headers.js``, with one change of substance: **no provider
detection is ever ``CONFIRMED``**. See :data:`WHY_NEVER_CONFIRMED`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from robots_intel.domain.diagnostics.models import Finding, ProviderDiagnosis
from robots_intel.domain.diagnostics.observation import Observation, ResponseObservation
from robots_intel.domain.status import (
    Confidence,
    EvidenceBasis,
    ProviderName,
    Severity,
)

__all__ = [
    "MODULE",
    "SIGNALS",
    "WHY_NEVER_CONFIRMED",
    "ProviderSignal",
    "detect_providers",
]

MODULE: Final = "providers"

WHY_NEVER_CONFIRMED: Final = (
    "A client cannot confirm who is in front of an origin. Every signal here is a "
    "response header, a cookie name or a string in a page, and an origin can send any "
    "of them without the product being present. So the strongest verdict is INDICATED, "
    "and CONFIRMED stays reserved for a challenge's own header (CF-01)."
)
"""Stated once, asserted by ``test_no_provider_detection_is_ever_confirmed``.

The legacy agent called a proprietary header "high" confidence, which is fair
as a practical matter — nobody else sets ``cf-ray``. It is still not the same
kind of fact as ``cf-mitigated: challenge``, which says what the response *is*
rather than who sent it, and one ``Confidence`` scale should not mean two
things.
"""


@dataclass(frozen=True, slots=True)
class ProviderSignal:
    """How one product makes itself visible.

    Four kinds of evidence, in descending order of how hard they are to send by
    accident:

    * ``headers`` — a header only this product's edge emits in practice;
    * ``header_prefixes`` — a family of them, such as Kasada's ``x-kpsdk-``;
    * ``server_tokens`` — a substring of the ``server`` header;
    * ``cookie_prefixes`` — a cookie *name* the product sets (never a value);
    * ``body_markers`` — a script URL or string in the page.

    A header or cookie match is ``INDICATED``; a body marker alone is
    ``POSSIBLE``, because a page can mention a vendor without using it — a blog
    post about Cloudflare is not a Cloudflare challenge.
    """

    provider: ProviderName
    product: str
    headers: tuple[str, ...] = ()
    header_prefixes: tuple[str, ...] = ()
    server_tokens: tuple[str, ...] = ()
    cookie_prefixes: tuple[str, ...] = ()
    body_markers: tuple[str, ...] = ()


SIGNALS: Final[tuple[ProviderSignal, ...]] = (
    ProviderSignal(
        provider=ProviderName.CLOUDFLARE,
        product="Cloudflare (CDN/WAF)",
        headers=("cf-ray", "cf-cache-status"),
        server_tokens=("cloudflare",),
        body_markers=("/cdn-cgi/challenge-platform/", "/cdn-cgi/l/chk"),
    ),
    ProviderSignal(
        provider=ProviderName.CLOUDFLARE,
        product="Cloudflare Bot Management",
        cookie_prefixes=("__cf_bm",),
    ),
    ProviderSignal(
        provider=ProviderName.AKAMAI,
        product="Akamai Bot Manager",
        headers=("akamai-grn", "x-akamai-request-id", "x-akamai-transformed"),
        server_tokens=("akamaighost", "akamainetstorage"),
        cookie_prefixes=("_abck", "bm_sz", "ak_bmsc", "bm_sv"),
    ),
    ProviderSignal(
        provider=ProviderName.IMPERVA,
        product="Imperva / Incapsula",
        headers=("x-iinfo", "x-cdn"),
        server_tokens=("imperva", "incapsula"),
        cookie_prefixes=("incap_ses_", "visid_incap_", "reese84"),
        body_markers=("_incapsula_resource",),
    ),
    ProviderSignal(
        provider=ProviderName.DATADOME,
        product="DataDome",
        headers=("x-datadome", "x-dd-b"),
        cookie_prefixes=("datadome",),
        body_markers=("captcha-delivery.com",),
    ),
    ProviderSignal(
        provider=ProviderName.PERIMETERX,
        product="HUMAN (PerimeterX)",
        cookie_prefixes=("_px", "_pxhd", "_pxvid"),
        body_markers=("px-captcha", "client.perimeterx.net", "perimeterx"),
    ),
    ProviderSignal(
        provider=ProviderName.AWS_WAF,
        product="AWS WAF",
        headers=("x-amzn-waf-action",),
        cookie_prefixes=("aws-waf-token",),
        body_markers=("token.awswaf.com", "awswaf"),
    ),
    ProviderSignal(
        provider=ProviderName.AWS_CLOUDFRONT,
        product="Amazon CloudFront",
        headers=("x-amz-cf-id", "x-amz-cf-pop"),
        server_tokens=("cloudfront",),
    ),
    ProviderSignal(
        provider=ProviderName.SUCURI,
        product="Sucuri",
        headers=("x-sucuri-id", "x-sucuri-cache"),
        server_tokens=("sucuri", "cloudproxy"),
    ),
    ProviderSignal(
        provider=ProviderName.KASADA,
        product="Kasada",
        header_prefixes=("x-kpsdk-",),
        body_markers=("kpsdk",),
    ),
    ProviderSignal(
        provider=ProviderName.FASTLY,
        product="Fastly",
        headers=("x-served-by", "fastly-io-info"),
        server_tokens=("fastly",),
    ),
)
"""The signal table, most-protective products first within a vendor.

``x-served-by`` is Fastly's in practice and is also set by other Varnish
deployments, which is why a header match is ``INDICATED`` and not more.
"""

CLEARANCE_COOKIES: Final = ("cf_clearance",)
"""Cookie names that mean a challenge was passed *by somebody*, at some point.

Recorded as a fact, never acted on: replaying a clearance cookie to get past a
challenge is exactly the circumvention this system does not do (ADR 0003).
"""

_ORDER: Final[tuple[ProviderName, ...]] = tuple(signal.provider for signal in SIGNALS)


def _match_response(signal: ProviderSignal, response: ResponseObservation, body: str) -> tuple[Finding, ...]:
    """Every way ``signal`` showed itself in one response."""
    found: list[Finding] = []
    source = response.source

    for header in signal.headers:
        value = response.header(header)
        if value is None:
            continue
        found.append(
            Finding(
                module=MODULE,
                code="provider_header",
                severity=Severity.INFO,
                confidence=Confidence.INDICATED,
                basis=EvidenceBasis.RESPONSE_HEADER,
                summary=f"{signal.product} is indicated by a response header.",
                evidence=f"{source}: {header}: {value[:80]}",
            )
        )
    for prefix in signal.header_prefixes:
        names = response.has_prefixed(prefix)
        if names:
            found.append(
                Finding(
                    module=MODULE,
                    code="provider_header_family",
                    severity=Severity.INFO,
                    confidence=Confidence.INDICATED,
                    basis=EvidenceBasis.RESPONSE_HEADER,
                    summary=f"{signal.product} is indicated by its own header family.",
                    evidence=f"{source}: {', '.join(names)}",
                )
            )

    # Every ``server`` value, not only the first: a proxy appends its own
    # rather than replacing the origin's. See ``header_values``.
    servers = [value.lower() for value in response.header_values("server")]
    matched_server = next(
        ((token, value) for value in servers for token in signal.server_tokens if token in value),
        None,
    )
    if matched_server is not None:
        _, value = matched_server
        found.append(
            Finding(
                module=MODULE,
                code="served_via_provider",
                severity=Severity.INFO,
                confidence=Confidence.INDICATED,
                basis=EvidenceBasis.RESPONSE_HEADER,
                summary=f"Served via {signal.product}. This alone is not a challenge or a block.",
                evidence=f"{source}: server: {value[:80]}",
            )
        )

    for name in response.cookie_names:
        lowered = name.lower()
        for prefix in signal.cookie_prefixes:
            if lowered.startswith(prefix):
                found.append(
                    Finding(
                        module=MODULE,
                        code="provider_cookie_name",
                        severity=Severity.INFO,
                        confidence=Confidence.INDICATED,
                        basis=EvidenceBasis.COOKIE_NAME,
                        summary=f"{signal.product} is indicated by a cookie it set.",
                        evidence=f"{source}: set a cookie named {name}",
                    )
                )
                break

    for marker in signal.body_markers:
        if marker in body:
            found.append(
                Finding(
                    module=MODULE,
                    code="provider_body_marker",
                    severity=Severity.INFO,
                    confidence=Confidence.POSSIBLE,
                    basis=EvidenceBasis.RESPONSE_BODY,
                    summary=f"The page references {signal.product}, which is weaker than a header.",
                    evidence=f"{source}: body contains {marker!r}",
                )
            )
            break

    return tuple(found)


def _clearance_findings(response: ResponseObservation) -> tuple[Finding, ...]:
    out: list[Finding] = []
    for name in response.cookie_names:
        if name.lower() in CLEARANCE_COOKIES:
            out.append(
                Finding(
                    module=MODULE,
                    code="clearance_cookie_present",
                    severity=Severity.INFO,
                    confidence=Confidence.INDICATED,
                    basis=EvidenceBasis.COOKIE_NAME,
                    summary=(
                        "The site issued a challenge-clearance cookie. Its value is not stored, "
                        "and it is never replayed to pass a challenge."
                    ),
                    evidence=f"{response.source}: set a cookie named {name}",
                )
            )
    return tuple(out)


def detect_providers(observation: Observation) -> ProviderDiagnosis:
    """Which products are visible, and on what evidence.

    The primary provider is the one with the strongest evidence; a tie goes to
    the one with more findings, and then to the table's order, so the answer
    does not depend on dictionary iteration. Everything else detected is a
    secondary provider — several are normal, since a CDN and a bot-management
    product in front of the same origin are two true facts.
    """
    findings: list[Finding] = []
    per_provider: dict[ProviderName, list[Finding]] = {}

    for response in observation.responses:
        body = response.body
        for signal in SIGNALS:
            matched = _match_response(signal, response, body)
            if matched:
                findings.extend(matched)
                per_provider.setdefault(signal.provider, []).extend(matched)
        findings.extend(_clearance_findings(response))

    if not per_provider:
        return ProviderDiagnosis(
            provider=ProviderName.NONE,
            confidence=Confidence.UNKNOWN,
            findings=tuple(findings),
        )

    def rank(provider: ProviderName) -> tuple[int, int, int]:
        own = per_provider[provider]
        strongest = 0 if any(f.confidence is Confidence.INDICATED for f in own) else 1
        return (strongest, -len(own), _ORDER.index(provider))

    ordered = sorted(per_provider, key=rank)
    primary = ordered[0]
    confidence = (
        Confidence.INDICATED
        if any(f.confidence is Confidence.INDICATED for f in per_provider[primary])
        else Confidence.POSSIBLE
    )
    return ProviderDiagnosis(
        provider=primary,
        confidence=confidence,
        findings=tuple(findings),
        secondary_providers=tuple(ordered[1:]),
    )
