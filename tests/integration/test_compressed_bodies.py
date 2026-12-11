"""Compressed robots.txt bodies through both plain rungs (open issue 42).

Issue 42: curl_cffi compared the *decoded* body with the *encoded* ``Content-Length``, so a small
file that gzip made larger (94 bytes decoded, 99 on the wire) was called truncated and then
``oversize``. The HTTP rung never made that comparison. These tests serve exact bytes from a
loopback server and require the two rungs to agree:

* the size cap applies to the decoded bytes, so a gzip bomb costs at most ``max_bytes``;
* a declared length is compared only when the body was not content-encoded;
* a body that cannot be decoded is an answer that is not a robots.txt (``invalid_content``),
  never a connection failure, because a connection failure would escalate to the next rung.
"""

from __future__ import annotations

import gzip
import os
import struct
import threading
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.retrieval import RetrievalAdapter, RobotsFetchRequest
from robots_intel.domain.status import RetrievalStatus, may_escalate
from robots_intel.infrastructure.retrieval.curl import CurlCffiRetrievalAdapter
from robots_intel.interfaces.composition import Container

pytest.importorskip("curl_cffi", reason="the 'curl' extra is not installed")

pytestmark = pytest.mark.anyio

ROBOTS = (
    b"User-agent: *\nDisallow: /private/\nAllow: /private/open\n\nSitemap: https://example.invalid/s.xml\n"
)
UA = "RobotsIntelTest/1.0 (+https://example.invalid/robots-intelligence-bot)"


@dataclass
class Answer:
    body: bytes
    headers: tuple[tuple[str, str], ...] = ()
    status: int = 200
    content_length: bool = True


@dataclass
class RawServer:
    """A loopback server that answers ``/robots.txt`` with exact bytes and logs every path."""

    answer: Answer
    paths: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                outer.paths.append(self.path)
                a = outer.answer
                self.send_response(a.status)
                self.send_header("Content-Type", "text/plain")
                if a.content_length:
                    self.send_header("Content-Length", str(len(a.body)))
                for name, value in a.headers:
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(a.body)

            def log_message(self, *args: object) -> None:
                return

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self._httpd.server_address[1]}"

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def gzip_with_extra(payload: bytes, extra_size: int) -> bytes:
    """A valid gzip member whose header carries ``extra_size`` bytes of FEXTRA data.

    The compressed stream is then far larger than what it decodes to, which is the shape of
    issue 42 made extreme: 60 KB on the wire for a 90-byte file.
    """
    header = b"\x1f\x8b\x08\x04" + b"\x00\x00\x00\x00" + b"\x00\xff"
    extra = struct.pack("<H", extra_size) + b"\x00" * extra_size
    deflate = zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS)
    data = deflate.compress(payload) + deflate.flush()
    trailer = struct.pack("<II", zlib.crc32(payload) & 0xFFFFFFFF, len(payload) & 0xFFFFFFFF)
    return header + extra + data + trailer


@pytest.fixture(params=["http", "curl_cffi"])
def rung(request: pytest.FixtureRequest, local_container: Container) -> RetrievalAdapter:
    if request.param == "http":
        return local_container.retrieval_adapter()
    return CurlCffiRetrievalAdapter(
        policy_factory=local_container.retrieval_policy,
        ssrf_factory=local_container.ssrf_guard,
        clock=local_container.clock,
        rate_limiter=None,
    )


@pytest.fixture
def serve() -> Iterator[list[RawServer]]:
    servers: list[RawServer] = []
    yield servers
    for s in servers:
        s.close()


def start(serve: list[RawServer], answer: Answer) -> RawServer:
    server = RawServer(answer)
    serve.append(server)
    return server


def fetch(origin: str, *, max_bytes: int = 512 * 1024) -> RobotsFetchRequest:
    return RobotsFetchRequest(
        resource=plan_origins([origin]).resources[0],
        user_agent=UA,
        timeout_seconds=5.0,
        max_bytes=max_bytes,
        max_redirects=5,
        correlation_id="corr_gzip",
    )


async def test_a_small_gzip_body_is_a_success_and_not_truncated(
    rung: RetrievalAdapter, serve: list[RawServer]
) -> None:
    payload = gzip.compress(ROBOTS)
    assert len(payload) > len(ROBOTS)  # the issue-42 shape: gzip made it larger
    server = start(serve, Answer(payload, (("Content-Encoding", "gzip"),)))
    execution = await rung.fetch(fetch(server.origin))
    assert execution.status is RetrievalStatus.SUCCESS, execution.status
    assert execution.body is not None
    assert execution.body.content == ROBOTS  # the parser receives the decoded bytes
    assert execution.body.truncated is False
    assert server.paths == ["/robots.txt"]


