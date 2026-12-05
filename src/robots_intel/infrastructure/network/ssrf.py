"""The SSRF guard.

A URL this system is asked to fetch comes from an operator's input file, and a
redirect target comes from the server being analysed. Neither is trusted. The
guard answers one question — may we open a connection to this address? — and it
answers it about a *resolved IP*, not about a hostname, because a hostname is
not an address and a name that resolved safely a second ago can resolve
elsewhere now.

Three defences, and each matters for a different attack:

1. **Resolve once, then pin.** The IP the guard approved is the IP the adapter
   connects to. Resolving again at connect time is the DNS-rebinding hole: the
   check passes on a public address and the connection lands on
   ``169.254.169.254``.
2. **Re-check every hop.** A public origin may redirect to ``http://localhost``
   or to a cloud metadata endpoint. A guard applied only to the first request is
   not a guard.
3. **Judge the parsed address, never the text.** ``2130706433``,
   ``0x7f.0.0.1``, ``[::ffff:127.0.0.1]`` and ``127.1`` are all loopback.
   Comparing strings against a blocklist of ``"127.0.0.1"`` catches none of
   them, so every candidate goes through ``ipaddress`` first.

The private ranges are allowed only when ``retrieval.allow_private_addresses``
is set, which exists for the local fixture server and which ``Settings`` refuses
to accept in production.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final

from robots_intel.domain.errors import HostResolutionError, SsrfBlockedError

type ResolveFn = Callable[[str, int | None], Sequence[str]]
"""Turns a hostname into the addresses it resolves to.

Injected so a test can state what DNS returns rather than depending on the
network, and so the rebinding defence is testable at all.
"""

__all__ = [
    "BLOCKED_RANGES",
    "AddressDecision",
    "ResolveFn",
    "SsrfGuard",
    "classify_address",
    "parse_address",
]

BLOCKED_RANGES: Final[tuple[tuple[str, str], ...]] = (
    # IPv4
    ("0.0.0.0/8", "this network, and the unspecified address"),
    ("10.0.0.0/8", "private (RFC 1918)"),
    ("100.64.0.0/10", "carrier-grade NAT (RFC 6598)"),
    ("127.0.0.0/8", "loopback"),
    ("169.254.0.0/16", "link-local, including cloud instance metadata"),
    ("172.16.0.0/12", "private (RFC 1918)"),
    ("192.0.0.0/24", "IETF protocol assignments"),
    ("192.0.2.0/24", "documentation (TEST-NET-1)"),
    ("192.88.99.0/24", "6to4 relay anycast (deprecated)"),
    ("192.168.0.0/16", "private (RFC 1918)"),
    ("198.18.0.0/15", "benchmarking (RFC 2544)"),
    ("198.51.100.0/24", "documentation (TEST-NET-2)"),
    ("203.0.113.0/24", "documentation (TEST-NET-3)"),
    ("224.0.0.0/4", "multicast"),
    ("240.0.0.0/4", "reserved"),
    ("255.255.255.255/32", "broadcast"),
    # IPv6
    ("::/128", "unspecified"),
    ("::1/128", "loopback"),
    ("64:ff9b::/96", "NAT64 (RFC 6052)"),
    ("100::/64", "discard-only"),
    ("2001:db8::/32", "documentation"),
    ("2002::/16", "6to4"),
    ("fc00::/7", "unique local addresses"),
    ("fe80::/10", "link-local"),
    ("ff00::/8", "multicast"),
)
"""Ranges that must never be connected to.

The documentation ranges (``192.0.2.0/24``, ``198.51.100.0/24``,
``203.0.113.0/24``, ``2001:db8::/32``) are in the list because they are not
routable: a real origin never resolves to one, and a *test* fixture that points
at one would otherwise look like a working retrieval.
"""

_BLOCKED: Final = tuple((ipaddress.ip_network(cidr), reason) for cidr, reason in BLOCKED_RANGES)

METADATA_ADDRESSES: Final = frozenset(
    {
        ipaddress.ip_address("169.254.169.254"),  # AWS, Azure, GCP, DigitalOcean
        ipaddress.ip_address("169.254.170.2"),  # AWS ECS task metadata
        ipaddress.ip_address("fd00:ec2::254"),  # AWS IMDS over IPv6
        ipaddress.ip_address("100.100.100.200"),  # Alibaba Cloud
    }
)
"""Named explicitly so the log says "cloud metadata" rather than "link-local"."""

IPV4_PARTS: Final = 4
MAX_OCTET: Final = 0xFF
MAX_IPV4: Final = 0xFFFFFFFF

ALLOWED_PORTS: Final = frozenset({80, 443, 8080, 8443})
"""HTTP(S) ports only. A robots.txt does not live on port 22 or 6379."""

UNPRIVILEGED_PORT_FLOOR: Final = 1024
"""With ``allow_private`` set, ports at or above this are also allowed.

