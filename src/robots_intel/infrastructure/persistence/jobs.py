"""The job queue: a table, a lease and a heartbeat (ADR 0004).

No Celery and no Redis. A run of 50,000 origins is a table of 50,000 rows that
survives a restart, and "what is this run still waiting on?" is a query rather
than an opaque broker's internal state.

How a job is claimed, and why it is safe under concurrent workers:

1. A candidate is selected — pending, due, of a type this worker handles,
   ordered by priority then by how long it has been waiting. On PostgreSQL the
   select takes ``FOR UPDATE SKIP LOCKED`` so two workers do not queue behind
   the same row.
2. The claim itself is a **conditional update**: ``WHERE job_id = ? AND state =
   'pending'``. If another worker won, the update touches no rows and this one
   moves to the next candidate. That compare-and-set is what makes the claim
   atomic, on either backend, without relying on lock semantics that differ
   between them.

``attempts`` is incremented when a job is *claimed*, not when it fails. A worker
that crashes mid-job would otherwise be re-leased the same job forever; counting
claims means a job that keeps killing its worker is eventually marked failed with
the reason recorded.

A refusal, a challenge or a 404 is a *result*. It is recorded by the use case and
the job completes. Only a transient fault — a timeout, a connection failure, a
5xx — is ever retried.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, Result, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from robots_intel.application.ports.jobs import (
    JobClaim,
    JobKey,
    JobRecord,
    JobState,
    JobType,
)
from robots_intel.infrastructure.persistence.tables import JobRow

__all__ = ["SqlJobQueue", "backoff_delay"]

BASE_BACKOFF_SECONDS = 2.0
MAX_BACKOFF_SECONDS = 300.0
CLAIM_CANDIDATES = 8
"""How many candidates to try before giving up a claim round.

