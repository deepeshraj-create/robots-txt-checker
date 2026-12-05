"""The probe sends no HTTP. Measured at the other end, not asserted of the code.

The strongest scope guarantee in this system, and the only one provable by
absence: a retrieval adapter must request *the right URL*, which takes a policy
guard and a request log to check, while the probe must request **nothing at
all**. ``ProbeRequest`` has no path field to carry a URL and
``infrastructure/network/probe.py`` contains no request line — but neither of
those is evidence. This file counts the application bytes the server received.

Zero is the only passing number.
"""

from __future__ import annotations

import ast
from dataclasses import fields
from pathlib import Path

import pytest

from robots_intel.application.ports.probe import ProbeRequest
from robots_intel.domain.diagnostics.network import PROBEABLE_STATUSES, should_probe
from robots_intel.domain.status import RetrievalStatus
from robots_intel.infrastructure.network.probe import SocketNetworkProbe
from robots_intel.infrastructure.network.ssrf import SsrfGuard
from tests.fixtures import tls as tls_fixtures

pytestmark = pytest.mark.nocrawl

trustme = pytest.importorskip("trustme", reason="the dev dependency group is not installed (ADR 0011)")

HOST = tls_fixtures.FIXTURE_HOST


@pytest.fixture
def guard() -> SsrfGuard:
    return SsrfGuard(allow_private=True, resolver=lambda _host, _port: ("127.0.0.1",))


async def test_a_tls_probe_sends_not_one_byte_of_application_data(guard: SsrfGuard, tmp_path: Path) -> None:
    """The fixture server completes the handshake and then only reads.

    It never replies, which is deliberate: a probe that expected an answer
    would hang here. Hanging would be a failure, and that is the right shape
    for a test of "asks for nothing".
    """
    files = tls_fixtures.healthy(tmp_path)
    with tls_fixtures.serving(files) as server:
        probe = SocketNetworkProbe(guard=guard, extra_ca_file=server.ca_file)
        result = await probe.probe(
            ProbeRequest(host=HOST, port=server.port, use_tls=True, timeout_seconds=5.0)
        )

        assert result.tls is not None
        assert result.tls.completed is True, "the handshake really happened"
        assert result.tls.verified is True
        assert server.wait_for_connection(), "the probe never reached the server"
        assert server.bytes_read == 0, (
            f"the probe sent {server.bytes_read} bytes of application data; it must send none"
        )


async def test_the_second_unverified_handshake_sends_nothing_either(guard: SsrfGuard, tmp_path: Path) -> None:
    """The read-the-certificate handshake is the one most at risk of drift.

    It exists to inspect a *failing* connection, which is exactly where someone
    might later be tempted to "just check whether it answers".
    """
    files = tls_fixtures.expired(tmp_path)
    with tls_fixtures.serving(files) as server:
        probe = SocketNetworkProbe(guard=guard, extra_ca_file=server.ca_file)
        result = await probe.probe(
            ProbeRequest(host=HOST, port=server.port, use_tls=True, timeout_seconds=5.0)
        )

        assert result.tls is not None
        assert result.tls.read_without_verifying is True
        assert server.wait_for_connection(), "the probe never reached the server"
        assert server.bytes_read == 0


async def test_a_plain_tcp_probe_sends_nothing(guard: SsrfGuard, tmp_path: Path) -> None:
    files = tls_fixtures.healthy(tmp_path)
    with tls_fixtures.serving(files) as server:
        probe = SocketNetworkProbe(guard=guard)
        result = await probe.probe(
            ProbeRequest(host=HOST, port=server.port, use_tls=False, timeout_seconds=5.0)
        )

        assert result.tcp is not None
        assert result.tcp.connected is True
        assert server.bytes_read == 0


def test_the_probe_request_cannot_name_a_path() -> None:
    """Structural, not behavioural: there is no field to put a URL in.

    A probe that took a URL could be pointed at a homepage by a later caller
    who meant well. This one cannot be.
    """
    names = {field.name for field in fields(ProbeRequest)}

    for forbidden in ("path", "url", "target", "resource", "query"):
        assert forbidden not in names
    assert names == {"host", "port", "use_tls", "timeout_seconds", "correlation_id"}


def test_the_probe_module_writes_no_request_line_and_imports_no_http_client() -> None:
    """A request would have to be written somewhere, out of some string. None is.

    Parsed with ``ast`` rather than grepped, because the module's own prose
    discusses HTTP at length — the first version of this test failed on the
    sentence explaining that ALPN is offered so a report can say whether the
    origin speaks HTTP/2. Docstrings are excluded and every *other* string
    constant is checked, which is where a request line would have to live.
    """
    source = Path("src/robots_intel/infrastructure/network/probe.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    documented = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
        and isinstance(node.body[0].value.value, str)
    }
    literals = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in documented
    ]
    # A request *line*, not the ALPN token: ``ALPN_PROTOCOLS`` legitimately
    # holds "http/1.1", which is a protocol identifier offered in the
    # handshake, not a request. The leading space is what tells them apart.
    request_shapes = ("GET /", "POST /", "HEAD /", " HTTP/1.1", " HTTP/1.0")

    for literal in literals:
        upper = literal.upper()
        for shape in request_shapes:
            assert shape not in upper, f"a string literal in the probe holds {shape!r}"

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])

    for client in ("httpx", "requests", "urllib", "aiohttp", "curl_cffi", "playwright", "http"):
        assert client not in imported, f"the probe module imports {client}"

    assert "socket" in imported
    assert "ssl" in imported


@pytest.mark.parametrize(
    "status",
    sorted(set(RetrievalStatus) - PROBEABLE_STATUSES),
)
def test_no_probe_is_allowed_after_the_origin_has_answered(status: RetrievalStatus) -> None:
    """The scope rule for *when*, beside the one for *what*.

    A probe after a 403 or a challenge is a second connection to an origin that
    already said no. It is not a fetch, so no policy guard would stop it — the
    rule has to live in the domain and be asserted over every status there is.
    """
    assert should_probe(status) is False