Found by running the thin slice: the local fixture server binds an **ephemeral**
port, so every test of a real retrieval was refused by the port check before it
reached a socket.

The widening is tied to ``allow_private`` and to nothing else. That switch
already means "this is a local, non-production environment" — ``Settings``
refuses it in production — and where it is set, loopback is reachable anyway, so
permitting the port a test server happens to land on adds no target that was not
already open. Ports **below** 1024 stay restricted to the four above whatever
the switch says, which is what keeps the relaxation away from SSH, SMTP, SMB and
the rest of the privileged range.
"""


@dataclass(frozen=True, slots=True)
class AddressDecision:
    """Why an address was allowed or refused, kept for the evidence record."""

    address: str
    allowed: bool
    reason: str

    def __str__(self) -> str:
        verdict = "allowed" if self.allowed else "blocked"
        return f"{self.address} {verdict}: {self.reason}"


def parse_address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse a host as an IP literal, in any form a resolver would accept.

    Returns ``None`` for something that is not an address at all — a real
    hostname — which the caller must then resolve.

    ``127.1``, ``2130706433`` and ``0x7f000001`` are all loopback to the
    operating system and none of them parses as an IPv4 address under
    ``ipaddress``, so they are expanded here. Missing this is how a blocklist of
    dotted-quad strings gets walked straight past.
    """
    candidate = text.strip().strip("[]")
    if not candidate:
        return None
    candidate = candidate.partition("%")[0]  # drop an IPv6 zone index

    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        pass

    expanded = _expand_shorthand_ipv4(candidate)
    if expanded is None:
        return None
    try:
        return ipaddress.ip_address(expanded)
    except ValueError:  # pragma: no cover - _expand_shorthand_ipv4 validates
        return None


def _expand_shorthand_ipv4(  # noqa: PLR0911 - a parser: every malformed shape returns None
    candidate: str,
) -> int | None:
    """Expand the legacy ``inet_aton`` forms to a packed integer.

    Accepted by every resolver and by ``socket``: a bare integer
    (``2130706433``), hex or octal parts (``0x7f.0.0.1``, ``0177.0.0.1``), and
    fewer than four parts (``127.1`` means ``127.0.0.1``).
    """
    parts = candidate.split(".")
    if len(parts) > IPV4_PARTS:
        return None

    values: list[int] = []
    for part in parts:
        if not part:
            return None
        try:
            value = int(part, 0) if part.lower().startswith(("0x", "0o")) else int(part, 10)
            if part.startswith("0") and len(part) > 1 and part.isdigit():
                value = int(part, 8)
        except ValueError:
            return None
        if value < 0:
            return None
        values.append(value)

    if len(values) == 1:
        return values[0] if values[0] <= MAX_IPV4 else None

    *leading, last = values
    if any(value > MAX_OCTET for value in leading):
        return None
    remaining_bytes = IPV4_PARTS - len(leading)
    if last >= 1 << (8 * remaining_bytes):
        return None

    packed = 0
    for value in leading:
        packed = (packed << 8) | value
    return (packed << (8 * remaining_bytes)) | last


def classify_address(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_private: bool = False,
) -> AddressDecision:
    """Decide one resolved address. Pure: no DNS, no sockets, no clock."""
    text = str(address)

    if address in METADATA_ADDRESSES:
        # Always refused, even with allow_private: a fixture server never needs
        # the metadata endpoint, and an attacker always does.
        return AddressDecision(text, allowed=False, reason="cloud instance metadata endpoint")

    mapped = _unwrap_ipv4(address)
    if mapped is not None:
        inner = classify_address(mapped, allow_private=allow_private)
        if not inner.allowed:
            return AddressDecision(text, allowed=False, reason=f"IPv4-mapped IPv6 address: {inner.reason}")

    for network, reason in _BLOCKED:
        if address.version != network.version:
            continue
        if address in network:
            if allow_private and _is_local_fixture_range(network):
                return AddressDecision(
                    text, allowed=True, reason=f"{reason}, permitted by allow_private_addresses"
                )
            return AddressDecision(text, allowed=False, reason=reason)

    if not address.is_global:
        return AddressDecision(text, allowed=False, reason="not a globally routable address")

    return AddressDecision(text, allowed=True, reason="globally routable")