async def test_a_plain_body_is_a_success(rung: RetrievalAdapter, serve: list[RawServer]) -> None:
    server = start(serve, Answer(ROBOTS))
    execution = await rung.fetch(fetch(server.origin))
    assert execution.status is RetrievalStatus.SUCCESS
    assert execution.body is not None
    assert execution.body.content == ROBOTS
    assert execution.body.truncated is False


async def test_a_gzip_bomb_is_cut_at_the_decoded_cap(rung: RetrievalAdapter, serve: list[RawServer]) -> None:
    decoded = b"User-agent: *\n" + b"Disallow: /x\n" * 400_000  # ~5 MB decoded
    payload = gzip.compress(decoded)
    assert len(payload) < 64 * 1024
    server = start(serve, Answer(payload, (("Content-Encoding", "gzip"),)))
    execution = await rung.fetch(fetch(server.origin, max_bytes=16 * 1024))
    assert execution.body is not None
    assert execution.body.truncated is True
    assert len(execution.body.content) <= 16 * 1024
    assert execution.status is RetrievalStatus.OVERSIZE


async def test_malformed_gzip_is_invalid_content_and_does_not_escalate(
    rung: RetrievalAdapter, serve: list[RawServer]
) -> None:
    broken = gzip.compress(ROBOTS)[:12] + os.urandom(48)
    server = start(serve, Answer(broken, (("Content-Encoding", "gzip"),)))
    execution = await rung.fetch(fetch(server.origin))
    assert execution.status is RetrievalStatus.INVALID_CONTENT, execution.status
    assert execution.http_status == 200
    assert not may_escalate(execution.status)
    assert server.paths == ["/robots.txt"]


async def test_a_gzip_header_on_a_plain_body_is_invalid_content(
    rung: RetrievalAdapter, serve: list[RawServer]
) -> None:
    server = start(serve, Answer(ROBOTS, (("Content-Encoding", "gzip"),)))
    execution = await rung.fetch(fetch(server.origin))
    assert execution.status is RetrievalStatus.INVALID_CONTENT, execution.status
    assert not may_escalate(execution.status)


async def test_gzip_bytes_without_the_header_are_not_parsed_as_rules(
    rung: RetrievalAdapter, serve: list[RawServer]
) -> None:
    server = start(serve, Answer(gzip.compress(ROBOTS)))
    execution = await rung.fetch(fetch(server.origin))
    assert execution.status is RetrievalStatus.INVALID_CONTENT, execution.status


async def test_an_empty_body_is_the_same_with_and_without_gzip(
    rung: RetrievalAdapter, serve: list[RawServer]
) -> None:
    plain = start(serve, Answer(b""))
    zipped = start(serve, Answer(gzip.compress(b""), (("Content-Encoding", "gzip"),)))
    first = await rung.fetch(fetch(plain.origin))
    second = await rung.fetch(fetch(zipped.origin))
    assert first.status is second.status
    assert first.status is not RetrievalStatus.OVERSIZE
    assert second.body is not None
    assert second.body.content == b""
    assert second.body.truncated is False


async def test_a_large_compressed_stream_for_a_small_file_is_a_success(
    rung: RetrievalAdapter, serve: list[RawServer]
) -> None:
    payload = gzip_with_extra(ROBOTS, 60_000)
    assert gzip.decompress(payload) == ROBOTS
    server = start(serve, Answer(payload, (("Content-Encoding", "gzip"),)))
    execution = await rung.fetch(fetch(server.origin))
    assert execution.status is RetrievalStatus.SUCCESS, execution.status
    assert execution.body is not None
    assert execution.body.content == ROBOTS
    assert execution.body.truncated is False
    assert execution.body.declared_length == len(payload)


async def test_a_plain_body_shorter_than_declared_is_not_a_success(
    rung: RetrievalAdapter, serve: list[RawServer]
) -> None:
    """The declared length still counts when nothing was encoded: a cut-off body is not a file."""

    server = start(serve, Answer(ROBOTS, (("Content-Length", str(len(ROBOTS) + 500)),), content_length=False))
    execution = await rung.fetch(fetch(server.origin))
    assert execution.status is not RetrievalStatus.SUCCESS, execution.status
