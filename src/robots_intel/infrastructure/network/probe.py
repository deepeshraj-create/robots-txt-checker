"""The active probe: DNS, then TCP, then TLS, and not one byte above them.

CF-08. Implements ``application.ports.probe.NetworkProbe``.

Three claims this module has to earn:

**It sends no HTTP.** There is no request line anywhere in this file, and the
port's ``ProbeRequest`` has no path field to carry one.
``tests/nocrawl/test_probe_sends_no_request.py`` asserts the server read zero
bytes of application data from the probe's connection — the only way to prove
an absence is to measure it at the other end.

**Every address is checked before it is used.** The SSRF guard resolves the
host and approves the addresses; the probe connects to an approved address and
to nothing else. This matters more here than in retrieval, because a probe's
whole job is to connect to things that are failing.

**Verification is never disabled for a fetch.** The verifying handshake is the
real one and its verdict is what ``verified`` reports. When it fails, the probe
makes a *second*, non-verifying handshake for the sole purpose of reading the
certificate so the report can say which problem it was — expired, wrong host,
or a chain this client cannot build. That socket is closed at once, is used for
nothing, and sets ``read_without_verifying=True`` so the summary can never be
mistaken for a verified one. Without this, every certificate problem would
report as the same opaque handshake error, which is precisely the defect
``docs/AUDIT.md`` R-09 records.

**CF-13: no trust-store workaround.** ``ssl.create_default_context()`` as it
comes. The legacy ``NODE_USE_SYSTEM_CA`` compensation (`net/tls_store.js`) is a
Node defect and is deliberately not ported (`docs/AUDIT.md` §12.1); Python's
TLS stack does not have it. A test CA is passed to a test context explicitly
and never installed process-wide.
"""

from __future__ import annotations

import asyncio
import hashlib
import socket
import ssl
import time
from dataclasses import dataclass, field
from typing import Final

from cryptography import x509
from cryptography.x509.oid import NameOID

from robots_intel.application.ports.probe import (
    DnsResult,
    ProbeRequest,
    ProbeResult,
    TcpResult,
    TlsResult,
)
from robots_intel.domain.diagnostics.certificates import CertificateSummary
from robots_intel.domain.diagnostics.network import classify_network_error
from robots_intel.domain.errors import SsrfBlockedError
from robots_intel.domain.status import NetworkFailureClass
from robots_intel.infrastructure.network.ssrf import SsrfGuard

ALPN_PROTOCOLS: Final = ("h2", "http/1.1")
"""Offered so the report can say whether the origin speaks HTTP/2.

Offered, not negotiated down to: the probe never retries with a smaller list to
please a server.
"""

MAX_SAN: Final = 20
"""How many subject alternative names are kept. A certificate may carry
thousands; a report needs enough to explain a mismatch."""


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 3)


def _describe(error: BaseException) -> str:
    """An error as a short, stable string.

    The class name is included because ``socket.timeout`` and several
    ``ssl`` errors stringify to something unhelpfully generic, and
    ``classify_network_error`` reads text.
    """
    text = str(error).strip()
    name = type(error).__name__
    return f"{name}: {text}" if text else name


def _name_attribute(name: x509.Name, oid: x509.ObjectIdentifier) -> str | None:
    values = name.get_attributes_for_oid(oid)
    if not values:
        return None
    value = values[0].value
    return value if isinstance(value, str) else value.decode("utf-8", errors="replace")


