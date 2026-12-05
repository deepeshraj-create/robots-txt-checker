"""What a certificate says, and which of it is a problem.

CF-11 (certificate findings: validity window, hostname mismatch, issuer) and
CF-12 (TLS category reporting with no impersonation and verification never
disabled), from ``cloudflare-master-agent/src/diagnostics/network.js``
(``certSummary``, ``certificateFindings``) and ``src/diagnose/tls.js``.

Pure: a ``CertificateSummary`` goes in with an explicit ``now``, findings come
out. The handshake that produced the summary lives in
``infrastructure/network/probe.py``; nothing here opens a socket or reads a
clock, which is why the expiry tests can simply choose a date.

**Only a summary, never the certificate.** Names, issuer, validity window and
fingerprint. No raw DER, no public key, and obviously no private key — the
legacy module made the same promise in a comment, and here
``tests/unit/test_certificate_findings.py`` asserts the dataclass has no field
that could hold one.

**Hostname matching is implemented here**, because Python no longer provides
it: ``ssl.match_hostname`` was deprecated in 3.7 and removed in 3.12 (measured
on this host, 3.13.7). OpenSSL does the real check during a verifying
handshake, and that remains the authority — this function exists to *explain* a
mismatch after the fact, and to answer the question at all when the handshake
was the non-verifying diagnostic one. RFC 6125 §6.4.3 as the rule: a single
leftmost wildcard label, no partial-label matching, never a wildcard in the
public-suffix position.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final

from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.status import (
    Confidence,
    EvidenceBasis,
    Severity,
)

MODULE: Final = "certificate"

EXPIRING_SOON: Final = timedelta(days=14)
"""When "expires soon" starts. The legacy threshold, kept."""

MODERN_TLS: Final = frozenset({"TLSv1.2", "TLSv1.3"})
"""Everything else is outdated. Reported, never worked around."""

NEVER_DISABLE: Final = (
    "Report it to the site owner. Do not disable certificate verification and "
    "do not add this certificate to a trust store to get past it."
)
REPORT_TO_OWNER: Final = "Report it to the site owner; there is nothing to do at this end."
CHECK_THE_URL: Final = (
    "Check the host in the URL — www against the bare domain is the usual cause — "
    "and report it to the site owner if the URL is right."
)
CHECK_THE_CLOCK: Final = "Check this machine's clock before concluding anything about the certificate."
LOOK_FOR_INTERCEPTION: Final = (
    "Look for a TLS-intercepting proxy on this network, and report a genuinely "
    "broken chain to the site owner. Do not disable verification."
)


@dataclass(frozen=True, slots=True)
class CertificateSummary:
    """A summary of one leaf certificate. Never the certificate itself.

    Deliberately has no ``der``, ``pem``, ``public_key`` or ``raw`` field, and
    a test asserts that: a summary that could carry the whole certificate would
    put it in every stored report.
    """

    subject_common_name: str | None = None
    subject_alt_names: tuple[str, ...] = field(default_factory=tuple)
    issuer_common_name: str | None = None
    issuer_organization: str | None = None
    not_before: datetime | None = None
    not_after: datetime | None = None
    self_signed: bool = False
    fingerprint_sha256: str | None = None
    """Hex digest. Identifies a certificate across observations without storing it."""

    def days_remaining(self, now: datetime) -> int | None:
        if self.not_after is None:
            return None
        return (self.not_after - now).days

    @property
    def issuer(self) -> str | None:
        """What to show a human: the organisation if there is one, else the CN."""
        return self.issuer_organization or self.issuer_common_name


def _finding(
    code: str,
    summary: str,
    evidence: str,
    *,
    severity: Severity = Severity.ERROR,
    confidence: Confidence = Confidence.CONFIRMED,
    basis: EvidenceBasis = EvidenceBasis.TLS_CERTIFICATE,
    remediation: str | None = None,
) -> Finding:
    return Finding(
        module=MODULE,
        code=code,
        severity=severity,
        confidence=confidence,
        basis=basis,
        summary=summary,
        evidence=evidence,
        remediation=remediation,
    )


# --------------------------------------------------------------------------- #
# hostname matching, RFC 6125
# --------------------------------------------------------------------------- #


def _normalize(name: str) -> str:
    return name.strip().rstrip(".").lower()


def name_matches(host: str, pattern: str) -> bool:
    """Does one certificate name cover ``host``? RFC 6125 §6.4.3.

    One wildcard, leftmost label only, and it matches exactly one label — so
    ``*.example.test`` covers ``a.example.test`` and covers neither
    ``example.test`` nor ``a.b.example.test``. ``*`` alone, and a wildcard
    anywhere but the first label, match nothing: both are malformed, and a
    permissive reading of either is how a wildcard certificate comes to cover
    the entire internet.
    """
    host = _normalize(host)
    pattern = _normalize(pattern)
    if not host or not pattern:
        return False
    if "*" not in pattern:
        return host == pattern
    labels = pattern.split(".")
    if labels[0] != "*" or "*" in ".".join(labels[1:]):
        # ``ab*.example.test``, ``*.*.example.test``, ``a.*.example.test``:
        # partial-label and non-leftmost wildcards are not honoured.
        return False
    if len(labels) < 3:  # noqa: PLR2004 - ``*.test`` would cover a whole TLS suffix
        return False
    host_labels = host.split(".")
    if len(host_labels) != len(labels):
        return False
    return host_labels[1:] == labels[1:]


def hostname_matches(host: str, summary: CertificateSummary) -> bool:
    """Does the certificate cover this host?

    The SANs decide. The subject CN is consulted only when there are no DNS
    SANs at all, which is what browsers settled on and what the remaining
    certificates without SANs require.
    """
    if any(name_matches(host, name) for name in summary.subject_alt_names):
        return True
    if summary.subject_alt_names:
        return False
    return bool(summary.subject_common_name) and name_matches(host, summary.subject_common_name or "")


# --------------------------------------------------------------------------- #
# the findings
# --------------------------------------------------------------------------- #


def certificate_findings(
    summary: CertificateSummary | None,
    *,
    host: str,
    now: datetime,
    verified: bool = True,
    verification_error: str | None = None,
) -> tuple[Finding, ...]:
    """Every problem visible in a certificate summary.

    ``verified`` is OpenSSL's verdict from a verifying handshake, and it
    outranks everything computed here: this module can tell an operator *why* a
    chain was rejected, but it never overrules the rejection, and it never
    declares a chain good that OpenSSL refused.

    Confidence is ``CONFIRMED`` for the facts read straight off the
    certificate — a date is a date — and ``INDICATED`` for the inferences, such
    as reading a self-issued certificate as untrusted.
    """
    if summary is None:
        return ()

    findings: list[Finding] = []
    remaining = summary.days_remaining(now)

    # -- the validity window ------------------------------------------------ #
    if summary.not_after is not None and summary.not_after <= now:
        findings.append(
            _finding(
                "certificate_expired",
                "The certificate expired, so clients refuse the connection before "
                "any request is sent. A site-side TLS problem, not a decision about "
                "this client.",
                f"not_after {summary.not_after.isoformat()}, {abs(remaining or 0)} days ago",
                remediation=NEVER_DISABLE,
            )
        )
    elif remaining is not None and timedelta(days=remaining) < EXPIRING_SOON:
        findings.append(
            _finding(
                "certificate_expiring",
                "The certificate expires soon. Nothing is wrong yet; retrieval will "
                "start failing when it lapses.",
                f"not_after {summary.not_after.isoformat() if summary.not_after else '?'}, "
                f"{remaining} days left",
                severity=Severity.WARNING,
                remediation=REPORT_TO_OWNER,
            )
        )

    if summary.not_before is not None and summary.not_before > now:
        findings.append(
            _finding(
                "certificate_not_yet_valid",
                "The certificate is not valid yet. On a well-run site this usually "
                "means our own clock is wrong, not theirs.",
                f"not_before {summary.not_before.isoformat()}",
                remediation=CHECK_THE_CLOCK,
            )
        )

    # -- does it cover the host we asked for? ------------------------------- #
    if not hostname_matches(host, summary):
        names = ", ".join(summary.subject_alt_names[:5]) or (summary.subject_common_name or "none")
        findings.append(
            _finding(
                "certificate_hostname_mismatch",
                f"The certificate does not cover {host}, so this client refuses the "
                "connection. Not an access decision about us.",
                f"asked for {host}; certificate names {names}",
                remediation=CHECK_THE_URL,
            )
        )

    # -- who issued it ------------------------------------------------------ #
    if summary.self_signed:
        findings.append(
            _finding(
                "certificate_self_signed",
                "The certificate is self-issued, so no public CA vouches for it and "
                "clients reject it by default.",
                f"issuer {summary.issuer or '?'} equals its own subject",
                confidence=Confidence.INDICATED,
                remediation=NEVER_DISABLE,
            )
        )
    elif not verified and not findings:
        # Only when nothing above explains the refusal.
        #
        # ``certificate_chain_untrusted`` is the finding for "OpenSSL said no
        # and the certificate itself looks fine" — a missing intermediate, a
        # private CA, a proxy intercepting TLS. An expired certificate is also
        # unverified, and adding this finding beside ``certificate_expired``
        # reads as two problems where there is one, sending an operator to look
        # for a proxy that is not there.
        #
        # Found by ``test_the_four_failures_are_told_apart``: the four fixtures
        # have to produce four *distinct* answers, and this branch made two of
        # them overlap.
        findings.append(
            _finding(
                "certificate_chain_untrusted",
                "This client could not build a trusted chain: a missing intermediate, "
                "a private CA, or a proxy intercepting TLS on this network.",
                f"verification failed: {(verification_error or 'no reason given')[:160]}",
                confidence=Confidence.INDICATED,
                remediation=LOOK_FOR_INTERCEPTION,
            )
        )

    return tuple(findings)


def tls_session_findings(
    *,
    negotiated_version: str | None,
    alpn: str | None,
    verified: bool,
) -> tuple[Finding, ...]:
    """What the session itself says, apart from the certificate.

    CF-12: the handshake, protocol and ALPN are *reported*. Nothing here
    negotiates down to reach a server, retries with a weaker protocol, or
    presents a TLS fingerprint other than the one the configured client has.
    An outdated protocol is a finding about the site.
    """
    findings: list[Finding] = []

    if negotiated_version is not None and negotiated_version not in MODERN_TLS:
        findings.append(
            _finding(
                "tls_outdated_protocol",
                f"The origin negotiated {negotiated_version}, which is outdated. "
                "Reported, not worked around: this client does not offer a weaker "
                "protocol to reach a server.",
                f"negotiated {negotiated_version}, expected one of {sorted(MODERN_TLS)}",
                severity=Severity.WARNING,
                basis=EvidenceBasis.TLS_CERTIFICATE,
                remediation=REPORT_TO_OWNER,
            )
        )

    if verified and negotiated_version is not None:
        findings.append(
            _finding(
                "tls_verified",
                "The handshake completed and the certificate verified, so a failure "
                "to read robots.txt here is not a TLS problem.",
                f"{negotiated_version}, ALPN {alpn or 'none'}",
                severity=Severity.INFO,
            )
        )

    return tuple(findings)
