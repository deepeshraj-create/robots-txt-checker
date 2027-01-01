"""A loopback server that answers badly: cut off, stalled, or not at all.

``tests/fixtures/server.py`` is a real HTTP server, so it always finishes what it
starts. The failures here happen *below* a finished answer, so this one writes
the exact bytes a test gives it and then closes the connection, or holds it open.

Every request line is logged, as it is there, so a test can show what each
method asked for and that nothing but ``/robots.txt`` was.
"""

from __future__ import annotations

import socket
import threading
from dataclasses import dataclass, field
from types import TracebackType
from typing import Final

__all__ = ["HEALTHY", "BrokenServer", "Reply", "head"]

HOLD_SECONDS: Final = 30.0
"""Longer than any test's timeout. ``stop`` releases it, so nobody waits this long."""


def head(status: str, *headers: str, length: int = 5000) -> bytes:
    """A status line and headers promising ``length`` bytes that may never come."""
    lines = (f"HTTP/1.1 {status}", "Content-Type: text/plain", *headers, f"Content-Length: {length}")
    return "\r\n".join(lines).encode("latin-1") + b"\r\n\r\n"


@dataclass(frozen=True, slots=True)
class Reply:
    """What one connection is sent, and what happens to it then."""

    payload: bytes = b""
    hold: bool = False
    """Keep the connection open and silent instead of closing it."""


_BODY: Final = b"User-agent: *\nDisallow: /admin\n"
HEALTHY: Final = Reply(head("200 OK", "Connection: close", length=len(_BODY)) + _BODY)


@dataclass
class BrokenServer:
    """Sends ``replies`` in order, one per request; the last one repeats."""

    replies: tuple[Reply, ...] = (Reply(),)
    paths: list[str] = field(default_factory=list)
    user_agents: list[str] = field(default_factory=list)
    _socket: socket.socket | None = field(default=None, repr=False)
    _stopped: threading.Event = field(default_factory=threading.Event, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def origin(self) -> str:
        assert self._socket is not None, "the server is not running"
        return f"http://127.0.0.1:{self._socket.getsockname()[1]}"

    def __enter__(self) -> BrokenServer:
        self._socket = socket.create_server(("127.0.0.1", 0))
        threading.Thread(target=self._accept, args=(self._socket,), daemon=True).start()
        return self

    def __exit__(
        self, _kind: type[BaseException] | None, _error: BaseException | None, _trace: TracebackType | None
    ) -> None:
        self._stopped.set()
        if self._socket is not None:
            self._socket.close()

    def _accept(self, listener: socket.socket) -> None:
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection: socket.socket) -> None:
        with connection:
            try:
                request = connection.recv(65536)
                if not request:
                    return  # a browser's speculative connection, which never asked for anything
                reply = self._record(request.decode("latin-1"))
                if reply.payload:
                    connection.sendall(reply.payload)
                if reply.hold:
                    self._stopped.wait(HOLD_SECONDS)
            except OSError:
                return

    def _record(self, request: str) -> Reply:
        lines = request.split("\r\n")
        agents = [line.partition(":")[2].strip() for line in lines if line.lower().startswith("user-agent:")]
        with self._lock:
            reply = self.replies[min(len(self.paths), len(self.replies) - 1)]
            self.paths.append(lines[0].split(" ")[1])
            self.user_agents.extend(agents)
        return reply
