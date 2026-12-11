"""The active probe, against real servers. CF-08, and R-09's fixture matrix.

Every certificate here is generated in process by ``trustme`` (ADR 0011) and
served by a real ``ssl`` server on loopback. The point is that the summary the
probe reports comes out of an actual handshake: the unit tests in
``test_certificate_findings.py`` prove the *logic* over a hand-written
``CertificateSummary``, and the gap between those two is where AUDIT R-09 lived.

The certificates are issued for ``robots-intel.test``, which resolves nowhere.
The probe is pointed at 127.0.0.1 and carries the name as ``server_hostname``,
so hostname verification is exercised on loopback without touching DNS.
"""

from __future__ import annotations

import socket
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from robots_intel.application.ports.probe import NetworkProbe, ProbeRequest
from robots_intel.domain.diagnostics.certificates import certificate_findings
from robots_intel.domain.status import NetworkFailureClass
from robots_intel.infrastructure.network.probe import SocketNetworkProbe
from robots_intel.infrastructure.network.ssrf import SsrfGuard
from tests.fixtures import tls as tls_fixtures
from tests.fixtures.server import FixtureServer

pytest.importorskip("trustme", reason="the dev dependency group is not installed (ADR 0011)")

HOST = tls_fixtures.FIXTURE_HOST


@pytest.fixture
def guard() -> SsrfGuard:
    """Loopback allowed, because every fixture here is on 127.0.0.1.

    The resolver is stated rather than real: the fixture names resolve nowhere,
    which is deliberate — a test that depended on DNS would be a test of the
    network.
    """
    return SsrfGuard(allow_private=True, resolver=lambda _host, _port: ("127.0.0.1",))


@pytest.fixture
def certificates(tmp_path: Path) -> Path:
    return tmp_path / "tls"


def probe_for(guard: SsrfGuard, ca_file: str | None = None) -> SocketNetworkProbe:
    return SocketNetworkProbe(guard=guard, extra_ca_file=ca_file)


def request_for(port: int, *, host: str = HOST, use_tls: bool = True) -> ProbeRequest:
    return ProbeRequest(host=host, port=port, use_tls=use_tls, timeout_seconds=5.0)


@pytest.fixture
def healthy_server(certificates: Path) -> Iterator[tls_fixtures.TlsFixture]:
    with tls_fixtures.serving(tls_fixtures.healthy(certificates)) as fixture:
        yield fixture


# --------------------------------------------------------------------------- #
# The port is implemented
# --------------------------------------------------------------------------- #


def test_the_probe_satisfies_its_port(guard: SsrfGuard) -> None:
    assert isinstance(probe_for(guard), NetworkProbe)


# --------------------------------------------------------------------------- #
# CF-08 — the three stages
# --------------------------------------------------------------------------- #


async def test_a_healthy_origin_reaches_tls_and_verifies(
    guard: SsrfGuard, healthy_server: tls_fixtures.TlsFixture
) -> None:
    result = await probe_for(guard, healthy_server.ca_file).probe(request_for(healthy_server.port))

    assert result.reached == "tls"
    assert result.failure is None
    assert result.dns.resolved is True
    assert result.tcp is not None
    assert result.tcp.connected is True
    assert result.tcp.address == "127.0.0.1"
    assert result.tls is not None
    assert result.tls.completed is True
    assert result.tls.verified is True
    assert result.tls.read_without_verifying is False
    assert result.tls.negotiated_version in {"TLSv1.2", "TLSv1.3"}
    assert result.tls.alpn in {"h2", "http/1.1"}


async def test_the_certificate_summary_comes_out_of_the_handshake(
    guard: SsrfGuard, healthy_server: tls_fixtures.TlsFixture
) -> None:
    """Not a hand-written dataclass: these fields were parsed from the wire."""
    result = await probe_for(guard, healthy_server.ca_file).probe(request_for(healthy_server.port))

    assert result.tls is not None
    certificate = result.tls.certificate
    assert certificate is not None
    assert HOST in certificate.subject_alt_names
    assert certificate.not_after is not None
    assert certificate.not_before is not None
    assert certificate.not_before < datetime.now(UTC) < certificate.not_after
    assert certificate.fingerprint_sha256 is not None
    assert len(certificate.fingerprint_sha256) == 64


async def test_a_healthy_certificate_produces_no_findings(
    guard: SsrfGuard, healthy_server: tls_fixtures.TlsFixture
) -> None:
    """The two halves joined: a real handshake through the pure analysis."""
    result = await probe_for(guard, healthy_server.ca_file).probe(request_for(healthy_server.port))
    assert result.tls is not None

    findings = certificate_findings(
        result.tls.certificate,
        host=HOST,
        now=datetime.now(UTC),
        verified=result.tls.verified,
    )

    assert findings == ()


