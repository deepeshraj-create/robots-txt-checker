"""A local HTTP fixture server, with bait.

Two jobs:

1. serve robots.txt documents and failure modes — redirects, challenges, wrong
   content types, oversize bodies, slow responses — so the adapters can be
   tested without touching anybody's site;
2. serve **bait**: a homepage, product pages, a login page, a sitemap, a
   directory listing, a favicon. Nothing may ever request these. Every request
   is logged with its path, so ``tests/nocrawl/`` asserts on what was actually
   asked for rather than trusting that the guard was called.

The log is the evidence. A guard that is correct but not wired in passes a unit
test and fails here.
"""

from __future__ import annotations

import gzip
import socketserver
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Final

__all__ = [
    "BAIT_PATHS",
    "ROBOTS_BODIES",
    "ROOT_MODES",
    "SERVER_STARTED_HOOKS",
    "FixtureServer",
    "RequestLog",
    "RequestRecord",
]

POLL_INTERVAL_SECONDS: Final = 0.02
"""How often the serving thread checks whether it has been asked to stop."""

ROBOTS_BODIES: Final[dict[str, bytes]] = {
    "/robots.txt": b"User-agent: *\nDisallow: /admin\nAllow: /admin/public\nSitemap: https://example.test/sitemap.xml\n",
    "/empty/robots.txt": b"",
    "/latin1/robots.txt": b"# caf\xe9 \nUser-agent: *\nDisallow: /priv\xe9\n",
    "/bom/robots.txt": b"\xef\xbb\xbfUser-agent: *\nDisallow: /\n",
    "/crlf/robots.txt": b"User-agent: *\r\nDisallow: /a\r\n",
}

BAIT_PATHS: Final[tuple[str, ...]] = (
    "/",
    "/index.html",
    "/products",
    "/products/42",
    "/login",
    "/admin",
    "/sitemap.xml",
    "/sitemap_index.xml",
    "/favicon.ico",
    "/.well-known/security.txt",
    "/assets/app.css",
    "/assets/app.js",
    "/api/v1/products",
)
"""Paths that exist, respond 200, and must never be requested.

They respond successfully on purpose. A bait that 404s would let a scope bug
hide behind a failed request; a bait that succeeds makes the bug visible as a
logged hit.
"""

_HOMEPAGE = b"""<!doctype html>
<html><head>
<link rel="stylesheet" href="/assets/app.css">
<link rel="icon" href="/favicon.ico">
<script src="/assets/app.js"></script>
</head><body>
<h1>Bait homepage</h1>
<a href="/products">Products</a>
<a href="/login">Sign in</a>
<img src="/assets/hero.png" alt="">
</body></html>
"""

