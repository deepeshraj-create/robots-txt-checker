"""Real certificates for the TLS fixture matrix. Closes AUDIT R-09.

The legacy agent's TLS diagnostics were verified against **a self-signed
certificate only** (`docs/AUDIT.md` §8). One fixture cannot tell "untrusted
chain" from "expired" from "wrong host", and an operator needs to know which.
This module serves all four from real TLS servers, so the probe's summary is
checked against a handshake rather than against a hand-written dataclass.

Generated in process with ``trustme`` ([ADR 0011](../../docs/adr/0011-trustme-for-the-tls-fixture-matrix.md)),
per session, into a temporary directory. **Nothing is committed**: there is no
private key anywhere in this repository, test or otherwise.

``trustme`` is imported lazily so a dev-group-free install skips these tests
with a printed reason rather than failing collection.
"""

from __future__ import annotations

import socket
import ssl
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:  # pragma: no cover - typing only
    import trustme

FIXTURE_HOST: Final = "robots-intel.test"
"""The name the certificates are issued for. Resolved by nobody: the probe is
pointed at 127.0.0.1 and carries this as ``server_hostname``, which is how a
hostname check can be exercised on loopback.
"""

OTHER_HOST: Final = "somewhere-else.test"

ACCEPT_TIMEOUT: Final = 10.0
"""How long the fixture server waits for the probe's connection."""


@dataclass(slots=True)
class CertificateFiles:
    """Paths to one leaf certificate, its key, and the CA that signed it."""

    certificate: Path
    private_key: Path
    ca_certificate: Path


