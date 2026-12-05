"""What is known about this system's own address, and what that can explain.

CF-44 in ``docs/AUDIT.md``, reimplemented from
``cloudflare-master-agent/src/diagnostics/ip.js`` (``ipBasics``,
``normalizeProvider``, ``IpIntelligence.analyze``).

The rule the legacy module got right and this one keeps: **"don't know" is an
answer.** With no provider configured — the default — the report says the
address's reputation and hosting class are unknown, in a finding, rather than
leaving the fields blank for a reader to fill with a guess.

Two kinds of fact, never mixed:

* **asserted by the provider** — copied from its answer and attributed to it.
  A reputation number is the provider's scale, not any CDN's score;
* **inferred here** — "the network name looks like a hosting company" — always
  ``POSSIBLE`` and labelled as inferred.

It reports; it never changes the address. No recommendation here or anywhere
proposes a different network origin.

Pure: ``ipaddress`` is arithmetic on strings. The lookup is an application port.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.status import Confidence, EvidenceBasis, Severity

__all__ = [
    "HIGH_REPUTATION_RISK",
    "MODULE",
    "IpBasics",
    "IpRecord",
    "IpReport",
    "ip_basics",
    "ip_findings",
    "normalise_provider_record",
]

MODULE: Final = "ip_intelligence"

HIGH_REPUTATION_RISK: Final = 50
"""A provider reputation value at or above this is reported as a warning. The
legacy threshold, on the provider's own scale."""

HOSTING_HINTS: Final = re.compile(
    r"amazon|aws|google cloud|google llc|microsoft|azure|digitalocean|ovh|hetzner|linode|akamai|"
    r"vultr|oracle|alibaba|tencent|contabo|scaleway|leaseweb|choopa|m247|datacamp|hosting|"
    r"\bcloud\b|data ?cent(?:er|re)|\bservers?\b",
    re.IGNORECASE,
)
"""Words in a network name that suggest a hosting company. An inference, never
more than ``POSSIBLE``."""