def free_port() -> int:
    """A high port nothing is listening on.

    Bound and released rather than hard-coded: a fixed number is a flake
    waiting for the one machine that happens to use it. A *privileged* port
    would not do either — the SSRF guard restricts those to 80/443/8080/8443,
    so the probe would be refused by our own policy before it ever connected,
    which is a different test (see below).
    """
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def test_a_refused_port_stops_at_tcp(guard: SsrfGuard) -> None:
    """Nothing listens, so the connection is refused and TLS is never tried."""
    result = await probe_for(guard).probe(request_for(free_port()))

    assert result.dns.resolved is True
    assert result.reached == "dns"
    assert result.tcp is not None
    assert result.tcp.connected is False
    assert result.tls is None, "there is nothing to hand shake with"
    assert result.failure in {
        NetworkFailureClass.CONNECTION_REFUSED,
        NetworkFailureClass.UNCLASSIFIED,
    }


async def test_a_plain_http_origin_stops_after_tcp(
    guard: SsrfGuard, healthy_server: tls_fixtures.TlsFixture
) -> None:
    """``use_tls=False`` means no handshake is attempted at all."""
    result = await probe_for(guard).probe(request_for(healthy_server.port, use_tls=False))

    assert result.reached == "tcp"
    assert result.tls is None


async def test_an_address_we_refuse_is_not_reported_as_a_dns_failure(
    guard: SsrfGuard,
) -> None:
    """Our own refusal and the origin's unresolvable name are different facts.

    Reporting the first as the second would blame a site for a decision we
    made — the distinction ``HostResolutionError`` exists for (decision 19).
    """
    strict = SsrfGuard(allow_private=False, resolver=lambda _h, _p: ("127.0.0.1",))
    result = await probe_for(strict).probe(request_for(443))

    assert result.dns.resolved is False
    assert result.dns.failure is None, "not a DNS failure"
    assert "blocked by our own policy" in (result.dns.error or "")
    assert result.reached == "nothing"


async def test_an_ip_literal_needs_no_resolution(
    guard: SsrfGuard, healthy_server: tls_fixtures.TlsFixture
) -> None:
    result = await probe_for(guard).probe(request_for(healthy_server.port, host="127.0.0.1", use_tls=False))

    assert result.dns.literal is True
    assert result.dns.elapsed_ms == 0.0
    assert result.reached == "tcp"


# --------------------------------------------------------------------------- #
# R-09 — the fixture matrix the legacy suite never had
# --------------------------------------------------------------------------- #


async def test_an_expired_certificate_is_read_and_named(guard: SsrfGuard, certificates: Path) -> None:
    """R-09's first missing case.

    The handshake fails, and the probe still reports *which* problem it was,
    because it reads the certificate afterwards. Without that second read this
    would be an opaque ``SSLCertVerificationError`` — exactly the defect.
    """
    files = tls_fixtures.expired(certificates)
    with tls_fixtures.serving(files) as server:
        result = await probe_for(guard, server.ca_file).probe(request_for(server.port))

    assert result.tls is not None
    assert result.tls.verified is False
    assert result.tls.read_without_verifying is True
    assert result.failure is NetworkFailureClass.TLS_FAILURE
    assert "expired" in (result.tls.verification_error or "").lower()

    findings = certificate_findings(
        result.tls.certificate,
        host=HOST,
        now=datetime.now(UTC),
        verified=False,
        verification_error=result.tls.verification_error,
    )
    assert "certificate_expired" in {f.code for f in findings}


async def test_a_certificate_for_another_host_is_read_and_named(guard: SsrfGuard, certificates: Path) -> None:
    """R-09's second missing case: valid, trusted, for somebody else."""
    files = tls_fixtures.wrong_host(certificates)
    with tls_fixtures.serving(files) as server:
        result = await probe_for(guard, server.ca_file).probe(request_for(server.port))

    assert result.tls is not None
    assert result.tls.verified is False
    assert result.tls.certificate is not None
    assert tls_fixtures.OTHER_HOST in result.tls.certificate.subject_alt_names

    findings = certificate_findings(result.tls.certificate, host=HOST, now=datetime.now(UTC), verified=False)
    codes = {f.code for f in findings}
    assert "certificate_hostname_mismatch" in codes
    assert "certificate_expired" not in codes, "it is valid; it is just not ours"