Bounded so a worker losing every race under heavy contention returns promptly
and tries again, rather than scanning the whole queue.
"""


def backoff_delay(attempt: int, *, jitter: random.Random | None = None) -> float:
    """Exponential backoff with full jitter, capped.

    Jitter matters more than the curve: without it, a hundred origins behind one
    failing CDN all retry in the same instant, which is both rude and useless.
    """
    ceiling = min(BASE_BACKOFF_SECONDS * 2 ** max(attempt - 1, 0), MAX_BACKOFF_SECONDS)
    source = jitter or random.SystemRandom()
    return source.uniform(BASE_BACKOFF_SECONDS, ceiling) if ceiling > BASE_BACKOFF_SECONDS else ceiling


_TERMINAL = (JobState.DONE.value, JobState.FAILED.value, JobState.CANCELLED.value)


def _rows_affected(result: Result[Any]) -> int:
    """How many rows a DML statement touched.

    ``AsyncSession.execute`` is typed as returning ``Result``; a DML
    statement always returns a ``CursorResult``, which is where ``rowcount``
    lives. The cast says that once, here, instead of at every call site.
    """
    return cast("CursorResult[Any]", result).rowcount


class SqlJobQueue:
    """The ``JobQueue`` port over the ``jobs`` table.

    Owns its own sessions rather than sharing a unit of work: a claim must
    commit immediately and on its own, or a second worker could claim the same
    job while the first one's transaction is still open.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        jitter: random.Random | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._jitter = jitter

    # ----------------------------------------------------------------- #
    # Mapping
    # ----------------------------------------------------------------- #

    @staticmethod
    def _to_record(row: JobRow) -> JobRecord:
        return JobRecord(
            job_id=row.job_id,
            key=JobKey(
                run_id=row.run_id,
                job_type=JobType(row.job_type),
                origin_id=row.origin_id or None,
                resource_id=row.resource_id or None,
            ),
            state=JobState(row.state),
            attempts=row.attempts,
            max_attempts=row.max_attempts,
            payload=row.payload,
            created_at=row.created_at,
            not_before=row.available_at,
            lease_owner=row.lease_owner,
            lease_expires_at=row.lease_expires_at,
            last_error=row.last_error,
        )

    # ----------------------------------------------------------------- #
    # Enqueue
    # ----------------------------------------------------------------- #

    async def enqueue(self, records: Sequence[JobRecord]) -> int:
        """Add jobs, skipping keys already present.

        Re-enqueueing is how a resumed run picks up where it stopped, so a
        duplicate key is expected and is not an error.
        """
        if not records:
            return 0
        added = 0
        async with self._session_factory() as session:
            for record in records:
                key = record.key
                origin_id = key.origin_id or ""
                resource_id = key.resource_id or ""
                existing = await session.scalar(
                    select(JobRow.job_id).where(
                        JobRow.run_id == key.run_id,
                        JobRow.origin_id == origin_id,
                        JobRow.resource_id == resource_id,
                        JobRow.job_type == key.job_type.value,
                    )
                )
                if existing is not None:
                    continue
                session.add(
                    JobRow(
                        job_id=record.job_id,
                        run_id=key.run_id,
                        origin_id=origin_id,
                        resource_id=resource_id,
                        job_type=key.job_type.value,
                        state=record.state.value,
                        attempts=record.attempts,
                        max_attempts=record.max_attempts,
                        available_at=record.not_before or record.created_at,
                        payload=record.payload,
                        created_at=record.created_at,
                        updated_at=record.created_at,
                    )
                )
                added += 1
            await session.commit()
        return added

    # ----------------------------------------------------------------- #
    # Claim and lease
    # ----------------------------------------------------------------- #

    async def claim(
        self,
        *,
        owner: str,
        job_types: Sequence[JobType],
        lease_seconds: float,
        now: datetime,
    ) -> JobClaim | None:
        expires_at = now + timedelta(seconds=lease_seconds)
        wanted = [job_type.value for job_type in job_types]
        if not wanted:
            return None

        async with self._session_factory() as session:
            candidates = select(JobRow.job_id).where(
                JobRow.state == JobState.PENDING.value,
                JobRow.available_at <= now,
                JobRow.job_type.in_(wanted),
                JobRow.attempts < JobRow.max_attempts,
            )
            candidates = candidates.order_by(
                JobRow.priority.desc(), JobRow.available_at, JobRow.job_id
            ).limit(CLAIM_CANDIDATES)
            if session.get_bind().dialect.name == "postgresql":
                candidates = candidates.with_for_update(skip_locked=True)

            for job_id in (await session.scalars(candidates)).all():
                claimed = await session.execute(
                    update(JobRow)
                    .where(JobRow.job_id == job_id, JobRow.state == JobState.PENDING.value)
                    .values(
                        state=JobState.LEASED.value,
                        lease_owner=owner,
                        lease_expires_at=expires_at,
                        heartbeat_at=now,
                        attempts=JobRow.attempts + 1,
                        updated_at=now,
                    )
                )
                if _rows_affected(claimed) != 1:
                    # Another worker won this row. Try the next candidate.
                    continue
                await session.commit()
                row = await session.get(JobRow, job_id)
                if row is None:  # pragma: no cover - just updated it
                    return None
                return JobClaim(job=self._to_record(row), lease_owner=owner, lease_expires_at=expires_at)
            await session.rollback()
        return None

    async def heartbeat(self, job_id: str, *, owner: str, lease_expires_at: datetime) -> bool:
        """Extend a lease, and say whether this worker still holds it.

        ``False`` means the lease was reclaimed while the worker was busy —
        another worker may already be doing this job, so this one must stop
        rather than write a second result.
        """
        async with self._session_factory() as session:
            result = await session.execute(
                update(JobRow)
                .where(
                    JobRow.job_id == job_id,
                    JobRow.lease_owner == owner,
                    JobRow.state == JobState.LEASED.value,
                )
                .values(
                    lease_expires_at=lease_expires_at,
                    heartbeat_at=lease_expires_at,
                    updated_at=lease_expires_at,
                )
            )
            await session.commit()
            return _rows_affected(result) == 1

    # ----------------------------------------------------------------- #
    # Outcomes
    # ----------------------------------------------------------------- #

    async def complete(self, job_id: str, *, owner: str) -> None:
        await self._finish(job_id, owner=owner, state=JobState.DONE, error=None, available_at=None)

    async def fail(self, job_id: str, *, owner: str, error: str, retry_at: datetime | None) -> None:
        """Record a failure.

        ``retry_at`` is ``None`` for a permanent failure. With a retry time the
        job returns to ``PENDING`` and becomes due then — unless its attempts are
        spent, in which case it is marked failed with the last error kept.
        """
        async with self._session_factory() as session:
            row = await session.get(JobRow, job_id)
            if row is None or row.lease_owner != owner or row.state != JobState.LEASED.value:
                return
            retryable = retry_at is not None and row.attempts < row.max_attempts
            row.state = JobState.PENDING.value if retryable else JobState.FAILED.value
            row.last_error = error
            row.lease_owner = None
            row.lease_expires_at = None
            if retryable and retry_at is not None:
                row.available_at = retry_at
                row.updated_at = retry_at
            else:
                row.updated_at = row.available_at
            await session.commit()

    async def release(self, job_id: str, *, owner: str) -> None:
        """Give a job back on shutdown, without consuming an attempt.

        A clean shutdown must not cost a retry, and the next worker should not
        have to wait out a lease that nobody holds.
        """
        async with self._session_factory() as session:
            row = await session.get(JobRow, job_id)
            if row is None or row.lease_owner != owner or row.state != JobState.LEASED.value:
                return
            row.state = JobState.PENDING.value
            row.lease_owner = None
            row.lease_expires_at = None
            row.attempts = max(row.attempts - 1, 0)
            await session.commit()

    async def defer(self, job_id: str, *, owner: str, until: datetime, reason: str) -> None:
        """Back to ``PENDING`` at ``until``, with the attempt the claim took given back."""
        async with self._session_factory() as session:
            row = await session.get(JobRow, job_id)
            if row is None or row.lease_owner != owner or row.state != JobState.LEASED.value:
                return
            row.state = JobState.PENDING.value
            row.lease_owner = None
            row.lease_expires_at = None
            row.attempts = max(row.attempts - 1, 0)
            row.available_at = until
            row.last_error = reason
            row.updated_at = until
            await session.commit()

    async def _finish(
        self,
        job_id: str,
        *,
        owner: str,
        state: JobState,
        error: str | None,
        available_at: datetime | None,
    ) -> None:
        async with self._session_factory() as session:
            row = await session.get(JobRow, job_id)
            if row is None or row.lease_owner != owner or row.state != JobState.LEASED.value:
                return
            row.state = state.value
            row.last_error = error
            row.lease_owner = None
            row.lease_expires_at = None
            if available_at is not None:
                row.available_at = available_at
            await session.commit()

    # ----------------------------------------------------------------- #
    # Housekeeping
    # ----------------------------------------------------------------- #

    async def cancel_run(self, run_id: str) -> int:
        """Cancel everything not yet finished.

        A leased job is cancelled too, so a worker's next heartbeat returns
        ``False`` and it stops; in-flight work drains rather than being killed.
        """
        async with self._session_factory() as session:
            result = await session.execute(
                update(JobRow)
                .where(JobRow.run_id == run_id, JobRow.state.not_in(_TERMINAL))
                .values(state=JobState.CANCELLED.value, lease_owner=None, lease_expires_at=None)
            )
            await session.commit()
            return _rows_affected(result)

    async def requeue_run(self, run_id: str, *, now: datetime) -> int:
        async with self._session_factory() as session:
            result = await session.execute(
                update(JobRow)
                .where(
                    JobRow.run_id == run_id,
                    JobRow.state.in_((JobState.FAILED.value, JobState.CANCELLED.value)),
                )
                .values(
                    state=JobState.PENDING.value,
                    attempts=0,
                    lease_owner=None,
                    lease_expires_at=None,
                    available_at=now,
                    updated_at=now,
                )
            )
            await session.commit()
            return _rows_affected(result)

    async def reclaim_expired(self, *, now: datetime, limit: int = 100) -> int:
        """Return expired leases to the queue, or fail them if attempts are spent."""
        async with self._session_factory() as session:
            expired = (
                await session.scalars(
                    select(JobRow.job_id)
                    .where(
                        JobRow.state == JobState.LEASED.value,
                        JobRow.lease_expires_at.is_not(None),
                        JobRow.lease_expires_at < now,
                    )
                    .order_by(JobRow.lease_expires_at)
                    .limit(limit)
                )
            ).all()
            reclaimed = 0
            for job_id in expired:
                row = await session.get(JobRow, job_id)
                if row is None:  # pragma: no cover - selected a moment ago
                    continue
                spent = row.attempts >= row.max_attempts
                row.state = JobState.FAILED.value if spent else JobState.PENDING.value
                row.last_error = (
                    f"lease expired without a heartbeat (attempt {row.attempts} of {row.max_attempts})"
                )
                row.lease_owner = None
                row.lease_expires_at = None
                row.available_at = now
                row.updated_at = now
                reclaimed += 1
            await session.commit()
            return reclaimed

    async def pending_count(self, run_id: str) -> int:
        """How much of this run is left: pending plus leased."""
        async with self._session_factory() as session:
            rows = (
                await session.scalars(
                    select(JobRow.job_id).where(JobRow.run_id == run_id, JobRow.state.not_in(_TERMINAL))
                )
            ).all()
            return len(rows)

    async def failed_for_run(self, run_id: str, *, limit: int = 50) -> list[JobRecord]:
        """A run's permanently failed jobs, oldest first, for the run page."""
        async with self._session_factory() as session:
            rows = (
                await session.scalars(
                    select(JobRow)
                    .where(JobRow.run_id == run_id, JobRow.state == JobState.FAILED.value)
                    .order_by(JobRow.created_at, JobRow.job_id)
                    .limit(limit)
                )
            ).all()
            return [self._to_record(row) for row in rows]

    async def get(self, job_id: str) -> JobRecord | None:
        """Read one job. Used by the dashboard and by the tests."""
        async with self._session_factory() as session:
            row = await session.get(JobRow, job_id)
            return None if row is None else self._to_record(row)

    async def stale_lease_count(self, *, now: datetime) -> int:
        """Leases that have expired without the job finishing.

        Each one is a worker that stopped mid-job. Reported by ``/readyz``
        because a fleet that looks healthy while every lease quietly expires is
        the failure mode this count exists to make visible.
        """
        async with self._session_factory() as session:
            result = await session.execute(
                select(func.count())
                .select_from(JobRow)
                .where(JobRow.state == JobState.LEASED.value, JobRow.lease_expires_at < now)
            )
            return int(result.scalar_one())
