"""Ambient dependencies, injected rather than reached for.

Time, identity, rate limiting and report writing are ports so the domain and the
use cases stay deterministic under test. There is no module-level clock, no
global ID counter and no module-level cache anywhere in the application layer —
the legacy system's global pattern cache is the reason that is written down
(``docs/AUDIT.md`` R-02).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum, unique
from typing import Protocol, runtime_checkable

__all__ = [
    "Clock",
    "ExportRequest",
    "IdGenerator",
    "RateLimiter",
    "ReportFormat",
    "ReportWriter",
]


@runtime_checkable
class Clock(Protocol):
    """Timezone-aware time only. A naive datetime is a bug."""

    def now(self) -> datetime: ...

    async def sleep(self, seconds: float) -> None: ...


@runtime_checkable
class IdGenerator(Protocol):
    def new_id(self, prefix: str) -> str: ...

    def new_correlation_id(self) -> str: ...


@runtime_checkable
class RateLimiter(Protocol):
    """Per-origin politeness. One limiter, used by every adapter.

    The legacy system had two independent request schedulers
    (``docs/AUDIT.md`` R-13), so its real outbound rate was whatever the sum
    happened to be. Here the orchestrator owns the only one.
    """

    async def acquire(self, host: str) -> None:
        """Wait until a request to this host is allowed. Default ≤ 1 per second."""
        ...

    def hold(self, host: str) -> AbstractAsyncContextManager[None]:
        """Cap the requests open on this host at once. Default one.

        Spacing (``acquire``) bounds request starts; this bounds requests in
        flight. A slow origin at one start per second would otherwise have
        several requests open together.
        """
        ...

    def note_retry_after(self, host: str, seconds: float) -> None:
        """Honour a ``Retry-After``: hold this host off for at least that long."""
        ...

    def is_tripped(self, host: str) -> bool:
        """Has this host's circuit breaker opened?"""
        ...

    def note_failure(self, host: str) -> None:
        """Count a technical failure against this host; enough of them open its breaker."""
        ...

    def note_success(self, host: str) -> None:
        """The host answered: reset its failure count and close its breaker."""
        ...


@unique
class ReportFormat(StrEnum):
    JSON = "json"
    CSV = "csv"
    XLSX = "xlsx"
    TXT = "txt"


@dataclass(frozen=True, slots=True)
class ExportRequest:
    run_id: str
    report_format: ReportFormat
    include_history: bool = False
    include_diagnostics: bool = True
    origin_ids: Sequence[str] | None = None


@runtime_checkable
class ReportWriter(Protocol):
    """Writes a report as a byte stream.

    Streaming, not a returned buffer: a run of thousands of origins with full
    rule detail must never be assembled in memory.
    """

    report_format: ReportFormat

    def content_type(self) -> str: ...

    def filename(self, request: ExportRequest) -> str: ...

    async def write(self, request: ExportRequest) -> AsyncIterator[bytes]: ...
