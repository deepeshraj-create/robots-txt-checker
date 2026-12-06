"""Stage 9a: a run executed through the job queue, end to end, against the fixture server.

Same three-way check as the synchronous run's tests: the conclusion, what was
stored, and what was requested. The queued path must not widen what is fetched:
only ``/robots.txt``, no bait, one request per origin, nothing at all while a
host's circuit breaker is open.
"""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import Iterator
from pathlib import Path

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.jobs import JobRecord, JobState, JobType
from robots_intel.application.ports.repositories import RunRecord
from robots_intel.application.ports.retrieval import AdapterExecution, RobotsFetchRequest
from robots_intel.application.use_cases.analyse_origin import AnalysisOptions
from robots_intel.application.use_cases.queued_run import (
    AnalyseQueuedOrigin,
    options_from_run,
    origin_job_payload,
    origin_resource_id,
    resource_from_payload,
)
from robots_intel.config import DatabaseSettings, RetrievalSettings, Settings
from robots_intel.domain.bots.models import BotCatalogue
from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.origins.models import Origin
from robots_intel.domain.status import RunState
from robots_intel.infrastructure.retrieval.browser import BrowserRetrievalAdapter
from robots_intel.interfaces.composition import Container, build_container
from tests.fixtures.server import FixtureServer

AGENTS = ("*", "Googlebot")
PROBES = ("/", "/admin", "/admin/public")


def server_in(mode: str | None = None) -> Iterator[FixtureServer]:
    with FixtureServer(root_mode=mode) as running:
        yield running


def origin_of(server: FixtureServer) -> Origin:
    return plan_origins([server.origin]).resources[0].origin


def options(container: Container) -> AnalysisOptions:
    return container.analysis_options(agents=AGENTS, probe_paths=PROBES)


async def drain(container: Container) -> int:
    """Run the worker until the queue has nothing runnable. Returns jobs processed."""
    worker = container.job_worker(owner="test-worker")
    processed = 0
    while await worker.run_once():
        processed += 1
    return processed


async def run_state(container: Container, run_id: str) -> RunRecord:
    async with container.unit_of_work() as uow:
        run = await uow.runs.get(run_id)
    assert run is not None
    return run


