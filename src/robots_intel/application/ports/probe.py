"""The active network probe port — DNS, TCP, TLS, and nothing above them.

CF-08 in ``docs/AUDIT.md`` §5.2. One implementation,
``infrastructure.network.probe.SocketNetworkProbe``.

**This port sends no HTTP.** It is the strongest scope guarantee in the system,
stronger than ``RetrievalPolicy``: a probe opens a TCP connection, completes a
TLS handshake, reads the certificate the server presented, and closes. It never
writes a request line, so there is no URL for it to get wrong and no page it
could fetch by accident. ``tests/nocrawl/test_probe_sends_no_request.py``
asserts the server received zero bytes of application data.

**When it may run** is a domain rule, not this port's choice:
``domain.diagnostics.network.should_probe`` allows it only after the four
statuses that mean no HTTP answer arrived. After a 403, a challenge or a 404
the origin has already answered, and a probe would be an extra connection
asking a question that was answered.

**What it returns about TLS.** A certificate *summary* and OpenSSL's verdict,
never the certificate. Where a verifying handshake fails, the probe may repeat
the handshake without verification **solely to read the certificate and report
why verification failed** — and it records ``verified=False`` when it does.
That connection is used for nothing else and is closed immediately. Retrieval
never does this: there is no setting, anywhere, that turns verification off for
a fetch (``docs/AUDIT.md`` CF-12).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from robots_intel.domain.diagnostics.certificates import CertificateSummary
from robots_intel.domain.status import NetworkFailureClass

__all__ = [
    "DnsResult",
    "NetworkProbe",
    "ProbeRequest",
    "ProbeResult",
    "TcpResult",
    "TlsResult",
]


@dataclass(frozen=True, slots=True)
class ProbeRequest:
    """One origin to probe. A host and a port, never a path.

    There is no path field, and that is the point: this type cannot express
    "probe this page".
    """

    host: str
    port: int
    use_tls: bool
    timeout_seconds: float = 5.0
    correlation_id: str = ""


@dataclass(frozen=True, slots=True)
class DnsResult:
    """What the resolver said."""

    resolved: bool
    addresses: tuple[str, ...] = field(default_factory=tuple)
    elapsed_ms: float | None = None
    error: str | None = None
    failure: NetworkFailureClass | None = None
    literal: bool = False
    """The host was already an IP address, so no resolution was needed."""


@dataclass(frozen=True, slots=True)
class TcpResult:
    """Whether a connection opened, and to which address."""

    connected: bool
    address: str | None = None
    port: int | None = None
    elapsed_ms: float | None = None
    error: str | None = None
    failure: NetworkFailureClass | None = None


@dataclass(frozen=True, slots=True)
class TlsResult:
    """The handshake, and a summary of what the server presented.

    ``verified`` is OpenSSL's verdict from the *verifying* handshake. When it is
    false, ``certificate`` may still be populated from a second, non-verifying
    handshake made only to read it — ``read_without_verifying`` records that,
    so no reader can mistake the summary for a verified one.
    """

    completed: bool
    verified: bool = False
    negotiated_version: str | None = None
    cipher: str | None = None
    alpn: str | None = None
    certificate: CertificateSummary | None = None
    verification_error: str | None = None
    read_without_verifying: bool = False
    elapsed_ms: float | None = None
    error: str | None = None
    failure: NetworkFailureClass | None = None


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """Where it got to, and what it found. Never raises; failure is data.

    The stages run in order and stop at the first failure, because each needs
    the one before it. ``reached`` names the furthest stage that succeeded,
    which is the single most useful line in a diagnosis: "DNS resolved, TCP
    connected, TLS failed" says where to look.
    """

    host: str
    port: int
    dns: DnsResult
    tcp: TcpResult | None = None
    tls: TlsResult | None = None

    @property
    def reached(self) -> str:
        if self.tls is not None and self.tls.completed:
            return "tls"
        if self.tcp is not None and self.tcp.connected:
            return "tcp"
        if self.dns.resolved:
            return "dns"
        return "nothing"

    @property
    def failure(self) -> NetworkFailureClass | None:
        """The first failure, from the earliest stage that has one."""
        for stage in (self.dns, self.tcp, self.tls):
            if stage is not None and stage.failure is not None:
                return stage.failure
        return None


@runtime_checkable
class NetworkProbe(Protocol):
    """Open a connection to find out where it breaks. Sends no HTTP."""

    async def probe(self, request: ProbeRequest) -> ProbeResult:
        """Run DNS, then TCP, then TLS, stopping at the first failure.

        Never raises for a network condition: every failure is recorded in the
        result, because a diagnosis that threw would have nothing to report.
        """
        ...
