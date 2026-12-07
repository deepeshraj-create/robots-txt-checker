"""The job worker, against a real (file-backed) database and the real queue.

Each guarantee in ``application/use_cases/job_worker.py`` has a test here:
outcomes recorded once, retries bounded, deferral free, a lost lease recording
nothing, a graceful drain that releases leases, bounded concurrency, and
expired leases reclaimed. No network: the handlers are test doubles.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from robots_intel.application.ports.jobs import JobKey, JobRecord, JobState, JobType
from robots_intel.application.ports.repositories import RunRecord
from robots_intel.application.use_cases.job_worker import JobHandler, JobOutcome, JobWorker
from robots_intel.domain.status import RunState
from robots_intel.infrastructure.persistence.jobs import SqlJobQueue
from robots_intel.infrastructure.persistence.unit_of_work import SqlUnitOfWork
from tests.conftest import START, FakeClock

pytestmark = pytest.mark.anyio

RUN = "run_0001"


@pytest.fixture
def queue(file_session_factory: async_sessionmaker[AsyncSession]) -> SqlJobQueue:
    return SqlJobQueue(file_session_factory, jitter=random.Random(7))  # noqa: S311 - test determinism


@pytest.fixture
async def run(file_uow: SqlUnitOfWork) -> str:
    async with file_uow as work:
        await work.runs.create(
            RunRecord(
                run_id=RUN,
                state=RunState.RUNNING,
                created_at=START,
                started_at=START,
                finished_at=None,
                origin_count=0,
                completed_count=0,
                failed_count=0,
                options="{}",
            )
        )
        await work.commit()
    return RUN


def record(job_id: str, *, max_attempts: int = 3, job_type: JobType = JobType.RETRIEVE_ROBOTS) -> JobRecord:
    return JobRecord(
        job_id=job_id,
        key=JobKey(run_id=RUN, job_type=job_type, resource_id=job_id),
        state=JobState.PENDING,
        attempts=0,
        max_attempts=max_attempts,
        payload="{}",
        created_at=START,
        not_before=START,
    )


def worker(
    queue: SqlJobQueue,
    clock: FakeClock,
    handler: JobHandler,
    *,
    concurrency: int = 1,
    lease_seconds: float = 30.0,
    drain_seconds: float = 5.0,
    finished: list[str] | None = None,
) -> JobWorker:
    async def after(job: JobRecord) -> None:
        if finished is not None:
            finished.append(job.job_id)

    return JobWorker(
        queue=queue,
        handlers={JobType.RETRIEVE_ROBOTS: handler},
        clock=clock,
        owner="worker-a",
        retry_delay=lambda attempt: 10.0 * attempt,
        concurrency=concurrency,
        lease_seconds=lease_seconds,
        idle_seconds=0.01,
        drain_seconds=drain_seconds,
        after_job=after,
    )


async def eventually(condition: Callable[[], Awaitable[bool]], *, seconds: float = 10.0) -> None:
    """Poll by wall-clock deadline, not by iteration count.

    On Windows ``asyncio.sleep(0.01)`` is below the event loop's clock
    resolution and returns at once, so "500 polls of 10 ms" can be over in a few
    milliseconds; a deadline means what it says on every platform.
    """
    deadline = time.monotonic() + seconds
    while not await condition():
        if time.monotonic() > deadline:  # pragma: no cover - only on failure
            pytest.fail(f"condition not met within {seconds} s")
        await asyncio.sleep(0.05)


class Returns:
    def __init__(self, outcome: JobOutcome) -> None:
        self.outcome = outcome
        self.calls: list[str] = []

    async def __call__(self, job: JobRecord) -> JobOutcome:
        self.calls.append(job.job_id)
        return self.outcome


class Raises:
    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, job: JobRecord) -> JobOutcome:
        self.calls += 1
        msg = "the handler crashed"
        raise RuntimeError(msg)


class Blocks:
    """Runs until cancelled, and says whether it was."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelled = False

    async def __call__(self, job: JobRecord) -> JobOutcome:
        self.started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return JobOutcome.done()  # pragma: no cover - never reached


# --------------------------------------------------------------------------- #
# Outcomes
# --------------------------------------------------------------------------- #


async def test_a_done_job_is_completed_once_and_reported(
    run: str, queue: SqlJobQueue, clock: FakeClock
) -> None:
    await queue.enqueue([record("job_1")])
    handler = Returns(JobOutcome.done())
    finished: list[str] = []
    work = worker(queue, clock, handler, finished=finished)

    assert await work.run_once() is True
    assert await work.run_once() is False

    stored = await queue.get("job_1")
    assert stored is not None
    assert stored.state is JobState.DONE
    assert handler.calls == ["job_1"]
    assert finished == ["job_1"]