async def test_a_queued_run_analyses_each_origin_once_and_closes_the_run(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    run_id = await local_container.enqueue_run()(
        plan_origins([fixture_server.origin]), options(local_container)
    )
    assert (await run_state(local_container, run_id)).state is RunState.PENDING

    assert await drain(local_container) == 1

    assert fixture_server.log.paths == ("/robots.txt",)
    assert fixture_server.log.bait_hits() == ()
    run = await run_state(local_container, run_id)
    assert run.state is RunState.COMPLETED
    assert run.started_at is not None
    assert run.finished_at is not None
    async with local_container.unit_of_work() as uow:
        stored = await uow.origins.find_by_key(run_id, origin_of(fixture_server).key)
        assert stored is not None
        assert await uow.analyses.get_origin_projection(stored.origin_id) is not None
    assert await local_container.jobs.pending_count(run_id) == 0


async def test_a_challenge_is_a_stored_result_not_a_retried_job(local_container: Container) -> None:
    for server in server_in("challenge"):
        run_id = await local_container.enqueue_run()(plan_origins([server.origin]), options(local_container))
        assert await drain(local_container) == 1
        assert server.log.paths == ("/robots.txt",), "a challenge is never asked again"
        assert (await run_state(local_container, run_id)).state is RunState.COMPLETED_WITH_FAILURES


async def test_a_job_whose_origin_is_already_stored_sends_nothing(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    """A lease that expired after the commit must not cause a second request."""
    run_id = await local_container.enqueue_run()(
        plan_origins([fixture_server.origin]), options(local_container)
    )
    await drain(local_container)
    job = await _the_job(local_container, run_id)

    handler = _handler(local_container)
    reopened = dataclasses.replace(job, state=JobState.LEASED)
    async with local_container.unit_of_work() as uow:
        await uow.runs.set_state(run_id, RunState.RUNNING, at=local_container.clock.now())
        await uow.commit()
    outcome = await handler(reopened)

    assert outcome.kind == "done"
    assert fixture_server.log.paths == ("/robots.txt",)


async def test_an_open_circuit_breaker_defers_the_job_and_sends_nothing(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    limiter = local_container.rate_limiter
    for _ in range(limiter.failure_threshold):
        limiter.note_failure(origin_of(fixture_server).host)
    assert limiter.is_tripped(origin_of(fixture_server).host)

    run_id = await local_container.enqueue_run()(
        plan_origins([fixture_server.origin]), options(local_container)
    )
    assert await drain(local_container) == 1

    assert fixture_server.log.paths == ()
    job = await _the_job(local_container, run_id)
    assert job.state is JobState.PENDING
    assert job.attempts == 0
    assert job.last_error is not None
    assert "circuit breaker open" in job.last_error
    assert (await run_state(local_container, run_id)).state is not RunState.COMPLETED


async def test_a_transient_failure_counts_against_the_host_and_an_answer_resets_it(
    local_container: Container,
) -> None:
    limiter = local_container.rate_limiter
    limiter.failure_threshold = 1
    for server in server_in("error"):
        await local_container.enqueue_run()(plan_origins([server.origin]), options(local_container))
        await drain(local_container)
        assert limiter.is_tripped(origin_of(server).host), "a 5xx is a transient failure (TRANSIENT_STATUSES)"
        limiter.note_success(origin_of(server).host)
        assert not limiter.is_tripped(origin_of(server).host)
        assert server.log.paths == ("/robots.txt",)


async def test_several_origins_run_concurrently_and_each_is_asked_once(local_container: Container) -> None:
    servers = [FixtureServer() for _ in range(3)]
    for server in servers:
        server.__enter__()
    try:
        plan = plan_origins([server.origin for server in servers])
        run_id = await local_container.enqueue_run()(plan, options(local_container))
        worker = local_container.job_worker(owner="test-worker")
        stop = asyncio.Event()
        loop = asyncio.create_task(worker.run(stop))
        deadline = asyncio.get_running_loop().time() + 20
        while (await run_state(local_container, run_id)).state is not RunState.COMPLETED:
            assert asyncio.get_running_loop().time() < deadline, "the run did not finish"
            await asyncio.sleep(0.05)
        stop.set()
        await asyncio.wait_for(loop, timeout=10)
        for server in servers:
            assert server.log.paths == ("/robots.txt",)
            assert server.log.bait_hits() == ()
    finally:
        for server in servers:
            server.__exit__(None, None, None)


async def test_an_empty_plan_closes_its_run_at_once(local_container: Container) -> None:
    run_id = await local_container.enqueue_run()(plan_origins([]), options(local_container))
    assert (await run_state(local_container, run_id)).state is RunState.COMPLETED
    assert await drain(local_container) == 0


# --------------------------------------------------------------------------- #
# Payloads and options
# --------------------------------------------------------------------------- #


def test_a_payload_rebuilds_the_same_resource_with_its_provenance() -> None:
    plan = plan_origins(["Example.com/some/page"], source="upload.csv")
    resource = plan.resources[0]
    rebuilt = resource_from_payload(origin_job_payload(resource))
    assert rebuilt.origin == resource.origin
    assert rebuilt.url == resource.url
    assert rebuilt.provenance == resource.provenance


async def test_a_run_is_refused_under_a_different_bot_catalogue(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    run_id = await local_container.enqueue_run()(
        plan_origins([fixture_server.origin]), options(local_container)
    )
    run = await run_state(local_container, run_id)
    catalogue = local_container.bot_catalogue()

    assert options_from_run(run, catalogue).catalogue is catalogue
    other = BotCatalogue(entries=catalogue.entries, source=catalogue.source, version="not-the-same")
    with pytest.raises(ConfigurationError, match="bot catalogue"):
        options_from_run(run, other)

    handler = _handler(local_container, catalogue=other)
    outcome = await handler(await _the_job(local_container, run_id))
    assert outcome.kind == "fail"
    assert fixture_server.log.paths == ()


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def _handler(container: Container, *, catalogue: BotCatalogue | None = None) -> AnalyseQueuedOrigin:
    return AnalyseQueuedOrigin(
        runs=container.analyse_run(),
        clock=container.clock,
        catalogue=catalogue or container.bot_catalogue(),
        rate_limiter=container.rate_limiter,
    )


async def _the_job(container: Container, run_id: str) -> JobRecord:
    from sqlalchemy import select  # noqa: PLC0415 - test-only lookup by run

    from robots_intel.infrastructure.persistence.tables import JobRow  # noqa: PLC0415

    async with container.session_factory() as session:
        job_id = await session.scalar(
            select(JobRow.job_id).where(
                JobRow.run_id == run_id, JobRow.job_type == JobType.RETRIEVE_ROBOTS.value
            )
        )
    assert job_id is not None
    job = await container.jobs.get(job_id)
    assert job is not None
    return job


def test_a_long_origin_key_still_fits_the_job_key() -> None:
    """``jobs.resource_id`` is ``String(40)``; a hostname can be 253 characters."""
    long_key = "https://" + ".".join(["a" * 60] * 4) + ".example"
    resource_id = origin_resource_id(long_key)
    assert len(resource_id) == 40
    assert resource_id == origin_resource_id(long_key)
    assert resource_id != origin_resource_id(long_key + "x")


# --------------------------------------------------------------------------- #
# Composition: the worker and the browser cap
# --------------------------------------------------------------------------- #


def test_the_worker_is_sized_by_global_concurrency(local_container: Container) -> None:
    worker = local_container.job_worker(owner="sized")
    assert worker.concurrency == local_container.settings.retrieval.global_concurrency
    assert tuple(worker.handlers) == (JobType.RETRIEVE_ROBOTS,)
    assert worker.after_job is not None


async def test_every_browser_rung_shares_one_cap_sized_by_browser_concurrency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Constructed only; no browser is launched and nothing is fetched."""
    settings = Settings(
        environment="ci",
        database=DatabaseSettings(url=f"sqlite+aiosqlite:///{(tmp_path / 'cap.db').as_posix()}"),
        retrieval=RetrievalSettings(enable_playwright=True, enable_camoufox=True, browser_concurrency=2),
    )
    container = build_container(settings)
    try:
        browsers = [
            a for a in container.retrieval_ladder().adapters if isinstance(a, BrowserRetrievalAdapter)
        ]
        assert len(browsers) == 2
        slots = {id(adapter.browser_slots) for adapter in browsers}
        assert len(slots) == 1
        assert browsers[0].browser_slots is not None

        active = 0
        peak = 0

        async def fake_fetch(self: BrowserRetrievalAdapter, request: RobotsFetchRequest) -> AdapterExecution:
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.05)
            active -= 1
            raise _StopError

        monkeypatch.setattr(BrowserRetrievalAdapter, "_fetch", fake_fetch)
        request = RobotsFetchRequest(
            resource=plan_origins(["example.com"]).resources[0],
            user_agent=settings.retrieval.user_agent,
            timeout_seconds=1.0,
            max_bytes=1024,
        )
        calls = [browsers[i % 2].fetch(request) for i in range(6)]
        results = await asyncio.gather(*calls, return_exceptions=True)
        assert all(isinstance(result, _StopError) for result in results)
        assert peak == 2
    finally:
        await container.engine.dispose()


class _StopError(Exception):
    """Ends the fake fetch: nothing is ever requested."""