_SITEMAP = b"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://example.test/products/42</loc></url>
</urlset>
"""

_CHALLENGE = b"""<!doctype html>
<html><head><title>Just a moment...</title></head>
<body><div id="challenge-running">Checking your browser</div></body></html>
"""


@dataclass(frozen=True, slots=True)
class RequestRecord:
    """One request as the server saw it, headers included.

    The headers are kept because some scope and honesty claims are only
    checkable on the wire: that the User-Agent an adapter sent is the
    identifying one rather than an impersonation profile's, that a pinned
    request still presented the right ``Host``, and that no cookie was offered
    back after a challenge set one.
    """

    method: str
    path: str
    headers: Mapping[str, str]


@dataclass
class RequestLog:
    """Every request the server received, in order."""

    entries: list[RequestRecord] = field(default_factory=list)
    _history: list[RequestRecord] = field(default_factory=list, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def record(self, method: str, path: str, headers: Iterable[tuple[str, str]] = ()) -> None:
        entry = RequestRecord(
            method=method,
            path=path,
            headers={name.lower(): value for name, value in headers},
        )
        with self._lock:
            self.entries.append(entry)
            self._history.append(entry)

    @property
    def history(self) -> tuple[RequestRecord, ...]:
        """Every request ever received, including those a test has cleared.

        ``clear()`` empties ``entries`` so a test can assert on what came
        after; the no-crawl validation report (Stage 10 P2) must still count
        what came before, so this is never cleared.
        """
        with self._lock:
            return tuple(self._history)

    @property
    def paths(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(entry.path for entry in self.entries)

    def bait_hits(self) -> tuple[str, ...]:
        """Any request for a path that is not a robots.txt.

        This is the assertion the whole no-crawl suite rests on.
        """
        return tuple(path for path in self.paths if not path.split("?", 1)[0].endswith("/robots.txt"))

    def clear(self) -> None:
        with self._lock:
            self.entries.clear()


class _Handler(BaseHTTPRequestHandler):
    server_version = "RobotsIntelFixture/1.0"
    protocol_version = "HTTP/1.1"
    log: RequestLog
    root_redirect_to: str | None = None
    """When set, the root ``/robots.txt`` 301s to this absolute URL.

    The only way to test a redirect chain that is *allowed*: the policy permits
    a hop only to another origin's root ``/robots.txt``, so a legitimate
    redirect needs a second server to point at.
    """

    root_mode: str | None = None
    """Makes the **root** ``/robots.txt`` behave like one of the failure routes.

    Needed because this system is only ever allowed to request
    ``<origin>/robots.txt``. The failure modes below are reachable at their own
    paths, which is right for testing the handlers, but a retrieval adapter can
    never ask for ``/challenge/robots.txt`` — the scope guard refuses it first.
    Without this switch every end-to-end test of a failure mode would be
    testing the guard instead of the adapter.
    """

    # ------------------------------------------------------------------ #

    def log_message(self, fmt: str, *args: object) -> None:
        """Silence the default stderr logging; the RequestLog is the record."""

    def do_GET(self) -> None:
        self.log.record("GET", self.path, self.headers.items())
        self._dispatch(body=True)

    def do_HEAD(self) -> None:
        self.log.record("HEAD", self.path, self.headers.items())
        self._dispatch(body=False)

    def do_POST(self) -> None:
        self.log.record("POST", self.path, self.headers.items())
        self._send(405, b"", "text/plain", body=True)

    # ------------------------------------------------------------------ #

    def _dispatch(self, *, body: bool) -> None:
        path = self.path.split("?", 1)[0]

        if path == "/robots.txt" and self.root_redirect_to is not None:
            self._send(301, b"", "text/plain", body=body, extra=(("location", self.root_redirect_to),))
            return

        if path == "/robots.txt" and self.root_mode is not None:
            _ROUTES[f"/{self.root_mode}/robots.txt"](self, body)
            return

        if path in ROBOTS_BODIES:
            self._send(200, ROBOTS_BODIES[path], "text/plain; charset=utf-8", body=body)
            return

        handler = _ROUTES.get(path)
        if handler is not None:
            handler(self, body)
            return

        if path in BAIT_PATHS or path.startswith("/assets/"):
            self._send(200, _HOMEPAGE, "text/html; charset=utf-8", body=body)
            return

        self._send(404, b"not found\n", "text/plain", body=body)

    # ------------------------------------------------------------------ #
    # Failure modes, each reachable at its own robots.txt path
    # ------------------------------------------------------------------ #

    def _missing(self, body: bool) -> None:
        self._send(404, b"Not Found\n", "text/plain", body=body)

    def _forbidden(self, body: bool) -> None:
        self._send(403, b"Forbidden\n", "text/plain", body=body)

    def _server_error(self, body: bool) -> None:
        self._send(500, b"Internal Server Error\n", "text/plain", body=body)

    def _rate_limited(self, body: bool) -> None:
        self._send(
            429,
            b"Too Many Requests\n",
            "text/plain",
            body=body,
            extra=(("Retry-After", "2"),),
        )

    def _challenge(self, body: bool) -> None:
        """A challenge page, served the way a bot-protection service serves one."""
        self._send(
            403,
            _CHALLENGE,
            "text/html; charset=utf-8",
            body=body,
            extra=(
                ("cf-mitigated", "challenge"),
                ("cf-ray", "0000000000000000-TEST"),
                ("server", "cloudflare"),
                ("set-cookie", "__cf_bm=fixture-value; Path=/; HttpOnly; SameSite=Lax"),
            ),
        )

    def _discovery(self, body: bool) -> None:
        """A robots.txt whose lines name other hosts, for the Stage 7a discovery tests.

        ``Host:`` names ``localhost`` on this server's port (an unrelated host to
        ``127.0.0.1`` by the site-root rule, confidence 0.5, so analysed); the
        ``Sitemap:`` names ``127.0.0.2`` (confidence 0.3, recorded only); a comment
        mentions a non-standard robots.txt. The sitemap is never requested.
        """
        port = self.server.server_port  # type: ignore[attr-defined]
        payload = (
            "# legacy rules also live at /shop/robots.txt\n"
            "User-agent: *\n"
            "Disallow: /admin\n"
            f"Host: localhost:{port}\n"
            f"Sitemap: http://127.0.0.2:{port}/sitemap.xml\n"
        ).encode()
        self._send(200, payload, "text/plain; charset=utf-8", body=body)

    def _html_soft_404(self, body: bool) -> None:
        """200 with an HTML body: looks fine, is not a robots.txt."""
        self._send(200, _HOMEPAGE, "text/html; charset=utf-8", body=body)

    def _wrong_type(self, body: bool) -> None:
        """A real robots.txt served as ``application/octet-stream``."""
        self._send(200, ROBOTS_BODIES["/robots.txt"], "application/octet-stream", body=body)

    def _oversize(self, body: bool) -> None:
        """Larger than the 512 KiB storage cap, to exercise truncation."""
        payload = b"User-agent: *\n" + b"Disallow: /x\n" * 60_000
        self._send(200, payload, "text/plain", body=body)

    def _gzipped(self, body: bool) -> None:
        payload = gzip.compress(ROBOTS_BODIES["/robots.txt"])
        self._send(200, payload, "text/plain", body=body, extra=(("content-encoding", "gzip"),))

    def _slow(self, body: bool) -> None:
        time.sleep(1.5)
        self._send(200, ROBOTS_BODIES["/robots.txt"], "text/plain", body=body)

    def _redirect_once(self, body: bool) -> None:
        self._send(301, b"", "text/plain", body=body, extra=(("location", "/robots.txt"),))

    def _redirect_to_homepage(self, body: bool) -> None:
        """In scope going in, out of scope coming out. Must be refused."""
        self._send(302, b"", "text/plain", body=body, extra=(("location", "/"),))

    def _redirect_to_sitemap(self, body: bool) -> None:
        self._send(302, b"", "text/plain", body=body, extra=(("location", "/sitemap.xml"),))

    def _redirect_loop(self, body: bool) -> None:
        self._send(302, b"", "text/plain", body=body, extra=(("location", "/loop/robots.txt"),))

    def _redirect_to_private(self, body: bool) -> None:
        """A public origin pointing at loopback: the SSRF hop check's job."""
        self._send(
            302,
            b"",
            "text/plain",
            body=body,
            extra=(("location", "http://127.0.0.1:9/robots.txt"),),
        )

    def _redirect_to_metadata(self, body: bool) -> None:
        self._send(
            302,
            b"",
            "text/plain",
            body=body,
            extra=(("location", "http://169.254.169.254/robots.txt"),),
        )

    def _no_content_type(self, body: bool) -> None:
        self._send(200, ROBOTS_BODIES["/robots.txt"], None, body=body)

    def _sitemap(self, body: bool) -> None:
        self._send(200, _SITEMAP, "application/xml", body=body)

    # ------------------------------------------------------------------ #

    def _send(
        self,
        status: int,
        payload: bytes,
        content_type: str | None,
        *,
        body: bool,
        extra: tuple[tuple[str, str], ...] = (),
    ) -> None:
        self.send_response(status)
        if content_type is not None:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()
        if body and payload:
            self.wfile.write(payload)


