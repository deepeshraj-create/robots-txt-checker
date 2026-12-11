"""The job queue, against a real database.

The properties worth proving are the ones that go wrong silently: two workers
must never hold the same job, a crashed worker's job must come back, a cancelled
run must stop its in-flight workers, and a clean shutdown must not cost a retry.
"""

from __future__ import annotations

import asyncio
import random
from datetime import datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from robots_intel.application.ports.jobs import (
    JobKey,
    JobQueue,
    JobRecord,
    JobState,
    JobType,
)
from robots_intel.application.ports.repositories import RunRecord
from robots_intel.domain.status import RunState
from robots_intel.infrastructure.persistence.jobs import (
    BASE_BACKOFF_SECONDS,
    MAX_BACKOFF_SECONDS,
    SqlJobQueue,
    backoff_delay,
)
from robots_intel.infrastructure.persistence.unit_of_work import SqlUnitOfWork
from tests.conftest import START

LEASE = 30.0


@pytest.fixture
def queue(session_factory: async_sessionmaker[AsyncSession]) -> SqlJobQueue:
    return SqlJobQueue(session_factory, jitter=random.Random(1234))  # noqa: S311 - test determinism


@pytest.fixture
async def run(uow: SqlUnitOfWork) -> str:
    """A run for the jobs to hang off: ``jobs.run_id`` is a foreign key."""
    async with uow as work:
        await work.runs.create(
            RunRecord(
                run_id="run_0001",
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
    return "run_0001"


def job(
    job_id: str,
    run_id: str,
    *,
    origin_id: str | None = None,
    job_type: JobType = JobType.RETRIEVE_ROBOTS,
    max_attempts: int = 3,
    not_before: datetime | None = None,
    payload: str = "{}",
) -> JobRecord:
    return JobRecord(
        job_id=job_id,
        key=JobKey(run_id=run_id, job_type=job_type, origin_id=origin_id),
        state=JobState.PENDING,
        attempts=0,
        max_attempts=max_attempts,
        payload=payload,
        created_at=START,
        not_before=not_before,
    )


# --------------------------------------------------------------------------- #
# Conformance and enqueue
# --------------------------------------------------------------------------- #


def test_the_queue_satisfies_its_port(queue: SqlJobQueue) -> None:
    assert isinstance(queue, JobQueue)


async def test_enqueue_returns_how_many_were_added(queue: SqlJobQueue, run: str) -> None:
    added = await queue.enqueue([job(f"job_{i:04d}", run, origin_id=f"org_{i}") for i in range(5)])
    assert added == 5
    assert await queue.pending_count(run) == 5


async def test_enqueueing_the_same_key_twice_is_a_no_op(queue: SqlJobQueue, run: str) -> None:
    """Re-enqueueing is how a resumed run picks up; a duplicate is not an error."""
    assert await queue.enqueue([job("job_0001", run, origin_id="org_1")]) == 1
    assert await queue.enqueue([job("job_0002", run, origin_id="org_1")]) == 0
    assert await queue.pending_count(run) == 1


async def test_the_same_origin_with_a_different_job_type_is_a_different_job(
    queue: SqlJobQueue, run: str
) -> None:
    await queue.enqueue([job("job_0001", run, origin_id="org_1")])
    added = await queue.enqueue([job("job_0002", run, origin_id="org_1", job_type=JobType.FETCH_HISTORY)])
    assert added == 1


async def test_enqueueing_nothing_does_nothing(queue: SqlJobQueue) -> None:
    assert await queue.enqueue([]) == 0


# --------------------------------------------------------------------------- #
# Claiming
# --------------------------------------------------------------------------- #


async def test_a_claim_leases_the_job_and_counts_an_attempt(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue([job("job_0001", run, origin_id="org_1", payload='{"url":"x"}')])
    claim = await queue.claim(
        owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START
    )

    assert claim is not None
    assert claim.job.job_id == "job_0001"
    assert claim.job.state is JobState.LEASED
    assert claim.job.attempts == 1
    assert claim.job.payload == '{"url":"x"}'
    assert claim.lease_expires_at == START + timedelta(seconds=LEASE)
    assert claim.job.key == JobKey(run_id=run, job_type=JobType.RETRIEVE_ROBOTS, origin_id="org_1")


async def test_an_empty_queue_yields_no_claim(queue: SqlJobQueue, run: str) -> None:
    assert (
        await queue.claim(
            owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START
        )
        is None
    )


async def test_a_claim_with_no_job_types_yields_nothing(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue([job("job_0001", run, origin_id="org_1")])
    assert await queue.claim(owner="worker-a", job_types=[], lease_seconds=LEASE, now=START) is None


async def test_a_worker_only_claims_types_it_handles(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue([job("job_0001", run, origin_id="org_1", job_type=JobType.BUILD_EXPORT)])
    assert (
        await queue.claim(
            owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START
        )
        is None
    )
    assert (
        await queue.claim(owner="worker-a", job_types=[JobType.BUILD_EXPORT], lease_seconds=LEASE, now=START)
        is not None
    )


async def test_a_job_is_not_claimable_before_its_time(queue: SqlJobQueue, run: str) -> None:
    later = START + timedelta(seconds=60)
    await queue.enqueue([job("job_0001", run, origin_id="org_1", not_before=later)])

    assert (
        await queue.claim(
            owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START
        )
        is None
    )
    assert (
        await queue.claim(
            owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=later
        )
        is not None
    )


async def test_a_leased_job_is_not_claimed_again(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue([job("job_0001", run, origin_id="org_1")])
    first = await queue.claim(
        owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START
    )
    second = await queue.claim(
        owner="worker-b", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START
    )
    assert first is not None
    assert second is None


async def test_concurrent_workers_never_share_a_job(
    file_session_factory: async_sessionmaker[AsyncSession], file_uow: SqlUnitOfWork
) -> None:
    """The compare-and-set claim is the whole point; this is the test of it.

    On a file database, so each worker really gets its own connection. The
    in-memory fixture shares one connection between every session, which would
    make this pass for the wrong reason.

    Claimed in rounds rather than one 24-way race. ``CLAIM_CANDIDATES`` bounds
    how many rows one claim attempt will examine, so a worker can lose every
    candidate it looked at and legitimately come back empty while jobs remain —
    a single pass draining the queue is not something the queue promises, and
    asserting it made this test flaky under full-suite load. What the queue does
    promise is checked exactly: no job is ever handed to two workers (asserted
    after every round), and every job is eventually claimed exactly once.
    """
    concurrent = SqlJobQueue(file_session_factory)
    async with file_uow as work:
        await work.runs.create(
            RunRecord(
                run_id="run_0001",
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

    await concurrent.enqueue([job(f"job_{i:04d}", "run_0001", origin_id=f"org_{i}") for i in range(12)])

    ids: list[str] = []
    owners: set[str] = set()
    worker = 0
    for round_number in range(6):
        claims = await asyncio.gather(
            *[
                concurrent.claim(
                    owner=f"worker-{worker + index}",
                    job_types=[JobType.RETRIEVE_ROBOTS],
                    lease_seconds=LEASE,
                    now=START,
                )
                for index in range(24)
            ]
        )
        worker += 24
        granted = [claim for claim in claims if claim is not None]
        ids.extend(claim.job.job_id for claim in granted)
        owners.update(claim.lease_owner for claim in granted)

        # The invariant, checked after every round rather than only at the end.
        assert len(ids) == len(set(ids)), f"a job was handed to two workers in round {round_number}: {ids}"
        if not granted:
            break

    assert sorted(ids) == [f"job_{i:04d}" for i in range(12)], f"not every job was claimed once: {ids}"
    assert len(owners) == 12, f"each claim must be held by a distinct owner: {sorted(owners)}"


async def test_claims_come_out_in_priority_then_age_order(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue(
        [
            job("job_0002", run, origin_id="org_2", not_before=START + timedelta(seconds=2)),
            job("job_0001", run, origin_id="org_1", not_before=START + timedelta(seconds=1)),
        ]
    )
    now = START + timedelta(seconds=10)
    first = await queue.claim(
        owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=now
    )
    second = await queue.claim(
        owner="worker-b", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=now
    )
    assert first is not None
    assert second is not None
    assert [first.job.job_id, second.job.job_id] == ["job_0001", "job_0002"]


# --------------------------------------------------------------------------- #
# Heartbeat
# --------------------------------------------------------------------------- #


async def test_a_heartbeat_extends_the_lease(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue([job("job_0001", run, origin_id="org_1")])
    claim = await queue.claim(
        owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START
    )
    assert claim is not None

    extended = START + timedelta(seconds=90)
    assert await queue.heartbeat("job_0001", owner="worker-a", lease_expires_at=extended) is True

    stored = await queue.get("job_0001")
    assert stored is not None
    assert stored.lease_expires_at == extended


async def test_a_heartbeat_from_the_wrong_owner_is_refused(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue([job("job_0001", run, origin_id="org_1")])
    await queue.claim(owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START)
    assert await queue.heartbeat("job_0001", owner="worker-b", lease_expires_at=START) is False


async def test_a_heartbeat_after_the_lease_was_reclaimed_tells_the_worker_to_stop(
    queue: SqlJobQueue, run: str
) -> None:
    """Otherwise two workers write two results for one job."""
    await queue.enqueue([job("job_0001", run, origin_id="org_1")])
    await queue.claim(owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START)
    await queue.reclaim_expired(now=START + timedelta(seconds=LEASE + 1))

    assert await queue.heartbeat("job_0001", owner="worker-a", lease_expires_at=START) is False


# --------------------------------------------------------------------------- #
# Outcomes
# --------------------------------------------------------------------------- #


async def test_completing_a_job_removes_it_from_the_run_backlog(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue([job("job_0001", run, origin_id="org_1")])
    await queue.claim(owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START)
    await queue.complete("job_0001", owner="worker-a")

    stored = await queue.get("job_0001")
    assert stored is not None
    assert stored.state is JobState.DONE
    assert stored.lease_owner is None
    assert await queue.pending_count(run) == 0


async def test_completing_someone_elses_job_does_nothing(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue([job("job_0001", run, origin_id="org_1")])
    await queue.claim(owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START)
    await queue.complete("job_0001", owner="worker-b")

    stored = await queue.get("job_0001")
    assert stored is not None
    assert stored.state is JobState.LEASED


async def test_a_transient_failure_is_retried_at_the_given_time(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue([job("job_0001", run, origin_id="org_1")])
    await queue.claim(owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START)
    retry_at = START + timedelta(seconds=8)
    await queue.fail("job_0001", owner="worker-a", error="ReadTimeout", retry_at=retry_at)

    stored = await queue.get("job_0001")
    assert stored is not None
    assert stored.state is JobState.PENDING
    assert stored.last_error == "ReadTimeout"
    assert stored.not_before == retry_at

    assert (
        await queue.claim(
            owner="worker-a",
            job_types=[JobType.RETRIEVE_ROBOTS],
            lease_seconds=LEASE,
            now=START + timedelta(seconds=1),
        )
        is None
    )
    assert (
        await queue.claim(
            owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=retry_at
        )
        is not None
    )


async def test_a_permanent_failure_is_not_retried(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue([job("job_0001", run, origin_id="org_1")])
    await queue.claim(owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START)
    await queue.fail("job_0001", owner="worker-a", error="OutOfScopeUrlError", retry_at=None)

    stored = await queue.get("job_0001")
    assert stored is not None
    assert stored.state is JobState.FAILED
    assert await queue.pending_count(run) == 0


async def test_a_job_stops_being_retried_once_its_attempts_are_spent(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue([job("job_0001", run, origin_id="org_1", max_attempts=2)])
    for attempt in range(2):
        claim = await queue.claim(
            owner="worker-a",
            job_types=[JobType.RETRIEVE_ROBOTS],
            lease_seconds=LEASE,
            now=START + timedelta(seconds=attempt),
        )
        assert claim is not None, f"attempt {attempt + 1} was not claimable"
        await queue.fail(
            "job_0001",
            owner="worker-a",
            error="ReadTimeout",
            retry_at=START + timedelta(seconds=attempt),
        )

    stored = await queue.get("job_0001")
    assert stored is not None
    assert stored.state is JobState.FAILED
    assert stored.attempts == 2
    assert stored.exhausted is True


async def test_releasing_a_job_on_shutdown_does_not_cost_a_retry(queue: SqlJobQueue, run: str) -> None:
    """A clean shutdown must not spend an attempt, and must not make the next
    worker wait out a lease nobody holds."""
    await queue.enqueue([job("job_0001", run, origin_id="org_1")])
    await queue.claim(owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START)
    await queue.release("job_0001", owner="worker-a")

    stored = await queue.get("job_0001")
    assert stored is not None
    assert stored.state is JobState.PENDING
    assert stored.attempts == 0
    assert stored.lease_owner is None

    assert (
        await queue.claim(
            owner="worker-b", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START
        )
        is not None
    )


# --------------------------------------------------------------------------- #
# Crash recovery and cancellation
# --------------------------------------------------------------------------- #


async def test_an_expired_lease_is_reclaimed(queue: SqlJobQueue, run: str) -> None:
    """A worker that dies mid-job must not take the job with it."""
    await queue.enqueue([job("job_0001", run, origin_id="org_1")])
    await queue.claim(owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START)

    after = START + timedelta(seconds=LEASE + 1)
    assert await queue.reclaim_expired(now=after) == 1

    stored = await queue.get("job_0001")
    assert stored is not None
    assert stored.state is JobState.PENDING
    assert stored.lease_owner is None
    assert stored.attempts == 1
    assert stored.last_error is not None
    assert "lease expired" in stored.last_error

    assert (
        await queue.claim(
            owner="worker-b", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=after
        )
        is not None
    )


async def test_a_live_lease_is_not_reclaimed(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue([job("job_0001", run, origin_id="org_1")])
    await queue.claim(owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START)
    assert await queue.reclaim_expired(now=START + timedelta(seconds=LEASE - 1)) == 0


async def test_a_job_that_keeps_killing_its_worker_is_eventually_failed(queue: SqlJobQueue, run: str) -> None:
    """Counting claims, not failures, is what stops an infinite crash loop."""
    await queue.enqueue([job("job_0001", run, origin_id="org_1", max_attempts=2)])
    now = START
    for _ in range(2):
        claim = await queue.claim(
            owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=now
        )
        assert claim is not None
        now += timedelta(seconds=LEASE + 1)
        await queue.reclaim_expired(now=now)

    stored = await queue.get("job_0001")
    assert stored is not None
    assert stored.state is JobState.FAILED
    assert await queue.pending_count(run) == 0


async def test_cancelling_a_run_stops_pending_and_in_flight_work(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue([job(f"job_{i:04d}", run, origin_id=f"org_{i}") for i in range(4)])
    await queue.claim(owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START)

    assert await queue.cancel_run(run) == 4
    assert await queue.pending_count(run) == 0
    assert await queue.heartbeat("job_0000", owner="worker-a", lease_expires_at=START) is False
    assert (
        await queue.claim(
            owner="worker-b", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START
        )
        is None
    )


async def test_cancelling_does_not_touch_finished_jobs(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue([job("job_0001", run, origin_id="org_1")])
    await queue.claim(owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START)
    await queue.complete("job_0001", owner="worker-a")

    assert await queue.cancel_run(run) == 0
    stored = await queue.get("job_0001")
    assert stored is not None
    assert stored.state is JobState.DONE


async def test_pending_count_covers_pending_and_leased(queue: SqlJobQueue, run: str) -> None:
    await queue.enqueue([job(f"job_{i:04d}", run, origin_id=f"org_{i}") for i in range(3)])
    await queue.claim(owner="worker-a", job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START)
    assert await queue.pending_count(run) == 3


async def test_failed_for_run_lists_only_permanent_failures_with_their_reason(
    queue: SqlJobQueue, run: str
) -> None:
    await queue.enqueue([job(f"job_{i:04d}", run, origin_id=f"org_{i}") for i in range(3)])
    for owner in ("worker-a", "worker-b"):
        await queue.claim(owner=owner, job_types=[JobType.RETRIEVE_ROBOTS], lease_seconds=LEASE, now=START)
    await queue.fail("job_0000", owner="worker-a", error="every method was skipped", retry_at=None)
    await queue.fail("job_0001", owner="worker-b", error="transient", retry_at=START)

    failed = await queue.failed_for_run(run)

    assert [(j.job_id, j.state, j.last_error) for j in failed] == [
        ("job_0000", JobState.FAILED, "every method was skipped")
    ]
    assert await queue.failed_for_run("run_none") == []


async def test_reading_an_unknown_job_returns_none(queue: SqlJobQueue) -> None:
    assert await queue.get("nope") is None


# --------------------------------------------------------------------------- #
# Backoff
# --------------------------------------------------------------------------- #


def test_backoff_grows_and_is_capped() -> None:
    source = random.Random(7)  # noqa: S311 - test determinism
    delays = [backoff_delay(attempt, jitter=source) for attempt in range(1, 15)]
    assert all(BASE_BACKOFF_SECONDS <= delay <= MAX_BACKOFF_SECONDS for delay in delays)
    assert max(delays) <= MAX_BACKOFF_SECONDS
    assert delays[-1] > delays[0]


def test_backoff_is_jittered_so_a_thousand_origins_do_not_retry_in_lockstep() -> None:
    source = random.Random(11)  # noqa: S311 - test determinism
    delays = {round(backoff_delay(5, jitter=source), 6) for _ in range(50)}
    assert len(delays) > 40, "backoff is not jittered"


def test_the_first_attempt_waits_the_base_delay() -> None:
    assert backoff_delay(1, jitter=random.Random(3)) == BASE_BACKOFF_SECONDS  # noqa: S311
