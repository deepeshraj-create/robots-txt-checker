"""The job-queue port.

A database table is the queue (ADR 0004). Jobs are idempotent, keyed by
``(run_id, origin_id, resource_id)``, claimed under a lease with a heartbeat so a
crashed worker's work is reclaimed rather than lost, and retried with jittered
backoff for transient errors only.

A refusal or a challenge is a *result*, not a failure, and is never retried.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum, unique
from typing import Protocol, runtime_checkable

__all__ = ["JobClaim", "JobKey", "JobQueue", "JobRecord", "JobState", "JobType"]


@unique
class JobType(StrEnum):
    RETRIEVE_ROBOTS = "retrieve_robots"
    REANALYSE_DOCUMENT = "reanalyse_document"
    DISCOVER_HOSTS = "discover_hosts"
    FETCH_HISTORY = "fetch_history"
    BUILD_EXPORT = "build_export"
    REFRESH_PROVIDER_RANGES = "refresh_provider_ranges"


@unique
class JobState(StrEnum):
    PENDING = "pending"
    LEASED = "leased"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class JobKey:
    """The idempotency key. Enqueueing the same key twice is a no-op."""

    run_id: str
    job_type: JobType
    origin_id: str | None = None
    resource_id: str | None = None

    def __str__(self) -> str:
        parts = [self.run_id, str(self.job_type), self.origin_id or "-", self.resource_id or "-"]
        return ":".join(parts)


@dataclass(frozen=True, slots=True)
class JobRecord:
    job_id: str
    key: JobKey
    state: JobState
    attempts: int
    max_attempts: int
    payload: str
    created_at: datetime
    not_before: datetime | None = None
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    last_error: str | None = None

    @property
    def exhausted(self) -> bool:
        return self.attempts >= self.max_attempts


@dataclass(frozen=True, slots=True)
class JobClaim:
    """A leased job. The worker must heartbeat until it finishes or releases."""

    job: JobRecord
    lease_owner: str
    lease_expires_at: datetime


@runtime_checkable
class JobQueue(Protocol):
    async def enqueue(self, records: Sequence[JobRecord]) -> int:
        """Add jobs, skipping keys already present. Returns how many were added."""
        ...

    async def claim(
        self, *, owner: str, job_types: Sequence[JobType], lease_seconds: float, now: datetime
    ) -> JobClaim | None:
        """Atomically lease one runnable job, or ``None`` if there is nothing to do.

        Must be safe under concurrent workers: ``FOR UPDATE SKIP LOCKED`` on
        Postgres, an ``IMMEDIATE`` transaction on SQLite.
        """
        ...

    async def heartbeat(self, job_id: str, *, owner: str, lease_expires_at: datetime) -> bool:
        """Extend a lease. ``False`` if the lease was lost, and the worker must stop."""
        ...

    async def complete(self, job_id: str, *, owner: str) -> None: ...

    async def fail(self, job_id: str, *, owner: str, error: str, retry_at: datetime | None) -> None:
        """Record a failure. ``retry_at`` is ``None`` for a permanent failure."""
        ...

    async def release(self, job_id: str, *, owner: str) -> None:
        """Give a job back on shutdown, so nothing waits for a lease to expire."""
        ...

    async def defer(self, job_id: str, *, owner: str, until: datetime, reason: str) -> None:
        """Put a leased job back until ``until`` without spending an attempt.

        For work that must not run *yet* — a host whose circuit breaker is open —
        as opposed to work that failed. Deferring is not retrying: nothing was sent.
        """
        ...

    async def cancel_run(self, run_id: str) -> int: ...

    async def requeue_run(self, run_id: str, *, now: datetime) -> int:
        """Put a run's failed and cancelled jobs back to ``PENDING`` with fresh attempts.

        Resuming (Stage 9b). Done jobs are left alone, and a requeued job whose
        origin is already stored completes without a request (ADR 0021 §3).
        """
        ...

    async def reclaim_expired(self, *, now: datetime, limit: int = 100) -> int:
        """Return expired leases to ``PENDING``. Returns how many were reclaimed."""
        ...

    async def pending_count(self, run_id: str) -> int: ...

    async def failed_for_run(self, run_id: str, *, limit: int = 50) -> list[JobRecord]:
        """A run's permanently failed jobs, oldest first: the origins with no stored result."""
        ...
