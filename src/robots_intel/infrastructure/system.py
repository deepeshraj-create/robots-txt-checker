"""The ambient dependencies: time, identity and politeness.

All three are ports rather than module-level globals, so a use case is
deterministic under test and nothing anywhere reaches for ``datetime.now()`` or
a module-level cache. The legacy system's global pattern cache and its two
independent request schedulers (``docs/AUDIT.md`` R-02, R-13) are why that is a
rule here and not a preference.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime

from robots_intel.application.ports.system import Clock

__all__ = [
    "PrefixedIdGenerator",
    "SystemClock",
    "TokenBucketRateLimiter",
    "worker_name",
]

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
"""Crockford base32: no I, L, O or U, so an identifier read aloud or copied out
of a log cannot be mistyped into a different one."""


class SystemClock:
    """Wall-clock time, always timezone-aware."""

    def now(self) -> datetime:
        return datetime.now(tz=UTC)

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


@dataclass(slots=True)
class PrefixedIdGenerator:
    """Sortable, prefixed identifiers: ``run_01JQ…``.

    Lexicographically ordered by creation time, like a ULID, so rows sort by id
    without a second index and a log line's id says roughly when it happened.
    The prefix is there for the human reading the log: ``att_`` and ``org_``
    cannot be confused the way two bare UUIDs can.
    """

    entropy_bytes: int = 10

    def new_id(self, prefix: str) -> str:
        return f"{prefix}_{self._timestamp()}{self._random(16)}"

    def new_correlation_id(self) -> str:
        """One id for one logical operation, carried through every log line."""
        return f"cor_{self._timestamp()}{self._random(16)}"

    @staticmethod
    def _timestamp() -> str:
        """Milliseconds since the epoch, base32, fixed width and sortable."""
        value = int(time.time() * 1000)
        digits = []
        for _ in range(10):
            value, remainder = divmod(value, 32)
            digits.append(_ALPHABET[remainder])
        return "".join(reversed(digits))

    @staticmethod
    def _random(length: int) -> str:
        return "".join(secrets.choice(_ALPHABET) for _ in range(length))


def worker_name() -> str:
    """A lease owner that identifies the process.

    Host and pid, so an expired lease in the jobs table can be traced to the
    process that abandoned it.
    """
    host = os.environ.get("HOSTNAME") or os.environ.get("COMPUTERNAME") or "unknown"
    return f"{host}:{os.getpid()}"


@dataclass
class TokenBucketRateLimiter:
    """One request per host per interval, plus ``Retry-After`` and a breaker.

    A token bucket with a capacity of one, which is a plain minimum interval:
    the default is at most one request per second per host, and there is no
    burst allowance because a burst is exactly what a small origin cannot
    absorb.

    Three things it also owns, because the alternative is each adapter owning
    its own and the real outbound rate being their sum:

    * ``note_retry_after`` — an explicit ``Retry-After`` holds the host off for
      at least that long, bounded so a hostile or mistaken header cannot stall
      a run indefinitely;
    * a per-host circuit breaker — after repeated failures the host is left
      alone rather than hammered;
    * an in-flight cap — ``hold`` — because spacing bounds request *starts*
      only: a five-second response at one start per second is five requests
      open on the host at once;
    * the clock comes from the ``Clock`` port, so a test proves the waiting
      without waiting.

    The interval is a floor and is never jittered: jitter belongs to
    ``backoff_delay`` (CF-20), and a downward-jittered floor would be a request
    sooner than promised. ADR 0012.
    """

    requests_per_second: float = 1.0
    max_retry_after_seconds: float = 300.0
    failure_threshold: int = 5
    breaker_seconds: float = 60.0
    max_in_flight_per_host: int = 1

    clock: Clock = field(default_factory=SystemClock)
    _next_allowed: dict[str, float] = field(default_factory=dict, repr=False)
    _failures: dict[str, int] = field(default_factory=dict, repr=False)
    _tripped_until: dict[str, float] = field(default_factory=dict, repr=False)
    _locks: dict[str, asyncio.Lock] = field(default_factory=dict, repr=False)
    _slots: dict[str, asyncio.Semaphore] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if not self.requests_per_second > 0:
            msg = f"requests_per_second must be positive, got {self.requests_per_second}"
            raise ValueError(msg)
        if self.max_in_flight_per_host < 1:
            msg = f"max_in_flight_per_host must be at least 1, got {self.max_in_flight_per_host}"
            raise ValueError(msg)

    @property
    def interval(self) -> float:
        return 1.0 / self.requests_per_second

    async def acquire(self, host: str) -> None:
        """Wait until a request to this host is allowed.

        Serialised per host by a lock, so ten concurrent origins on one host
        queue behind each other instead of all reading the same "next allowed"
        instant and firing together.
        """
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            now = self._monotonic()
            wait = max(self._next_allowed.get(host, now) - now, 0.0)
            if wait > 0:
                await self.clock.sleep(wait)
                now = self._monotonic()
            self._next_allowed[host] = now + self.interval

    @asynccontextmanager
    async def hold(self, host: str) -> AsyncIterator[None]:
        """Keep at most ``max_in_flight_per_host`` requests open on this host.

        Held by ``AnalyseOrigin`` around the whole ladder for one origin, not
        by the adapters around each hop: a same-host redirect calls
        ``acquire`` inside the hold, which takes a different lock, so the cap
        cannot deadlock against itself. Released on cancellation like any
        ``async with``.
        """
        slot = self._slots.setdefault(host, asyncio.Semaphore(self.max_in_flight_per_host))
        async with slot:
            yield

    def note_retry_after(self, host: str, seconds: float) -> None:
        """Honour a ``Retry-After``, bounded."""
        bounded = min(max(seconds, 0.0), self.max_retry_after_seconds)
        candidate = self._monotonic() + bounded
        self._next_allowed[host] = max(self._next_allowed.get(host, 0.0), candidate)

    def note_failure(self, host: str) -> None:
        self._failures[host] = self._failures.get(host, 0) + 1
        if self._failures[host] >= self.failure_threshold:
            self._tripped_until[host] = self._monotonic() + self.breaker_seconds

    def note_success(self, host: str) -> None:
        self._failures.pop(host, None)
        self._tripped_until.pop(host, None)

    def is_tripped(self, host: str) -> bool:
        until = self._tripped_until.get(host)
        if until is None:
            return False
        if self._monotonic() >= until:
            self._tripped_until.pop(host, None)
            self._failures.pop(host, None)
            return False
        return True

    def _monotonic(self) -> float:
        """Seconds on a monotonic scale derived from the injected clock.

        Taken from the clock rather than ``time.monotonic()`` so a test can
        drive it, and expressed as a POSIX timestamp so the arithmetic is plain.
        """
        return self.clock.now().timestamp()