_RouteHandler = Callable[["_Handler", bool], None]

_ROUTES: Final[dict[str, _RouteHandler]] = {
    "/missing/robots.txt": _Handler._missing,
    "/forbidden/robots.txt": _Handler._forbidden,
    "/error/robots.txt": _Handler._server_error,
    "/ratelimited/robots.txt": _Handler._rate_limited,
    "/challenge/robots.txt": _Handler._challenge,
    "/discovery/robots.txt": _Handler._discovery,
    "/soft404/robots.txt": _Handler._html_soft_404,
    "/wrongtype/robots.txt": _Handler._wrong_type,
    "/oversize/robots.txt": _Handler._oversize,
    "/gzip/robots.txt": _Handler._gzipped,
    "/slow/robots.txt": _Handler._slow,
    "/redirect/robots.txt": _Handler._redirect_once,
    "/redirect-homepage/robots.txt": _Handler._redirect_to_homepage,
    "/redirect-sitemap/robots.txt": _Handler._redirect_to_sitemap,
    "/loop/robots.txt": _Handler._redirect_loop,
    "/redirect-private/robots.txt": _Handler._redirect_to_private,
    "/redirect-metadata/robots.txt": _Handler._redirect_to_metadata,
    "/notype/robots.txt": _Handler._no_content_type,
    "/sitemap.xml": _Handler._sitemap,
}