async def test_a_crash_is_retried_with_backoff_then_failed_when_attempts_are_spent(
    run: str, queue: SqlJobQueue, clock: FakeClock
) -> None:
    await queue.enqueue([record("job_1", max_attempts=2)])
    handler = Raises()
    work = worker(queue, clock, handler)

    assert await work.run_once() is True
    first = await queue.get("job_1")
    assert first is not None
    assert first.state is JobState.PENDING
    assert first.not_before == START + timedelta(seconds=10.0)
    assert first.last_error == "RuntimeError: the handler crashed"

    assert await work.run_once() is False, "not due before its backoff"
    clock.advance(10.0)
    assert await work.run_once() is True
    second = await queue.get("job_1")
    assert second is not None
    assert second.state is JobState.FAILED
    assert handler.calls == 2


async def test_a_permanent_failure_is_not_retried(run: str, queue: SqlJobQueue, clock: FakeClock) -> None:
    await queue.enqueue([record("job_1")])
    work = worker(queue, clock, Returns(JobOutcome.fail("no such run")))

    await work.run_once()
    stored = await queue.get("job_1")
    assert stored is not None
    assert stored.state is JobState.FAILED
    assert stored.last_error == "no such run"


async def test_a_deferral_spends_no_attempt(run: str, queue: SqlJobQueue, clock: FakeClock) -> None:
    await queue.enqueue([record("job_1", max_attempts=1)])
    until = START + timedelta(seconds=60)
    work = worker(queue, clock, Returns(JobOutcome.defer(until, "circuit breaker open")))

    for _ in range(3):
        await work.run_once()
        clock.advance(60)

    stored = await queue.get("job_1")
    assert stored is not None
    assert stored.state is JobState.PENDING, "a one-attempt job deferred three times is still runnable"
    assert stored.attempts == 0
    assert stored.last_error == "circuit breaker open"


async def test_only_job_types_with_a_handler_are_claimed(
    run: str, queue: SqlJobQueue, clock: FakeClock
) -> None:
    await queue.enqueue([record("job_1", job_type=JobType.BUILD_EXPORT)])
    work = worker(queue, clock, Returns(JobOutcome.done()))
    assert await work.run_once() is False
    stored = await queue.get("job_1")
    assert stored is not None
    assert stored.state is JobState.PENDING


# --------------------------------------------------------------------------- #
# Leases
# --------------------------------------------------------------------------- #


async def test_a_lost_lease_cancels_the_handler_and_records_nothing(
    run: str, queue: SqlJobQueue, clock: FakeClock
) -> None:
    """The run is cancelled mid-job: the next heartbeat fails, the handler stops,
    and the worker writes no outcome over the cancellation."""
    await queue.enqueue([record("job_1")])
    handler = Blocks()
    finished: list[str] = []
    work = worker(queue, clock, handler, lease_seconds=0.06, finished=finished)

    running = asyncio.create_task(work.run_once())
    await handler.started.wait()
    assert await queue.cancel_run(RUN) == 1
    await asyncio.wait_for(running, timeout=5)

    stored = await queue.get("job_1")
    assert stored is not None
    assert stored.state is JobState.CANCELLED
    assert handler.cancelled is True
    assert finished == []


async def test_the_heartbeat_keeps_a_long_job_leased(run: str, queue: SqlJobQueue, clock: FakeClock) -> None:
    await queue.enqueue([record("job_1")])

    class Slow:
        async def __call__(self, job: JobRecord) -> JobOutcome:
            await asyncio.sleep(0.15)  # several heartbeats at a 0.06 s lease
            return JobOutcome.done()

    work = worker(queue, clock, Slow(), lease_seconds=0.06)
    await work.run_once()
    stored = await queue.get("job_1")
    assert stored is not None
    assert stored.state is JobState.DONE


async def test_an_expired_lease_is_reclaimed_on_an_idle_pass(
    run: str, queue: SqlJobQueue, clock: FakeClock
) -> None:
    """A worker that died holding a job: its lease expires and another worker finishes it."""
    await queue.enqueue([record("job_1")])
    dead = await queue.claim(
        owner="worker-dead", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=30, now=START
    )
    assert dead is not None
    clock.advance(31)

    handler = Returns(JobOutcome.done())
    work = worker(queue, clock, handler)
    stop = asyncio.Event()
    loop = asyncio.create_task(work.run(stop))

    async def finished() -> bool:
        stored = await queue.get("job_1")
        return stored is not None and stored.state is JobState.DONE

    await eventually(finished)
    stop.set()
    await asyncio.wait_for(loop, timeout=5)

    assert handler.calls == ["job_1"]


# --------------------------------------------------------------------------- #
# The loop: concurrency and shutdown
# --------------------------------------------------------------------------- #