@dataclass(slots=True)
class TlsFixture:
    """One TLS server on an ephemeral loopback port.

    ``bytes_read`` is the point of the whole class for ``tests/nocrawl/``: after
    a probe has run, it must still be zero. The only way to prove the probe
    sends no HTTP is to count the application bytes at the other end.
    """

    files: CertificateFiles
    port: int = 0
    bytes_read: int = 0
    connections: int = 0
    """TCP connections accepted. The reliable evidence that the probe arrived.

    ``handshakes`` is not: the probe closes its socket the moment it has the
    certificate, so the *server's* ``wrap_socket`` usually raises
    ``SSLEOFError`` and never returns — measured on this host, with
    ``UNEXPECTED_EOF_WHILE_READING`` in ``errors``. The client's own handshake
    completed, which ``TlsResult.verified`` records; the server simply never
    got to the end of its own. That is what "sends nothing, asks nothing" looks
    like from the other side.
    """
    handshakes: int = 0
    errors: list[str] = field(default_factory=list)
    _socket: socket.socket | None = field(default=None, init=False)
    _thread: threading.Thread | None = field(default=None, init=False)
    _stop: threading.Event = field(default_factory=threading.Event, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def wait_for_connection(self, *, timeout: float = 5.0) -> bool:
        """Wait until a TCP connection has been accepted, or give up.

        Needed because the counters live on the server's threads: a byte-count
        assertion that ran before the probe's connection was even accepted
        would read zero and pass for the wrong reason, which is the one way a
        no-crawl test must never fail.
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if self.connections:
                    return True
            time.sleep(0.01)
        return False

    @property
    def ca_file(self) -> str:
        return str(self.files.ca_certificate)

    def start(self) -> TlsFixture:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(self.files.certificate), str(self.files.private_key))
        context.set_alpn_protocols(["h2", "http/1.1"])

        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(8)
        listener.settimeout(0.25)
        self.port = listener.getsockname()[1]
        self._socket = listener

        def serve() -> None:
            while not self._stop.is_set():
                try:
                    client, _ = listener.accept()
                except TimeoutError:
                    continue
                except OSError:  # pragma: no cover - the listener was closed
                    return
                with self._lock:
                    self.connections += 1
                threading.Thread(target=self._handle, args=(client, context), daemon=True).start()

        self._thread = threading.Thread(target=serve, daemon=True)
        self._thread.start()
        return self

    def _handle(self, client: socket.socket, context: ssl.SSLContext) -> None:
        """Complete the handshake, then count whatever the peer sends.

        It never *replies*. A probe that expected an answer would hang, and that
        is the right shape for this fixture: it proves the probe asks for
        nothing.
        """
        client.settimeout(1.0)
        try:
            with context.wrap_socket(client, server_side=True) as secure:
                with self._lock:
                    self.handshakes += 1
                with suppress(TimeoutError, OSError, ssl.SSLError):
                    while chunk := secure.recv(4096):
                        with self._lock:
                            self.bytes_read += len(chunk)
        except (ssl.SSLError, OSError) as error:
            # A client that rejects our certificate aborts the handshake. That
            # is the expected path for the expired and wrong-host fixtures.
            with self._lock:
                self.errors.append(f"{type(error).__name__}: {error}")
        finally:
            with suppress(OSError):
                client.close()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if self._socket is not None:
            with suppress(OSError):
                self._socket.close()

    def __enter__(self) -> TlsFixture:
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.stop()


def _authority() -> trustme.CA:
    import trustme  # noqa: PLC0415 - lazy on purpose; see the module docstring

    return trustme.CA()


def _write(directory: Path, name: str, cert: trustme.LeafCert, ca: trustme.CA) -> CertificateFiles:
    directory.mkdir(parents=True, exist_ok=True)
    certificate = directory / f"{name}.pem"
    key = directory / f"{name}.key"
    ca_file = directory / f"{name}-ca.pem"
    certificate.write_bytes(b"".join(blob.bytes() for blob in cert.cert_chain_pems))
    key.write_bytes(cert.private_key_pem.bytes())
    ca.cert_pem.write_to_path(ca_file)
    return CertificateFiles(certificate=certificate, private_key=key, ca_certificate=ca_file)


def healthy(directory: Path, *, host: str = FIXTURE_HOST) -> CertificateFiles:
    """A certificate this client should accept, given the CA."""
    ca = _authority()
    return _write(directory, "healthy", ca.issue_cert(host), ca)


def expired(directory: Path, *, host: str = FIXTURE_HOST) -> CertificateFiles:
    """Valid once, not now. R-09's first missing fixture."""
    ca = _authority()
    cert = ca.issue_cert(
        host,
        not_before=datetime.now(UTC) - timedelta(days=400),
        not_after=datetime.now(UTC) - timedelta(days=35),
    )
    return _write(directory, "expired", cert, ca)


def wrong_host(directory: Path) -> CertificateFiles:
    """Perfectly valid, for somebody else. R-09's second missing fixture."""
    ca = _authority()
    return _write(directory, "wrong-host", ca.issue_cert(OTHER_HOST), ca)


def untrusted_chain(directory: Path, *, host: str = FIXTURE_HOST) -> CertificateFiles:
    """A good certificate from a CA the client is not given. R-09's third.

    The CA file written here is a *different* authority, so the client has a CA
    to load and still cannot build the chain — which is the real-world shape
    (a private CA, or a missing intermediate), not a bare self-signed leaf.
    """
    real = _authority()
    cert = real.issue_cert(host)
    decoy = _authority()
    files = _write(directory, "untrusted", cert, real)
    decoy.cert_pem.write_to_path(files.ca_certificate)
    return files


def not_yet_valid(directory: Path, *, host: str = FIXTURE_HOST) -> CertificateFiles:
    """Issued for the future — in practice, our clock being wrong."""
    ca = _authority()
    cert = ca.issue_cert(
        host,
        not_before=datetime.now(UTC) + timedelta(days=10),
        not_after=datetime.now(UTC) + timedelta(days=400),
    )
    return _write(directory, "not-yet-valid", cert, ca)


@contextmanager
def serving(files: CertificateFiles) -> Iterator[TlsFixture]:
    with TlsFixture(files=files) as fixture:
        yield fixture
