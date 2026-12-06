"""The job worker: claims leased jobs from the queue and runs them (Stage 9a, ADR 0004, ADR 0021).

What it guarantees, each with a test in ``tests/integration/test_job_worker.py``:

* **One holder per job.** A job is only run under a lease the queue granted, and
  the lease is renewed by a heartbeat while the handler works. If a heartbeat
  reports the lease lost — reclaimed after an expiry, or the run cancelled — the
  handler is cancelled and *no outcome is recorded*: another worker may hold
  the job now, and two results for one job is exactly what leases exist to stop.
* **Bounded retries, transient failures only.** A handler says what happened
  (:class:`JobOutcome`). An unexpected exception is treated as transient and
  retried with backoff until the job's attempts are spent; a refusal or a
  challenge is a stored *result*, never a failure, and the handler reports it
  as done.
* **Deferral is not retrying.** A job that must not run yet (its host's circuit
  breaker is open) is put back without spending an attempt, and nothing was sent.
* **Graceful drain.** On stop, nothing new is claimed; in-flight jobs get
  ``drain_seconds`` to finish, and anything still running is cancelled and its
  lease released, so a restart picks it up at once without spending an attempt.
* **Expired leases are reclaimed** on every idle pass, so a crashed worker's
  jobs are not stranded.
* **Concurrency** is at most ``concurrency`` jobs at once. Per-host politeness is
  not the worker's job: every request still goes through the one rate limiter.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum, unique
from typing import Protocol

from robots_intel.application.ports.jobs import JobClaim, JobQueue, JobRecord, JobType
from robots_intel.application.ports.system import Clock

__all__ = ["JobHandler", "JobOutcome", "JobWorker", "OutcomeKind"]


@unique
class OutcomeKind(StrEnum):
    DONE = "done"
    RETRY = "retry"
    FAIL = "fail"
    DEFER = "defer"


@dataclass(frozen=True, slots=True)
class JobOutcome:
    """What a handler reports. Build one with the class methods."""

    kind: OutcomeKind
    detail: str = ""
    not_before: datetime | None = None

    @classmethod
    def done(cls) -> JobOutcome:
        return cls(OutcomeKind.DONE)

    @classmethod
    def retry(cls, detail: str) -> JobOutcome:
        """Transient: try again after a backoff, while attempts remain."""
        return cls(OutcomeKind.RETRY, detail)

    @classmethod
    def fail(cls, detail: str) -> JobOutcome:
        """Permanent: trying again cannot help."""
        return cls(OutcomeKind.FAIL, detail)

    @classmethod
    def defer(cls, until: datetime, detail: str) -> JobOutcome:
        """Not yet: back in the queue at ``until`` with no attempt spent."""
        return cls(OutcomeKind.DEFER, detail, until)


class JobHandler(Protocol):
    async def __call__(self, job: JobRecord) -> JobOutcome: ...


@dataclass(slots=True)
class JobWorker:
    queue: JobQueue
    handlers: Mapping[JobType, JobHandler]
    clock: Clock
    owner: str
    retry_delay: Callable[[int], float]
    """Seconds to wait before attempt ``n + 1`` (jittered backoff, injected)."""
    concurrency: int = 1
    lease_seconds: float = 60.0
    idle_seconds: float = 1.0
    drain_seconds: float = 10.0
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    """Real time between heartbeats and idle polls; the *clock* still decides lease times."""
    after_job: Callable[[JobRecord], Awaitable[None]] | None = None
    """Called after an outcome is recorded — how a run learns it may be finished."""

    _in_flight: dict[str, asyncio.Task[None]] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.concurrency < 1:
            msg = f"concurrency must be at least 1, got {self.concurrency}"
            raise ValueError(msg)
        if not self.handlers:
            msg = "a worker with no handlers would claim nothing"
            raise ValueError(msg)

    @property
    def heartbeat_seconds(self) -> float:
        return self.lease_seconds / 3

    # -- one job ------------------------------------------------------------ #

    async def run_once(self) -> bool:
        """Claim one job and run it to its outcome. ``False`` when there was nothing to do."""
        claim = await self._claim()
        if claim is None:
            return False
        await self._process(claim)
        return True

    # -- the loop ----------------------------------------------------------- #

    async def run(self, stop: asyncio.Event) -> None:
        """Run until ``stop`` is set, then drain.

        Claims while there is capacity; when the queue is empty, reclaims expired
        leases and waits ``idle_seconds`` (or until stopped).
        """
        try:
            while not stop.is_set():
                claimed = False
                while len(self._in_flight) < self.concurrency and not stop.is_set():
                    claim = await self._claim()
                    if claim is None:
                        break
                    claimed = True
                    self._start(claim)
                if not claimed:
                    await self.queue.reclaim_expired(now=self.clock.now())
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(stop.wait(), timeout=self.idle_seconds)
        finally:
            await self._drain()

    def _start(self, claim: JobClaim) -> None:
        job_id = claim.job.job_id
        task = asyncio.create_task(self._process(claim), name=f"job-{job_id}")
        self._in_flight[job_id] = task

        def forget(_: asyncio.Task[None]) -> None:
            self._in_flight.pop(job_id, None)

        task.add_done_callback(forget)

    async def _drain(self) -> None:
        tasks = list(self._in_flight.values())
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=self.drain_seconds)
        for task in pending:
            task.cancel()
        # Each cancelled job releases its own lease on the way out.
        await asyncio.gather(*pending, return_exceptions=True)

    # -- internals ---------------------------------------------------------- #

    async def _claim(self) -> JobClaim | None:
        return await self.queue.claim(
            owner=self.owner,
            job_types=tuple(self.handlers),
            lease_seconds=self.lease_seconds,
            now=self.clock.now(),
        )

    async def _process(self, claim: JobClaim) -> None:
        job = claim.job
        handler = self.handlers[job.key.job_type]
        work = asyncio.create_task(handler(job), name=f"handler-{job.job_id}")
        lost = asyncio.Event()
        beat = asyncio.create_task(self._heartbeat(job.job_id, work, lost), name=f"heartbeat-{job.job_id}")
        try:
            outcome = await work
        except asyncio.CancelledError:
            if lost.is_set():
                # Someone else may hold the job now: record nothing.
                return
            # Shutdown: give the job back without spending its attempt.
            await self.queue.release(job.job_id, owner=self.owner)
            raise
        except Exception as error:  # any handler crash is a transient job failure
            outcome = JobOutcome.retry(f"{type(error).__name__}: {error}")
        finally:
            beat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await beat
        if lost.is_set():  # pragma: no cover - the handler finished in the same instant
            return
        await self._record(job, outcome)
        if self.after_job is not None:
            await self.after_job(job)

    async def _heartbeat(self, job_id: str, work: asyncio.Task[JobOutcome], lost: asyncio.Event) -> None:
        while True:
            await self.sleep(self.heartbeat_seconds)
            expires = self.clock.now() + timedelta(seconds=self.lease_seconds)
            if not await self.queue.heartbeat(job_id, owner=self.owner, lease_expires_at=expires):
                lost.set()
                work.cancel()
                return

    async def _record(self, job: JobRecord, outcome: JobOutcome) -> None:
        owner = self.owner
        match outcome.kind:
            case OutcomeKind.DONE:
                await self.queue.complete(job.job_id, owner=owner)
            case OutcomeKind.FAIL:
                await self.queue.fail(job.job_id, owner=owner, error=outcome.detail, retry_at=None)
            case OutcomeKind.RETRY:
                retry_at = self.clock.now() + timedelta(seconds=self.retry_delay(job.attempts))
                await self.queue.fail(job.job_id, owner=owner, error=outcome.detail, retry_at=retry_at)
            case OutcomeKind.DEFER:
                until = outcome.not_before or self.clock.now()
                await self.queue.defer(job.job_id, owner=owner, until=until, reason=outcome.detail)