def _unwrap_ipv4(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | None:
    """The embedded IPv4 address of an IPv4-mapped or 6to4 IPv6 address."""
    if isinstance(address, ipaddress.IPv6Address):
        return address.ipv4_mapped or address.sixtofour
    return None


def _is_local_fixture_range(network: ipaddress.IPv4Network | ipaddress.IPv6Network) -> bool:
    """Which blocked ranges ``allow_private_addresses`` may open up.

    Loopback and RFC 1918 only — where a local fixture server actually lives.
    It never opens the metadata, multicast, broadcast or reserved ranges, so the
    test switch cannot become an exploit if it is ever left on.
    """
    return str(network) in {
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    }


@dataclass(slots=True)
class SsrfGuard:
    """Resolves a host once and approves the addresses an adapter may use.

    ``resolver`` is injected so tests can state what DNS returns instead of
    depending on the network, and so a future adapter can share a cache.
    """

    allow_private: bool = False
    resolver: ResolveFn | None = None
    decisions: list[AddressDecision] = field(default_factory=list)

    def check_literal(self, host: str, *, port: int | None = None) -> tuple[str, ...]:
        """Approve a host given as an IP literal. Returns the pinned address.

        Raises ``SsrfBlockedError`` if the literal is not an address at all: the
        caller must not silently fall back to resolving it.
        """
        self._check_port(host, port)
        address = parse_address(host)
        if address is None:
            raise SsrfBlockedError(host, host, reason="not an IP address")
        decision = classify_address(address, allow_private=self.allow_private)
        self.decisions.append(decision)
        if not decision.allowed:
            raise SsrfBlockedError(host, str(address), reason=decision.reason)
        return (str(address),)

    def resolve_and_check(self, host: str, *, port: int | None = None) -> tuple[str, ...]:
        """Resolve a hostname once and return every address that passed.

        **All** addresses must pass, not merely one. A name with one public and
        one loopback address is a rebinding attempt, and picking the public one
        would make it work.
        """
        self._check_port(host, port)
        literal = parse_address(host)
        if literal is not None:
            return self.check_literal(host, port=port)

        resolved = self._resolve(host, port)
        if not resolved:
            raise HostResolutionError(host, "-", reason="did not resolve to any address")

        approved: list[str] = []
        for text in resolved:
            address = parse_address(text)
            if address is None:  # pragma: no cover - a resolver returns addresses
                raise SsrfBlockedError(host, text, reason="the resolver returned a non-address")
            decision = classify_address(address, allow_private=self.allow_private)
            self.decisions.append(decision)
            if not decision.allowed:
                raise SsrfBlockedError(host, str(address), reason=decision.reason)
            approved.append(str(address))
        return tuple(dict.fromkeys(approved))

    def check_pinned(self, host: str, pinned: Sequence[str]) -> None:
        """Re-assert that the addresses an adapter is about to use are approved.

        Called immediately before connecting. If a connection is being made to
        an address this guard never approved, that is a bug in the adapter and
        it stops here rather than reaching the network.
        """
        allowed = {decision.address for decision in self.decisions if decision.allowed}
        for text in pinned:
            address = parse_address(text)
            if address is None or str(address) not in allowed:
                raise SsrfBlockedError(host, text, reason="never approved by the SSRF guard")

    def _check_port(self, host: str, port: int | None) -> None:
        if port is None or self._port_allowed(port):
            return
        allowed = f"only {sorted(ALLOWED_PORTS)} are allowed"
        if self.allow_private:
            allowed = (
                f"only {sorted(ALLOWED_PORTS)} and ports at or above "
                f"{UNPRIVILEGED_PORT_FLOOR} are allowed while private addresses are permitted"
            )
        raise SsrfBlockedError(host, f"port {port}", reason=f"not an HTTP(S) port; {allowed}")

    def _port_allowed(self, port: int) -> bool:
        if port in ALLOWED_PORTS:
            return True
        return self.allow_private and port >= UNPRIVILEGED_PORT_FLOOR

    def _resolve(self, host: str, port: int | None) -> tuple[str, ...]:
        if self.resolver is not None:
            return tuple(self.resolver(host, port))
        try:
            infos = socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise HostResolutionError(host, "-", reason=f"did not resolve: {exc}") from exc
        return tuple(dict.fromkeys(str(info[4][0]) for info in infos))