async def test_an_untrusted_chain_is_told_apart_from_a_bad_certificate(
    guard: SsrfGuard, certificates: Path
) -> None:
    """R-09's third missing case, and the one the single legacy fixture could
    not express: the certificate is fine, the chain is the problem."""
    files = tls_fixtures.untrusted_chain(certificates)
    with tls_fixtures.serving(files) as server:
        result = await probe_for(guard, server.ca_file).probe(request_for(server.port))

    assert result.tls is not None
    assert result.tls.verified is False
    assert result.tls.certificate is not None

    findings = certificate_findings(
        result.tls.certificate,
        host=HOST,
        now=datetime.now(UTC),
        verified=False,
        verification_error=result.tls.verification_error,
    )
    codes = {f.code for f in findings}
    assert "certificate_chain_untrusted" in codes
    assert "certificate_expired" not in codes
    assert "certificate_hostname_mismatch" not in codes


async def test_a_certificate_from_the_future_is_read_and_named(guard: SsrfGuard, certificates: Path) -> None:
    files = tls_fixtures.not_yet_valid(certificates)
    with tls_fixtures.serving(files) as server:
        result = await probe_for(guard, server.ca_file).probe(request_for(server.port))

    assert result.tls is not None
    findings = certificate_findings(result.tls.certificate, host=HOST, now=datetime.now(UTC), verified=False)

    assert "certificate_not_yet_valid" in {f.code for f in findings}


async def test_the_four_failures_are_told_apart(guard: SsrfGuard, certificates: Path) -> None:
    """R-09 stated as one assertion: four certificates, four different answers.

    This is the test the legacy suite could not have written, because it had
    one fixture. Each row is a distinct remediation for whoever has to fix it.
    """
    cases = {
        "healthy": tls_fixtures.healthy(certificates / "a"),
        "expired": tls_fixtures.expired(certificates / "b"),
        "wrong_host": tls_fixtures.wrong_host(certificates / "c"),
        "untrusted": tls_fixtures.untrusted_chain(certificates / "d"),
    }
    seen: dict[str, frozenset[str]] = {}
    for name, files in cases.items():
        with tls_fixtures.serving(files) as server:
            result = await probe_for(guard, server.ca_file).probe(request_for(server.port))
        assert result.tls is not None
        findings = certificate_findings(
            result.tls.certificate,
            host=HOST,
            now=datetime.now(UTC),
            verified=result.tls.verified,
            verification_error=result.tls.verification_error,
        )
        seen[name] = frozenset(f.code for f in findings)

    assert seen["healthy"] == frozenset()
    assert seen["expired"] == frozenset({"certificate_expired"})
    assert seen["wrong_host"] == frozenset({"certificate_hostname_mismatch"})
    assert seen["untrusted"] == frozenset({"certificate_chain_untrusted"})
    assert len(set(seen.values())) == len(seen), "four certificates, four answers"


# --------------------------------------------------------------------------- #
# CF-13 — no trust-store workaround
# --------------------------------------------------------------------------- #


async def test_the_default_trust_store_is_used_as_it_comes(guard: SsrfGuard, certificates: Path) -> None:
    """CF-13, from the other direction.

    A test CA is passed to *this probe's* context and nowhere else, so a probe
    built without it rejects the same certificate. Nothing is installed
    process-wide, which is what the legacy ``NODE_USE_SYSTEM_CA`` workaround
    did and what §12.1 of the audit says not to port.
    """
    files = tls_fixtures.healthy(certificates)
    with tls_fixtures.serving(files) as server:
        with_ca = await probe_for(guard, server.ca_file).probe(request_for(server.port))
        without_ca = await probe_for(guard).probe(request_for(server.port))

    assert with_ca.tls is not None
    assert with_ca.tls.verified is True

    assert without_ca.tls is not None
    assert without_ca.tls.verified is False, "the CA was never installed globally"
    assert without_ca.tls.read_without_verifying is True


async def test_a_probe_never_turns_verification_off_for_the_real_handshake(
    guard: SsrfGuard, healthy_server: tls_fixtures.TlsFixture
) -> None:
    """``verified=True`` can only come from the verifying handshake.

    Asserted as an invariant over both paths: whenever the probe read the
    certificate without verifying, it reports ``verified=False``. The two can
    never both be true.
    """
    for ca in (healthy_server.ca_file, None):
        result = await probe_for(guard, ca).probe(request_for(healthy_server.port))
        assert result.tls is not None
        assert not (result.tls.verified and result.tls.read_without_verifying)


