"""Where this system's requests leave from, checked before and during a run (ADR 0030).

For legitimate regional availability testing: an operator who connects a system VPN
(Turbo VPN, say, which has no documented command line) to test what an origin serves
to one region can require that region, and a run then refuses to send anything
unless the region is verified, and stops sending if the tunnel goes down.

This is **detection and reporting only**. Nothing here connects, switches or rotates
a VPN or a proxy, and a region requirement is never a reaction to a refusal: a
geographic block is still answered with ``NO_LOCATION_WORKAROUND`` (ADR 0010), and the
ladder still stops on it. The egress address is the operator's configured
``diagnostics.egress_ip`` (ADR 0014: configured, never discovered), so the country
check verifies the address the operator *says* is in use; the tunnel-interface check
is what notices a disconnection.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

__all__ = [
    "NOT_VPN_MARKERS",
    "TUNNEL_MARKERS",
    "EgressAssessment",
    "EgressStatus",
    "TunnelInterface",
    "assess_egress",
    "is_tunnel",
]


class EgressStatus(StrEnum):
    NOT_CHECKED = "not_checked"
    """No region or tunnel is required: requests are sent as configured."""
    VERIFIED = "verified"
    MISMATCH = "mismatch"
    """The provider places the configured egress address outside the required country."""
    UNKNOWN = "unknown"
    """The country could not be established (no address configured, provider failed)."""
    DISCONNECTED = "disconnected"
    """A tunnel is required and no tunnel interface is up."""


TUNNEL_MARKERS: tuple[str, ...] = (
    "tap-windows",
    "tap adapter",
    "wintun",
    "wireguard",
    "openvpn",
    "tun2socks",
    "vpn",
    "tunnel",
    "virtual private",
)
"""Lower-case substrings of an adapter's name or description that mark a VPN tunnel."""


NOT_VPN_MARKERS: tuple[str, ...] = ("teredo", "isatap", "6to4", "ip-https", "loopback")
"""IPv6 transition and loopback pseudo-interfaces: called tunnels, never a VPN egress."""


def is_tunnel(name: str, description: str) -> bool:
    text = f"{name} {description}".lower()
    if any(marker in text for marker in NOT_VPN_MARKERS):
        return False
    return any(marker in text for marker in TUNNEL_MARKERS)


@dataclass(frozen=True, slots=True)
class TunnelInterface:
    name: str
    description: str
    up: bool


@dataclass(frozen=True, slots=True)
class EgressAssessment:
    status: EgressStatus
    reason: str
    required_country: str | None = None
    observed_country: str | None = None
    egress_ip: str | None = None
    """The operator-configured address the country was asked about; never discovered."""
    provider: str = "none"
    tunnels: tuple[TunnelInterface, ...] | None = None
    """``None``: the interfaces were not inspected (off, or not possible on this platform)."""

    @property
    def allows_requests(self) -> bool:
        return self.status in (EgressStatus.NOT_CHECKED, EgressStatus.VERIFIED)

    @property
    def tunnel_up(self) -> bool | None:
        if self.tunnels is None:
            return None
        return any(t.up for t in self.tunnels)

    def as_record(self) -> dict[str, object]:
        """What a run records about its egress, without the address itself."""
        return {
            "status": str(self.status),
            "reason": self.reason,
            "required_country": self.required_country,
            "observed_country": self.observed_country,
            "provider": self.provider,
            "tunnel_up": self.tunnel_up,
        }


def assess_egress(  # noqa: PLR0911 - a decision table, one return per verdict
    *,
    required_country: str | None,
    require_tunnel: bool,
    tunnels: tuple[TunnelInterface, ...] | None,
    egress_ip: str | None,
    observed_country: str | None,
    provider: str = "none",
    lookup_error: str | None = None,
) -> EgressAssessment:
    """The verdict, from facts gathered elsewhere. Pure; fails closed when a check is required."""
    required = required_country.upper() if required_country else None
    observed = observed_country.upper() if observed_country else None

    def verdict(status: EgressStatus, reason: str) -> EgressAssessment:
        return EgressAssessment(
            status=status,
            reason=reason,
            required_country=required,
            observed_country=observed,
            egress_ip=egress_ip,
            provider=provider,
            tunnels=tunnels,
        )

    if required is None and not require_tunnel:
        return verdict(EgressStatus.NOT_CHECKED, "no egress region or tunnel is required")
    if require_tunnel:
        if tunnels is None:
            return verdict(
                EgressStatus.UNKNOWN, "a tunnel is required but the network interfaces could not be read"
            )
        if not any(t.up for t in tunnels):
            return verdict(EgressStatus.DISCONNECTED, "a tunnel is required and no VPN interface is up")
    if required is None:
        return verdict(EgressStatus.VERIFIED, "a VPN interface is up; no country is required")
    if egress_ip is None:
        return verdict(EgressStatus.UNKNOWN, "no diagnostics.egress_ip is configured to check the country of")
    if observed is None:
        why = lookup_error or "the IP-information provider gave no country"
        return verdict(EgressStatus.UNKNOWN, f"the egress country is unknown: {why}")
    if observed != required:
        return verdict(
            EgressStatus.MISMATCH, f"the configured egress address is placed in {observed}, not {required}"
        )
    return verdict(EgressStatus.VERIFIED, f"the configured egress address is placed in {required}")
