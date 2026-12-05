"""Diagnostics: why a retrieval failed.

This is the Cloudflare Master Agent, reimplemented. It diagnoses and reports; it
never bypasses. Everything here is pure: it reads an observation of what already
happened and returns findings. Making requests is infrastructure's job, and the
active network probe is a separate, explicit step.

Two rules carried over from the legacy agent (``docs/AUDIT.md`` CF-01, CF-05):
a challenge is only ``CONFIRMED`` by a confirming response header; and cookie
*names* may appear in evidence while cookie *values* never may.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from robots_intel.domain.status import (
    ChallengeClass,
    Confidence,
    EvidenceBasis,
    ProviderName,
    RootCause,
    Severity,
)

__all__ = [
    "ChallengeDiagnosis",
    "DnsDiagnosis",
    "Finding",
    "NetworkDiagnosis",
    "ProviderDiagnosis",
    "RootCauseAnalysis",
    "TlsDiagnosis",
]


@dataclass(frozen=True, slots=True)
class Finding:
    """One observation, in the shape every module shares.

    A common shape is what lets the root-cause analyser correlate findings
    across modules. ``evidence`` is a short, quotable fact — a header name and
    value, a status code, a cookie *name*, an error class — never a secret and
    never a cookie value.
    """

    module: str
    code: str
    severity: Severity
    confidence: Confidence
    basis: EvidenceBasis
    summary: str
    evidence: str
    remediation: str | None = None

    def __post_init__(self) -> None:
        if self.basis is EvidenceBasis.COOKIE_NAME and "=" in self.evidence:
            msg = (
                "A cookie-name finding must carry only the name, never the value. "
                f"Got evidence containing '=': {self.code}"
            )
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class ProviderDiagnosis:
    """Which CDN, WAF or bot-management product sits in front of the origin.

    ``confidence`` follows the confirmation discipline: a provider name in a
    ``server`` header is ``INDICATED``, not ``CONFIRMED``.
    ``ip_range_version`` records which published range list was used, so a
    detection can be re-explained later even after the lists change.
    """

    provider: ProviderName
    confidence: Confidence
    findings: tuple[Finding, ...]
    ip_range_version: str | None = None
    certificate_issuer: str | None = None
    secondary_providers: tuple[ProviderName, ...] = field(default_factory=tuple)

    @property
    def detected(self) -> bool:
        return self.provider is not ProviderName.NONE


@dataclass(frozen=True, slots=True)
class ChallengeDiagnosis:
    """What kind of interstitial was served, and how sure we are.

    ``error_code`` carries a provider error number when the page has one, such
    as Cloudflare 1020 (blocked) or 1009 (geographic restriction).
    """

    challenge_class: ChallengeClass
    confidence: Confidence
    findings: tuple[Finding, ...]
    error_code: str | None = None
    confirming_header: str | None = None

    @property
    def is_confirmed(self) -> bool:
        return self.confidence is Confidence.CONFIRMED and self.challenge_class is not ChallengeClass.NONE


@dataclass(frozen=True, slots=True)
class DnsDiagnosis:
    """DNS resolution facts: the A/AAAA/CNAME chain and how it failed."""

    resolved_ipv4: tuple[str, ...] = field(default_factory=tuple)
    resolved_ipv6: tuple[str, ...] = field(default_factory=tuple)
    cname_chain: tuple[str, ...] = field(default_factory=tuple)
    nxdomain: bool = False
    servfail: bool = False
    timed_out: bool = False
    resolver_ms: float | None = None
    findings: tuple[Finding, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class TlsDiagnosis:
    """TLS facts. Verification is never disabled and no TLS stack is spoofed.

    Only a certificate *summary* is kept — names, issuer, validity window —
    never the raw certificate.
    """

    negotiated_version: str | None = None
    cipher: str | None = None
    alpn: str | None = None
    certificate_subject: str | None = None
    certificate_issuer: str | None = None
    subject_alt_names: tuple[str, ...] = field(default_factory=tuple)
    not_before: str | None = None
    not_after: str | None = None
    hostname_mismatch: bool = False
    expired: bool = False
    chain_incomplete: bool = False
    handshake_error: str | None = None
    findings: tuple[Finding, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class NetworkDiagnosis:
    """Connection-level facts: refusal, reset, timeout, and where it happened."""

    error_class: str | None = None
    connect_refused: bool = False
    connection_reset: bool = False
    timed_out: bool = False
    tcp_connect_ms: float | None = None
    findings: tuple[Finding, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class RootCauseAnalysis:
    """The correlated conclusion.

    ``supporting`` and ``contradicting`` are both reported, and the answer is
    ``RootCause.UNKNOWN`` whenever no cause clears ``min_confidence`` — the
    legacy weights were hand-tuned on mock scenarios and unreliable below 0.6
    (``docs/AUDIT.md`` R-08), so hiding that uncertainty would be dishonest.

    ``explanation`` is for a human; ``cause`` is the machine-readable code.
    Every failure gets both.
    """

    cause: RootCause
    score: float
    explanation: str
    supporting: tuple[Finding, ...]
    contradicting: tuple[Finding, ...]
    alternatives: tuple[tuple[RootCause, float], ...] = field(default_factory=tuple)
    min_confidence: float = 0.6
    reason: str = ""
    """Why the answer is ``UNKNOWN``, when it is. Empty when a cause was named."""

    @property
    def is_confident(self) -> bool:
        return self.cause is not RootCause.UNKNOWN and self.score >= self.min_confidence
