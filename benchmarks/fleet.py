"""The benchmark fixture fleet: one loopback address per origin, all in one process.

Why one address per origin: the platform's rate limiter is keyed by host name
(``analyse_origin.py`` ``_hold(resource.origin.host)``, ``http.py``
``acquire(current.host)``), so a thousand origins that differ only by port are
one host and get one request per second between them. Distinct loopback
addresses (``127.0.1.1``, ``127.0.1.2``, ...) are distinct hosts, so the
default politeness limits apply per origin as they would on real sites.

The fleet writes a **manifest**: the exact ``(address, port)`` pairs it is
listening on. The manifest comes from the fleet, never from benchmark input,
and it is the whole allow-list of the benchmark's network guard
(``isolation.FixtureOnlyGuard``).

Every request is logged with the address and port it arrived on, so a report
can show from the fleet's own log that only ``/robots.txt`` was requested.

Run as its own process for a benchmark, so its memory is never counted as the
platform's::

    python -m benchmarks.fleet --origins 10 --manifest m.json --log requests.jsonl

It prints ``ready`` once every address is bound and the manifest is written,
and stops when a line arrives on stdin or stdin closes. ``Fleet`` runs the same
servers on a background thread, for tests.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import functools
import ipaddress
import json
import sys
import threading
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path
from typing import Final, Literal

__all__ = [
    "FIRST_ADDRESS",
    "MODES",
    "CannedResponse",
    "Endpoint",
    "EndpointSpec",
    "Fleet",
    "FleetManifest",
    "FleetRequest",
    "loopback_addresses",
    "robots_body",
]

FIRST_ADDRESS: Final = ipaddress.IPv4Address("127.0.1.1")
"""The first fleet address. ``127.0.0.1`` is deliberately never used, so a test
can show that the ordinary loopback address is refused when it is not listed."""

LOOPBACK: Final = ipaddress.IPv4Network("127.0.0.0/8")
UNPRIVILEGED_PORT_FLOOR: Final = 1024
MAX_PORT: Final = 65535
MAX_REQUEST_HEAD_BYTES: Final = 16 * 1024
SLOW_SECONDS: Final = 1.5
"""The same delay as ``tests/fixtures/server.py`` ``_slow``."""
READ_TIMEOUT_SECONDS: Final = 10.0

type Mode = Literal[
    "valid",
    "missing",
    "forbidden",
    "server_error",
    "slow",
    "redirect",
    "redirect_private",
    "redirect_metadata",
    "canned",
    "drop",
]

MODES: Final[tuple[Mode, ...]] = (
    "valid",
    "missing",
    "forbidden",
    "server_error",
    "slow",
    "redirect",
    "redirect_private",
    "redirect_metadata",
    "canned",
    "drop",
)

PRIVATE_REDIRECT_TARGET: Final = "http://127.0.0.1:9/robots.txt"
"""Loopback on a port no fleet member uses: the hop check must refuse it."""
METADATA_REDIRECT_TARGET: Final = "http://169.254.169.254/robots.txt"


def loopback_addresses(count: int) -> tuple[str, ...]:
    """``count`` distinct loopback addresses from ``127.0.1.1``.

    Addresses ending in ``.0`` or ``.255`` are skipped: valid on loopback, but
    they read like network and broadcast addresses in a report.
    """
    if count < 0:
        msg = "count must not be negative"
        raise ValueError(msg)
    found: list[str] = []
    candidate = int(FIRST_ADDRESS)
    while len(found) < count:
        address = ipaddress.IPv4Address(candidate)
        if address not in LOOPBACK:
            msg = f"not enough loopback addresses for {count} origins"
            raise ValueError(msg)
        if address.packed[-1] not in (0, 255):
            found.append(str(address))
        candidate += 1
    return tuple(found)


def robots_body(size: int, *, seed: int = 0) -> bytes:
    """A syntactically valid robots.txt of exactly ``size`` bytes (at least the header).

    Deterministic, so two runs serve the same bytes.
    """
    header = b"User-agent: *\n"
    lines: list[bytes] = [header]
    total = len(header)
    index = 0
    while total < size:
        line = f"Disallow: /p{seed}/{index}\n".encode()
        lines.append(line)
        total += len(line)
        index += 1
    return b"".join(lines)[: max(size, len(header))]


@dataclass(frozen=True, slots=True)
class CannedResponse:
    """A fixed answer for ``canned`` mode: a synthetic diagnostics sample (Stage 10 P4).

    Served only for ``GET``/``HEAD /robots.txt``, like every other mode;
    anything else is still a logged 404. Headers are written as given, after
    ``Content-Length`` and ``Connection: close``, which the fleet sets itself.
    """

    status: int
    headers: tuple[tuple[str, str], ...] = ()
    body: bytes = b""


@dataclass(frozen=True, slots=True)
class EndpointSpec:
    """What one fleet member serves, before it is bound."""

    mode: Mode = "valid"
    size: int = 256
    """Body size for ``valid`` (bytes)."""
    redirect_to: int | None = None
    """For ``redirect``: the index of the fleet member to redirect to."""
    canned: CannedResponse | None = None
    """For ``canned``: the response to serve."""


@dataclass(frozen=True, slots=True)
class Endpoint:
    """One bound fleet member."""

    address: str
    port: int
    mode: Mode = "valid"
    size: int = 256
    location: str | None = None

    @property
    def origin(self) -> str:
        return f"http://{self.address}:{self.port}"


@dataclass(frozen=True, slots=True)
class FleetManifest:
    """The exact ``(address, port)`` pairs the fleet listens on.

    Validated on construction: every address is a canonical IPv4 loopback
    literal and every port is unprivileged, so a manifest can never open a
    private-network, metadata or IPv6 address however it was produced.
    """

    endpoints: tuple[Endpoint, ...] = ()
    _pairs: frozenset[tuple[str, int]] = field(default=frozenset(), init=False, repr=False)

    def __post_init__(self) -> None:
        pairs: set[tuple[str, int]] = set()
        for endpoint in self.endpoints:
            _validate_pair(endpoint.address, endpoint.port)
            pair = (endpoint.address, endpoint.port)
            if pair in pairs:
                msg = f"duplicate fleet endpoint {endpoint.address}:{endpoint.port}"
                raise ValueError(msg)
            pairs.add(pair)
        object.__setattr__(self, "_pairs", frozenset(pairs))

    @property
    def pairs(self) -> frozenset[tuple[str, int]]:
        return self._pairs

    @property
    def origins(self) -> tuple[str, ...]:
        return tuple(endpoint.origin for endpoint in self.endpoints)

    def allows(self, address: str, port: int | None) -> bool:
        return port is not None and (address, port) in self._pairs

    def to_json(self) -> str:
        return json.dumps(
            {
                "endpoints": [
                    {
                        "address": e.address,
                        "port": e.port,
                        "mode": e.mode,
                        "size": e.size,
                        "location": e.location,
                    }
                    for e in self.endpoints
                ]
            },
            indent=2,
        )

    @classmethod
    def from_json(cls, text: str) -> FleetManifest:
        raw = json.loads(text)
        endpoints = []
        for item in raw["endpoints"]:
            mode = item["mode"]
            if mode not in MODES:
                msg = f"unknown fleet mode {mode!r}"
                raise ValueError(msg)
            endpoints.append(
                Endpoint(
                    address=str(item["address"]),
                    port=int(item["port"]),
                    mode=mode,
                    size=int(item["size"]),
                    location=item.get("location"),
                )
            )
        return cls(tuple(endpoints))

    def write(self, path: Path) -> None:
        """Write atomically, so a reader never sees half a manifest."""
        partial = path.with_name(path.name + ".partial")
        partial.write_text(self.to_json(), encoding="utf-8")
        partial.replace(path)

    @classmethod
    def read(cls, path: Path) -> FleetManifest:
        return cls.from_json(path.read_text(encoding="utf-8"))


def _validate_pair(address: str, port: int) -> None:
    try:
        parsed = ipaddress.IPv4Address(address)
    except ValueError as error:
        msg = f"fleet address {address!r} is not an IPv4 literal"
        raise ValueError(msg) from error
    if str(parsed) != address:
        msg = f"fleet address {address!r} is not in canonical form"
        raise ValueError(msg)
    if parsed not in LOOPBACK:
        msg = f"fleet address {address} is not loopback"
        raise ValueError(msg)
    if not UNPRIVILEGED_PORT_FLOOR <= port <= MAX_PORT:
        msg = f"fleet port {port} is outside {UNPRIVILEGED_PORT_FLOOR}-{MAX_PORT}"
        raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class FleetRequest:
    """One request as a fleet member saw it."""

    address: str
    port: int
    method: str
    path: str
    at: float
    done: float | None = None
    """When the answer was written and the connection closed (P6 reads in-flight requests
    from ``at`` to ``done``). ``None`` while the request is still open."""

    def as_dict(self) -> dict[str, object]:
        return {
            "address": self.address,
            "port": self.port,
            "method": self.method,
            "path": self.path,
            "at": self.at,
            "done": self.done,
        }


_REASONS: Final = {
    200: "OK",
    301: "Moved Permanently",
    302: "Found",
    403: "Forbidden",
    404: "Not Found",
    500: "Internal Server Error",
}


def _reason(status: int) -> str:
    try:
        return _REASONS.get(status) or HTTPStatus(status).phrase
    except ValueError:
        return "Unknown"


def _canned(response: CannedResponse, *, head: bool) -> bytes:
    body = b"" if head else response.body
    lines = [
        f"HTTP/1.1 {response.status} {_reason(response.status)}",
        f"Content-Length: {len(body)}",
        "Connection: close",
    ]
    for name, value in response.headers:
        if name.lower() in ("content-length", "connection") or "\r" in value or "\n" in value:
            msg = f"a canned response may not set {name!r} or a multi-line value"
            raise ValueError(msg)
        lines.append(f"{name}: {value}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body


def _response(status: int, body: bytes, *, location: str | None = None) -> bytes:
    headers = [
        f"HTTP/1.1 {status} {_reason(status)}",
        "Content-Type: text/plain; charset=utf-8",
        f"Content-Length: {len(body)}",
        "Connection: close",
    ]
    if location is not None:
        headers.append(f"Location: {location}")
    return ("\r\n".join(headers) + "\r\n\r\n").encode("ascii") + body


@dataclass
class _Member:
    spec: EndpointSpec
    address: str
    server: asyncio.Server | None = None
    port: int = 0
    location: str | None = None


class Fleet:
    """The fleet's servers on one event loop, on a background thread."""

    def __init__(self, specs: Sequence[EndpointSpec]) -> None:
        addresses = loopback_addresses(len(specs))
        self._members = [_Member(spec, address) for spec, address in zip(specs, addresses, strict=True)]
        self._requests: list[FleetRequest] = []
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stop: asyncio.Event | None = None
        self._error: BaseException | None = None
        self.manifest = FleetManifest()

    # -- lifecycle ------------------------------------------------------- #

    def start(self, *, timeout: float = 60.0) -> FleetManifest:
        self._thread = threading.Thread(target=self._run, name="benchmark-fleet", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            msg = "the fleet did not bind in time"
            raise TimeoutError(msg)
        if self._error is not None:
            raise RuntimeError("the fleet failed to start") from self._error
        return self.manifest

    def stop(self) -> None:
        loop, stop = self._loop, self._stop
        if loop is not None and stop is not None and not loop.is_closed():
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(stop.set)
        if self._thread is not None:
            self._thread.join(timeout=30)
            self._thread = None

    def __enter__(self) -> Fleet:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    @property
    def requests(self) -> tuple[FleetRequest, ...]:
        with self._lock:
            return tuple(self._requests)

    # -- the loop -------------------------------------------------------- #

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        try:
            loop.run_until_complete(self._serve())
        except BaseException as error:  # reported to start(), never swallowed
            self._error = error
            self._ready.set()
        finally:
            loop.close()

    async def _serve(self) -> None:
        self._stop = asyncio.Event()
        try:
            for member in self._members:
                member.server = await asyncio.start_server(
                    functools.partial(self._handle, member), host=member.address, port=0
                )
                sockets = member.server.sockets
                member.port = int(sockets[0].getsockname()[1])
            for member in self._members:
                member.location = self._location(member)
            self.manifest = FleetManifest(
                tuple(
                    Endpoint(
                        address=m.address,
                        port=m.port,
                        mode=m.spec.mode,
                        size=m.spec.size,
                        location=m.location,
                    )
                    for m in self._members
                )
            )
        except BaseException as error:
            self._error = error
            self._ready.set()
            await self._close_all()
            return
        self._ready.set()
        await self._stop.wait()
        await self._close_all()

    async def _close_all(self) -> None:
        for member in self._members:
            if member.server is not None:
                member.server.close()
                await member.server.wait_closed()
                member.server = None

    def _location(self, member: _Member) -> str | None:
        mode = member.spec.mode
        if mode == "redirect_private":
            return PRIVATE_REDIRECT_TARGET
        if mode == "redirect_metadata":
            return METADATA_REDIRECT_TARGET
        if mode == "redirect":
            index = member.spec.redirect_to
            if index is None or not 0 <= index < len(self._members):
                msg = "a redirect member needs redirect_to: the index of another member"
                raise ValueError(msg)
            target = self._members[index]
            return f"http://{target.address}:{target.port}/robots.txt"
        return None

    async def _handle(
        self, member: _Member, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), READ_TIMEOUT_SECONDS)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError, ConnectionError):
            writer.close()
            return
        if len(head) > MAX_REQUEST_HEAD_BYTES:
            writer.close()
            return
        request_line = head.split(b"\r\n", 1)[0].decode("latin-1")
        parts = request_line.split(" ")
        method = parts[0] if parts else ""
        path = parts[1] if len(parts) > 1 else ""
        with self._lock:
            self._requests.append(FleetRequest(member.address, member.port, method, path, time.time()))
            index = len(self._requests) - 1
        try:
            writer.write(await self._answer(member, method, path))
            with contextlib.suppress(ConnectionError):
                await writer.drain()
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()
        finally:
            with self._lock:
                self._requests[index] = dataclasses.replace(self._requests[index], done=time.time())

    async def _answer(  # noqa: PLR0911 - one return per fixture mode
        self, member: _Member, method: str, path: str
    ) -> bytes:
        if method not in ("GET", "HEAD") or path.split("?", 1)[0] != "/robots.txt":
            # Bait is not served: anything but the root robots.txt is a 404,
            # and it is in the request log, which is what a report checks.
            return _response(404, b"not found\n")
        mode = member.spec.mode
        body = b""
        if mode == "valid":
            body = robots_body(member.spec.size, seed=int(ipaddress.IPv4Address(member.address)))
            return _response(200, body if method == "GET" else b"")
        if mode == "slow":
            await asyncio.sleep(SLOW_SECONDS)
            return _response(200, robots_body(member.spec.size) if method == "GET" else b"")
        if mode == "missing":
            return _response(404, b"Not Found\n")
        if mode == "forbidden":
            return _response(403, b"Forbidden\n")
        if mode == "server_error":
            return _response(500, b"Internal Server Error\n")
        if mode == "drop":
            # The request is read and logged, then the connection is closed with
            # no answer at all: a no-answer case the ladder may escalate past
            # (P4's positive control, so "no escalation after a refusal" cannot
            # pass merely because nothing ever escalates).
            return b""
        if mode == "canned":
            if member.spec.canned is None:
                return _response(500, b"canned member without a response\n")
            return _canned(member.spec.canned, head=method == "HEAD")
        return _response(302, body, location=member.location)


def write_requests(path: Path, requests: Iterable[FleetRequest]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for request in requests:
            handle.write(json.dumps(request.as_dict()) + "\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmarks.fleet")
    parser.add_argument("--origins", type=int, required=True)
    parser.add_argument("--mode", choices=MODES, default="valid")
    parser.add_argument("--size", type=int, default=256)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--log", type=Path, required=True)
    args = parser.parse_args(argv)

    fleet = Fleet([EndpointSpec(mode=args.mode, size=args.size) for _ in range(args.origins)])
    manifest = fleet.start()
    manifest.write(args.manifest)
    print("ready", flush=True)
    try:
        sys.stdin.readline()  # a line, or EOF when the harness closes the pipe
    finally:
        fleet.stop()
        write_requests(args.log, fleet.requests)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