def _summarize(der: bytes | None) -> CertificateSummary | None:
    """A summary parsed from the certificate the server presented.

    ``der`` is parsed and dropped: the bytes do not leave this function, and
    ``CertificateSummary`` has no field that could hold them
    (``tests/unit/test_certificate_findings.py`` asserts that).

    Parsed with ``cryptography`` rather than read from ``ssl.getpeercert()``,
    because that dict is **empty** on a non-verifying handshake — and the
    non-verifying handshake is exactly the one whose certificate has to be
    explained. Measured, not assumed: the first version of this module read the
    dict, and every failing certificate came back with no names and no dates,
    so an expired one was reported as a hostname mismatch. ADR 0011 records why
    the dependency is a runtime one.

    A certificate that will not parse is reported as a fingerprint alone rather
    than as no certificate: "the server presented something unreadable" is a
    different fact from "the server presented nothing".
    """
    if not der:
        return None
    fingerprint = hashlib.sha256(der).hexdigest()
    try:
        certificate = x509.load_der_x509_certificate(der)
    except Exception:
        return CertificateSummary(fingerprint_sha256=fingerprint)

    names: tuple[str, ...] = ()
    try:
        san = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName)
    except x509.ExtensionNotFound:
        pass
    else:
        names = tuple(san.value.get_values_for_type(x509.DNSName))[:MAX_SAN]

    return CertificateSummary(
        subject_common_name=_name_attribute(certificate.subject, NameOID.COMMON_NAME),
        subject_alt_names=names,
        issuer_common_name=_name_attribute(certificate.issuer, NameOID.COMMON_NAME),
        issuer_organization=_name_attribute(certificate.issuer, NameOID.ORGANIZATION_NAME),
        not_before=certificate.not_valid_before_utc,
        not_after=certificate.not_valid_after_utc,
        self_signed=certificate.subject == certificate.issuer,
        fingerprint_sha256=fingerprint,
    )