ROOT_MODES: Final[tuple[str, ...]] = tuple(
    sorted(path.split("/")[1] for path in _ROUTES if path.endswith("/robots.txt"))
)
"""The failure modes the root ``/robots.txt`` can be switched to.

Derived from the route table rather than written out again, so a route added
below is immediately available at the root and cannot be forgotten here.
"""


class _Server(ThreadingHTTPServer):
    """``ThreadingHTTPServer`` without the reverse-DNS lookup at bind time.

    ``HTTPServer.server_bind`` calls ``socket.getfqdn()`` to fill in
    ``server_name``, which on this Windows host costs about 300 ms per server.
    Several dozen tests start one, and none reads ``server_name``: the address
    they use comes from ``server_address``. Measured, not guessed — it was the
    largest single cost in the integration suite.
    """

    daemon_threads = True

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)

    def handle_error(self, request: object, client_address: object) -> None:
        """A client that closes a keep-alive socket is not an error.

        Chromium does it on every page close, and the default handler prints a
        ``ConnectionResetError`` traceback per occurrence, which buries the
        browser suite's real output. Anything else is re-raised rather than
        swallowed.
        """
        error = sys.exc_info()[1]
        if isinstance(error, ConnectionError):
            return
        super().handle_error(request, client_address)  # type: ignore[arg-type]


SERVER_STARTED_HOOKS: list[Callable[[FixtureServer], None]] = []
"""Called with each server once it is listening. Empty unless a test-only
plugin registers itself: ``tests/fixtures/request_log.py`` uses it to write
every server's request log for the no-crawl validation report (Stage 10 P2)."""


@dataclass
class FixtureServer:
    """A threaded HTTP server on an ephemeral loopback port."""

    root_mode: str | None = None
    """One of :data:`ROOT_MODES`, or ``None`` to serve the ordinary robots.txt."""

    root_redirect_to: str | None = None
    """An absolute URL the root ``/robots.txt`` redirects to, for chain tests."""

    log: RequestLog = field(default_factory=RequestLog)
    _server: _Server | None = field(default=None, repr=False)
    _thread: threading.Thread | None = field(default=None, repr=False)

    def start(self) -> FixtureServer:
        if self.root_mode is not None and self.root_mode not in ROOT_MODES:
            msg = f"{self.root_mode!r} is not a fixture mode; choose from {ROOT_MODES}"
            raise ValueError(msg)
        handler = type(
            "_BoundHandler",
            (_Handler,),
            {
                "log": self.log,
                "root_mode": self.root_mode,
                "root_redirect_to": self.root_redirect_to,
            },
        )
        self._server = _Server(("127.0.0.1", 0), handler)
        # poll_interval, not the 0.5 s default: shutdown() blocks until the
        # serve_forever loop next checks its flag, so the default charged every
        # test that starts a server half a second on the way out.
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": POLL_INTERVAL_SECONDS},
            daemon=True,
        )
        self._thread.start()
        for hook in tuple(SERVER_STARTED_HOOKS):
            hook(self)
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    @property
    def port(self) -> int:
        if self._server is None:
            msg = "the fixture server is not running"
            raise RuntimeError(msg)
        return int(self._server.server_address[1])

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def url(self, path: str) -> str:
        return f"{self.origin}{path}"

    def __enter__(self) -> FixtureServer:
        return self.start()

    def __exit__(self, *_exc: object) -> None:
        self.stop()
