"""What the active probe found, as findings the root-cause analyser can weigh.

The probe itself is infrastructure (``infrastructure/network/probe.py``) and
its result type is an application port (``application/ports/probe.py``), so
neither may be imported here. ``ProbeEvidence`` is the part of that result a
diagnosis needs — how far the connection got and where it stopped — and the use
case that ran the probe builds it. CF-45.

A successful stage is evidence *against* a cause as much as a failed stage is
evidence for one: "DNS resolved" is the most useful contradiction a report can
print under a DNS hypothesis, and the legacy analyser's contradictions came
from exactly these three facts (``diagnostics/rootcause.js``).

Pure: no I/O, no clock.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.status import Confidence, EvidenceBasis, NetworkFailureClass, Severity

__all__ = ["MODULE", "STAGES", "ProbeEvidence", "probe_findings"]

MODULE: Final = "probe"

Stage = Literal["nothing", "dns", "tcp", "tls"]

STAGES: Final[tuple[Stage, ...]] = ("nothing", "dns", "tcp", "tls")
"""In order. ``reached`` is the furthest one that succeeded."""

EVIDENCE_LIMIT: Final = 200


@dataclass(frozen=True, slots=True)
class ProbeEvidence:
    """How far a DNS → TCP → TLS probe of the origin's host and port got.

    ``tls_attempted`` is false for a plain-HTTP origin, where stopping at
    ``tcp`` is success rather than failure. ``tls_verified`` is OpenSSL's
    verdict on the verifying handshake; ``None`` when no handshake ran.
    """

    host: str
    port: int
    reached: Stage
    failure: NetworkFailureClass | None = None
    error: str | None = None
    tls_attempted: bool = True
    tls_verified: bool | None = None

    def __post_init__(self) -> None:
        if self.reached not in STAGES:
            msg = f"unknown probe stage {self.reached!r}; expected one of {STAGES}"
            raise ValueError(msg)

    def got_past(self, stage: Stage) -> bool:
        return STAGES.index(self.reached) >= STAGES.index(stage)


def _finding(code: str, summary: str, evidence: str, *, failed: bool) -> Finding:
    return Finding(
        module=MODULE,
        code=code,
        severity=Severity.ERROR if failed else Severity.INFO,
        # What the probe saw is a direct observation; a failure is still only
        # INDICATED, because one failed connection can be transient.
        confidence=Confidence.INDICATED if failed else Confidence.CONFIRMED,
        basis=EvidenceBasis.DNS if code.startswith("probe_dns") else EvidenceBasis.ADAPTER_ERROR,
        summary=summary,
        evidence=evidence[:EVIDENCE_LIMIT],
    )


def probe_findings(evidence: ProbeEvidence) -> tuple[Finding, ...]:
    """One finding per stage the probe attempted, success or failure."""
    where = f"{evidence.host}:{evidence.port}"
    detail = f"{where}: {evidence.error}" if evidence.error else where
    found: list[Finding] = []

    if not evidence.got_past("dns"):
        found.append(_finding("probe_dns_failed", "The host name did not resolve.", detail, failed=True))
        return tuple(found)
    found.append(_finding("probe_dns_resolved", "The host name resolved.", where, failed=False))

    if not evidence.got_past("tcp"):
        found.append(
            _finding("probe_tcp_failed", "A TCP connection to the origin did not open.", detail, failed=True)
        )
        return tuple(found)
    found.append(
        _finding("probe_tcp_connected", "A TCP connection to the origin opened.", where, failed=False)
    )

    if not evidence.tls_attempted:
        return tuple(found)
    if not evidence.got_past("tls"):
        found.append(_finding("probe_tls_failed", "The TLS handshake did not complete.", detail, failed=True))
    elif evidence.tls_verified:
        found.append(
            _finding(
                "probe_tls_verified",
                "The TLS handshake completed and the certificate verified.",
                where,
                failed=False,
            )
        )
    else:
        found.append(
            _finding(
                "probe_tls_unverified",
                "The TLS handshake completed but the certificate did not verify.",
                detail,
                failed=True,
            )
        )
    return tuple(found)