@dataclass(slots=True)
class SocketNetworkProbe:
    """Probes an origin with ``socket`` and ``ssl``, off the event loop thread.

    ``guard`` is the same SSRF guard the retrieval adapters use, so a probe
    cannot reach an address a fetch could not.

    ``extra_ca_file`` exists for the TLS fixture matrix: a test CA passed to
    *this* probe's context only. It is never installed process-wide, and
    ``config.py`` does not expose it — a deployment has no way to set it.
    """

    guard: SsrfGuard
    extra_ca_file: str | None = None
    _contexts: dict[bool, ssl.SSLContext] = field(default_factory=dict, init=False)

    def _context(self, *, verify: bool) -> ssl.SSLContext:
        cached = self._contexts.get(verify)
        if cached is not None:
            return cached
        context = ssl.create_default_context()
        if self.extra_ca_file is not None:
            context.load_verify_locations(cafile=self.extra_ca_file)
        if not verify:
            # Only ever for the second, read-the-certificate handshake. No
            # retrieval path reaches this branch: ``probe`` is the only caller
            # and it passes ``verify=False`` exactly once, after a verifying
            # handshake has already failed.
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        context.set_alpn_protocols(list(ALPN_PROTOCOLS))
        self._contexts[verify] = context
        return context

    async def probe(self, request: ProbeRequest) -> ProbeResult:
        """DNS, then TCP, then TLS. Stops at the first failure. Never raises."""
        dns = await asyncio.to_thread(self._resolve, request)
        if not dns.resolved:
            return ProbeResult(host=request.host, port=request.port, dns=dns)

        address = dns.addresses[0]
        tcp = await asyncio.to_thread(self._connect, request, address)
        if not tcp.connected or not request.use_tls:
            return ProbeResult(host=request.host, port=request.port, dns=dns, tcp=tcp)

        tls = await asyncio.to_thread(self._handshake, request, address)
        return ProbeResult(host=request.host, port=request.port, dns=dns, tcp=tcp, tls=tls)

    # -- DNS ---------------------------------------------------------------- #

    def _resolve(self, request: ProbeRequest) -> DnsResult:
        started = time.perf_counter()
        literal = _is_ip_literal(request.host)
        try:
            addresses = (
                self.guard.check_literal(request.host, port=request.port)
                if literal
                else self.guard.resolve_and_check(request.host, port=request.port)
            )
        except SsrfBlockedError as error:
            # Our refusal, not the origin's, and it is not a DNS failure: say
            # so plainly rather than reporting the origin as unresolvable.
            return DnsResult(
                resolved=False,
                elapsed_ms=_ms(started),
                error=f"blocked by our own policy: {error.reason}",
                failure=None,
                literal=literal,
            )
        except OSError as error:
            text = _describe(error)
            return DnsResult(
                resolved=False,
                elapsed_ms=_ms(started),
                error=text,
                failure=classify_network_error(text) or NetworkFailureClass.DNS_FAILURE,
                literal=literal,
            )
        return DnsResult(
            resolved=True,
            addresses=addresses,
            elapsed_ms=0.0 if literal else _ms(started),
            literal=literal,
        )

    # -- TCP ---------------------------------------------------------------- #

    def _connect(self, request: ProbeRequest, address: str) -> TcpResult:
        started = time.perf_counter()
        try:
            with socket.create_connection((address, request.port), timeout=request.timeout_seconds):
                # Opened, and that is the whole question. Closed without
                # writing: nothing in this block sends anything.
                pass
        except OSError as error:
            text = _describe(error)
            return TcpResult(
                connected=False,
                address=address,
                port=request.port,
                elapsed_ms=_ms(started),
                error=text,
                failure=classify_network_error(text) or NetworkFailureClass.UNCLASSIFIED,
            )
        return TcpResult(connected=True, address=address, port=request.port, elapsed_ms=_ms(started))

    # -- TLS ---------------------------------------------------------------- #

    def _handshake(self, request: ProbeRequest, address: str) -> TlsResult:
        started = time.perf_counter()
        try:
            session = self._shake_hands(request, address, verify=True)
        except ssl.SSLError as error:
            return self._explain_failed_verification(request, address, started, error)
        except ssl.CertificateError as error:
            return self._explain_failed_verification(request, address, started, error)
        except OSError as error:
            text = _describe(error)
            return TlsResult(
                completed=False,
                elapsed_ms=_ms(started),
                error=text,
                failure=classify_network_error(text) or NetworkFailureClass.TLS_FAILURE,
            )
        version, cipher, alpn, der = session
        return TlsResult(
            completed=True,
            verified=True,
            negotiated_version=version,
            cipher=cipher,
            alpn=alpn,
            certificate=_summarize(der),
            elapsed_ms=_ms(started),
        )

    def _explain_failed_verification(
        self,
        request: ProbeRequest,
        address: str,
        started: float,
        error: Exception,
    ) -> TlsResult:
        """Read the certificate the server sent, so the report can name the problem.

        Without this, "expired", "wrong host" and "chain this client does not
        trust" all arrive as one opaque ``SSLCertVerificationError``, which is
        the legacy defect R-09 describes. The second handshake exists only to
        read, is closed immediately, and is flagged in the result.
        """
        text = _describe(error)
        failure = classify_network_error(text) or NetworkFailureClass.TLS_FAILURE
        try:
            version, cipher, alpn, der = self._shake_hands(request, address, verify=False)
        except OSError:
            # It would not complete even unverified: report the first error,
            # which is the one that matters, and no certificate.
            return TlsResult(
                completed=False,
                elapsed_ms=_ms(started),
                error=text,
                verification_error=text,
                failure=failure,
            )
        return TlsResult(
            completed=True,
            verified=False,
            negotiated_version=version,
            cipher=cipher,
            alpn=alpn,
            certificate=_summarize(der),
            verification_error=text,
            read_without_verifying=True,
            elapsed_ms=_ms(started),
            failure=failure,
        )

    def _shake_hands(
        self,
        request: ProbeRequest,
        address: str,
        *,
        verify: bool,
    ) -> tuple[str | None, str | None, str | None, bytes | None]:
        """One handshake. Opens, reads what the server presented, closes.

        ``server_hostname`` carries the name so SNI and hostname verification
        both see it, while the connection goes to the address the guard
        approved — the DNS pin the browser rungs cannot have
        (``docs/LIMITATIONS.md`` §2.5).
        """
        context = self._context(verify=verify)
        # An IP literal is passed too, without its brackets: ``ssl`` sends no SNI
        # for an address and verifies it against the certificate's IP entries.
        # ``None`` on a verifying context raises ValueError before any handshake.
        hostname = request.host.strip("[]") if _is_ip_literal(request.host) else request.host
        with (
            socket.create_connection((address, request.port), timeout=request.timeout_seconds) as raw,
            context.wrap_socket(raw, server_hostname=hostname) as secure,
        ):
            cipher = secure.cipher()
            # ``binary_form=True`` and not the parsed dict: on a non-verifying
            # context ``getpeercert()`` returns ``{}``, and that is the very
            # handshake whose certificate has to be explained.
            return (
                secure.version(),
                cipher[0] if cipher else None,
                secure.selected_alpn_protocol(),
                secure.getpeercert(binary_form=True),
            )


def _is_ip_literal(host: str) -> bool:
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            socket.inet_pton(family, host.strip("[]"))
        except OSError:
            continue
        return True
    return False