# --------------------------------------------------------------------------- #
# The failure paths of the probe itself
#
# A module whose job is explaining failures must not fail at explaining them.
# These four branches were uncovered at 88% after everything above passed.
# --------------------------------------------------------------------------- #


async def test_a_resolver_that_raises_is_reported_as_a_dns_failure() -> None:
    """The real shape of a dead name, as ``getaddrinfo`` raises it.

    Distinct from our own refusal, which the test above covers: this one *is*
    the origin's problem, and it is classified through the same text rules the
    adapters' messages go through.
    """

    def unresolvable(_host: str, _port: int | None) -> tuple[str, ...]:
        msg = "[Errno 11001] getaddrinfo failed"
        raise OSError(msg)

    guard = SsrfGuard(allow_private=True, resolver=unresolvable)
    result = await probe_for(guard).probe(request_for(443))

    assert result.dns.resolved is False
    assert result.dns.failure is NetworkFailureClass.DNS_FAILURE
    assert "getaddrinfo" in (result.dns.error or "")
    assert result.reached == "nothing"
    assert result.tcp is None, "there is no address to connect to"


async def test_a_server_that_speaks_no_tls_is_reported_as_a_handshake_failure(
    guard: SsrfGuard,
) -> None:
    """Both handshakes fail, so there is no certificate to explain.

    The branch exists because the second, read-the-certificate handshake can
    itself fail — and when it does, the *first* error is the one worth
    reporting. A plain-text server is the simplest way to produce that: it
    answers the TCP connection and then speaks nothing OpenSSL recognises.
    """
    with FixtureServer() as plain:
        port = int(plain.origin.rsplit(":", 1)[1])
        result = await probe_for(guard).probe(request_for(port))

    assert result.tls is not None
    assert result.tls.completed is False
    assert result.tls.certificate is None, "nothing readable was presented"
    assert result.tls.verification_error is not None
    assert result.tls.failure is NetworkFailureClass.TLS_FAILURE
    assert result.reached == "tcp", "TCP worked; TLS is where it stopped"


async def test_the_ssl_context_is_built_once_per_probe(
    guard: SsrfGuard, healthy_server: tls_fixtures.TlsFixture
) -> None:
    """An ``SSLContext`` loads and parses a trust store, so it is cached.

    Asserted by identity rather than by timing: two probes through one instance
    must get the same object, and a context per request would quietly make
    every probe re-read the CA bundle.
    """
    probe = probe_for(guard, healthy_server.ca_file)

    first = await probe.probe(request_for(healthy_server.port))
    second = await probe.probe(request_for(healthy_server.port))

    assert first.tls is not None
    assert second.tls is not None
    assert first.tls.verified is True
    assert second.tls.verified is True
    # One entry, for the verifying context: the non-verifying one is never
    # built on a path where verification succeeded.
    assert set(probe._contexts) == {True}
    assert probe._context(verify=True) is probe._context(verify=True)


# --------------------------------------------------------------------------- #
# An https:// IP literal (found by the live dashboard run of 2026-12-10)
# --------------------------------------------------------------------------- #


async def test_a_tls_probe_of_an_ip_literal_reports_the_handshake_not_a_crash(
    guard: SsrfGuard,
) -> None:
    """``https://127.0.0.1:<port>`` reached the probe with ``server_hostname=None``
    on a verifying context, and ``ssl`` raised ``ValueError: check_hostname
    requires server_hostname`` before any handshake. The job died three times
    and the origin was never stored. An IP is a valid ``server_hostname``:
    Python sends no SNI for it and checks the certificate's IP addresses."""
    with FixtureServer() as plain:
        port = int(plain.origin.rsplit(":", 1)[1])
        result = await probe_for(guard).probe(request_for(port, host="127.0.0.1"))

    assert result.dns.literal is True
    assert result.tls is not None
    assert result.tls.completed is False
    assert result.tls.failure is NetworkFailureClass.TLS_FAILURE
    assert result.reached == "tcp"


async def test_a_certificate_without_the_ip_is_read_and_named_for_an_ip_literal(
    guard: SsrfGuard, healthy_server: tls_fixtures.TlsFixture
) -> None:
    """The fixture's certificate names a host, not 127.0.0.1, so verification
    fails on the name and the second handshake reads the certificate."""
    result = await probe_for(guard).probe(request_for(healthy_server.port, host="127.0.0.1"))

    assert result.tls is not None
    assert result.tls.verified is False
    assert result.tls.certificate is not None, "the certificate was read without verifying"