class Paired:
    """A handler whose jobs run in rounds of two, released by the test (open issue 40).

    The n-th job to start belongs to round ``n // 2``. Each job waits for its round's
    ``release``, so the first job of a round is still running when the second starts.
    The overlap is then forced, not left to the timing of the claims. ``paired`` is set
    only while two jobs of the round are running at once. ``peak`` counts every job
    running at the same moment, whichever round it belongs to.
    """

    def __init__(self, rounds: int, *, hold_seconds: float = 10.0) -> None:
        self.rounds = [(asyncio.Event(), asyncio.Event()) for _ in range(rounds)]
        self.hold_seconds = hold_seconds
        self.started = 0
        self.in_round = [0] * rounds
        self.active = 0
        self.peak = 0
        self.done: list[str] = []

    async def __call__(self, job: JobRecord) -> JobOutcome:
        index = self.started // 2
        self.started += 1
        paired, release = self.rounds[index]
        self.active += 1
        self.peak = max(self.peak, self.active)
        self.in_round[index] += 1
        try:
            if self.in_round[index] == 2 and self.active >= 2:
                paired.set()
            await asyncio.wait_for(release.wait(), timeout=self.hold_seconds)
        finally:
            self.active -= 1
        self.done.append(job.job_id)
        return JobOutcome.done()

    def release_all(self) -> None:
        for _, release in self.rounds:
            release.set()


async def test_no_more_than_the_configured_number_of_jobs_run_at_once(
    run: str, queue: SqlJobQueue, clock: FakeClock
) -> None:
    """Two jobs run at once, and never three (concurrency=2).

    In each round the test waits until two jobs are running together. It then holds them
    for 0.3 s, which leaves the worker time to start a third if its bound were broken,
    and only then releases them.
    """
    jobs = 6
    await queue.enqueue([record(f"job_{n}") for n in range(jobs)])
    handler = Paired(rounds=jobs // 2)
    work = worker(queue, clock, handler, concurrency=2)
    stop = asyncio.Event()
    loop = asyncio.create_task(work.run(stop))
    try:
        for number, (paired, release) in enumerate(handler.rounds):
            try:
                await asyncio.wait_for(paired.wait(), timeout=10)
            except TimeoutError:
                pytest.fail(f"round {number}: two jobs never ran at the same time")
            await asyncio.sleep(0.3)  # far above Windows' ~16 ms timer granularity
            assert handler.active == 2, f"round {number}: {handler.active} jobs running with concurrency=2"
            release.set()

        async def all_done() -> bool:
            return len(handler.done) == jobs

        await eventually(all_done)
    finally:
        handler.release_all()
        stop.set()
        await asyncio.wait_for(loop, timeout=5)

    assert sorted(handler.done) == [f"job_{n}" for n in range(jobs)]
    assert handler.peak == 2, "at least two at once (forced), and never more than the limit"


async def test_stopping_drains_then_releases_what_is_still_running(
    run: str, queue: SqlJobQueue, clock: FakeClock
) -> None:
    """A clean shutdown costs no attempt: the job goes back to PENDING at once."""
    await queue.enqueue([record("job_1")])
    handler = Blocks()
    work = worker(queue, clock, handler, drain_seconds=0.05)
    stop = asyncio.Event()
    loop = asyncio.create_task(work.run(stop))
    await handler.started.wait()
    stop.set()
    await asyncio.wait_for(loop, timeout=5)

    stored = await queue.get("job_1")
    assert stored is not None
    assert stored.state is JobState.PENDING
    assert stored.attempts == 0
    assert stored.lease_owner is None
    assert handler.cancelled is True


async def test_a_job_that_finishes_within_the_drain_is_completed(
    run: str, queue: SqlJobQueue, clock: FakeClock
) -> None:
    await queue.enqueue([record("job_1")])
    started = asyncio.Event()

    class Quick:
        async def __call__(self, job: JobRecord) -> JobOutcome:
            started.set()
            await asyncio.sleep(0.05)
            return JobOutcome.done()

    work = worker(queue, clock, Quick(), drain_seconds=5)
    stop = asyncio.Event()
    loop = asyncio.create_task(work.run(stop))
    await started.wait()
    stop.set()
    await asyncio.wait_for(loop, timeout=5)

    stored = await queue.get("job_1")
    assert stored is not None
    assert stored.state is JobState.DONE


def test_a_worker_must_have_a_handler_and_positive_concurrency(queue: SqlJobQueue, clock: FakeClock) -> None:
    with pytest.raises(ValueError, match="no handlers"):
        JobWorker(queue=queue, handlers={}, clock=clock, owner="w", retry_delay=lambda _: 1.0)
    with pytest.raises(ValueError, match="at least 1"):
        JobWorker(
            queue=queue,
            handlers={JobType.RETRIEVE_ROBOTS: Returns(JobOutcome.done())},
            clock=clock,
            owner="w",
            retry_delay=lambda _: 1.0,
            concurrency=0,
        )