_ASN: Final = re.compile(r"AS(\d+)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class IpBasics:
    ip: str | None
    version: int | None
    private: bool | None


def ip_basics(value: str | None) -> IpBasics:
    """Parse an address. Not an address is ``IpBasics(None, None, None)``, not an error."""
    try:
        address = ipaddress.ip_address((value or "").strip())
    except ValueError:
        return IpBasics(None, None, None)
    private = address.is_private or address.is_loopback or address.is_link_local or address.is_reserved
    if address.version == 4:  # noqa: PLR2004 - the IP version, not a magic number
        private = private or address in ipaddress.ip_network("100.64.0.0/10")
    return IpBasics(str(address), address.version, private)


@dataclass(frozen=True, slots=True)
class IpRecord:
    """One provider's answer, normalised. Every field is the provider's claim."""

    asn: str | None = None
    as_name: str | None = None
    isp: str | None = None
    country: str | None = None
    region: str | None = None
    hosting: bool | None = None
    relay: bool | None = None
    """The provider's "proxy" or "VPN" flag: traffic relayed from elsewhere."""
    reputation: float | None = None


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _flag(raw: Mapping[str, object], key: str) -> bool | None:
    direct = raw.get(key)
    if isinstance(direct, bool):
        return direct
    privacy = raw.get("privacy")
    if isinstance(privacy, Mapping):
        nested = privacy.get(key)
        if isinstance(nested, bool):
            return nested
    return None


def normalise_provider_record(raw: Mapping[str, object]) -> IpRecord:
    """The many shapes IP-information services answer in, as one record."""
    asn_field = raw.get("asn")
    asn_map: Mapping[str, object] = asn_field if isinstance(asn_field, Mapping) else {}
    asn_source = asn_map.get("asn", asn_field) if asn_map else asn_field
    if isinstance(asn_source, bool):
        asn_source = None
    candidates = (asn_source, raw.get("as"), raw.get("org"))
    asn: str | None = None
    for candidate in candidates:
        if isinstance(candidate, int):
            asn = f"AS{candidate}"
            break
        if isinstance(candidate, str) and (match := _ASN.search(candidate)):
            asn = f"AS{match.group(1)}"
            break
    org = _text(raw.get("org"))
    as_name = (
        _text(asn_map.get("name"))
        or _text(raw.get("as_name"))
        or _text(raw.get("asname"))
        or (_ASN.sub("", org).strip() or None if org else None)
    )
    company = raw.get("company")
    isp = (
        _text(raw.get("isp"))
        or (_text(company.get("name")) if isinstance(company, Mapping) else None)
        or _text(asn_map.get("name"))
    )
    reputation_raw = raw.get("reputation", raw.get("abuse_score"))
    reputation = (
        float(reputation_raw)
        if isinstance(reputation_raw, int | float) and not isinstance(reputation_raw, bool)
        else None
    )
    return IpRecord(
        asn=asn,
        as_name=as_name,
        isp=isp,
        country=_text(raw.get("country_code")) or _text(raw.get("countryCode")) or _text(raw.get("country")),
        region=_text(raw.get("region")) or _text(raw.get("regionName")),
        hosting=_flag(raw, "hosting"),
        relay=_flag(raw, "proxy"),
        reputation=reputation,
    )


@dataclass(frozen=True, slots=True)
class IpReport:
    """Everything the run knows about its address, and from whom."""

    ip: str | None
    provider: str
    source: str = ""
    """How the address became known: configured by the operator, or none."""
    lookup_error: str | None = None
    record: IpRecord | None = None
    cached: bool = False

    @property
    def basics(self) -> IpBasics:
        return ip_basics(self.ip)


def _finding(
    code: str,
    summary: str,
    evidence: str,
    *,
    severity: Severity = Severity.INFO,
    confidence: Confidence = Confidence.INDICATED,
    remediation: str | None = None,
) -> Finding:
    return Finding(
        module=MODULE,
        code=code,
        severity=severity,
        confidence=confidence,
        basis=EvidenceBasis.IP_INTELLIGENCE,
        summary=summary,
        evidence=evidence[:200],
        remediation=remediation,
    )


ASK_THE_OWNER: Final = "If access is refused, ask the site owner for authorised access."


def ip_findings(report: IpReport, *, geographic_restriction: bool = False) -> tuple[Finding, ...]:
    """What the report can and cannot say, as findings. Unknown is a finding too."""
    basics = report.basics
    if basics.ip is None:
        return (
            _finding(
                "ip_unknown",
                "This system's public address is not configured, so address-based causes cannot be assessed.",
                "no egress address",
                confidence=Confidence.CONFIRMED,
            ),
        )
    found: list[Finding] = []
    if basics.private:
        found.append(
            _finding(
                "ip_private",
                "A private or local address: websites see the public address after translation.",
                basics.ip,
                confidence=Confidence.CONFIRMED,
            )
        )
    record = report.record
    if record is None:
        found.append(
            _finding(
                "ip_lookup_unavailable",
                "No IP information is available; reputation and hosting class are unknown, not guessed.",
                f"{report.provider}: {report.lookup_error or 'no answer'}",
                confidence=Confidence.CONFIRMED,
            )
        )
        return tuple(found)
    who = report.source or report.provider
    if record.hosting is True:
        found.append(
            _finding(
                "ip_hosting",
                f"{who} classifies this address as hosting or data-centre. Many sites restrict such traffic.",
                record.as_name or record.asn or basics.ip,
                severity=Severity.WARNING,
                remediation=ASK_THE_OWNER,
            )
        )
    elif record.hosting is None and HOSTING_HINTS.search(f"{record.as_name or ''} {record.isp or ''}"):
        found.append(
            _finding(
                "ip_hosting_inferred",
                "The network name suggests a hosting company — inferred from the name only, not asserted.",
                record.as_name or record.isp or "",
                severity=Severity.WARNING,
                confidence=Confidence.POSSIBLE,
            )
        )
    if record.relay is True:
        found.append(
            _finding(
                "ip_relay",
                f"{who} flags this address as a relay or VPN exit.",
                basics.ip,
                severity=Severity.WARNING,
                remediation=ASK_THE_OWNER,
            )
        )
    if record.reputation is not None:
        risky = record.reputation >= HIGH_REPUTATION_RISK
        found.append(
            _finding(
                "ip_reputation" if risky else "ip_reputation_value",
                f"Reputation value as reported by {who}, on its own scale. Not any CDN's score.",
                f"{record.reputation:g}",
                severity=Severity.WARNING if risky else Severity.INFO,
            )
        )
    if record.country:
        place = f"{record.country}{f' / {record.region}' if record.region else ''}"
        found.append(
            _finding(
                "ip_country" if geographic_restriction else "ip_location",
                (
                    "The site shows a location restriction; this is where the request appears to come from."
                    if geographic_restriction
                    else "Apparent location of this address."
                ),
                place,
                severity=Severity.WARNING if geographic_restriction else Severity.INFO,
                remediation="Ask the site owner for access from this location."
                if geographic_restriction
                else None,
            )
        )
    return tuple(found)
