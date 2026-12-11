"""Stage 9a: a run executed through the job queue, end to end, against the fixture server.

Same three-way check as the synchronous run's tests: the conclusion, what was
stored, and what was requested. The queued path must not widen what is fetched:
only ``/robots.txt``, no bait, one request per origin, nothing at all while a
host's circuit breaker is open.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.jobs import JobRecord, JobState, JobType
from robots_intel.application.ports.repositories import RunRecord
from robots_intel.application.ports.retrieval import (
    AdapterAvailability,
    AdapterExecution,
    AdapterHealth,
    RobotsFetchRequest,
    TimingBreakdown,
)
from robots_intel.application.use_cases.analyse_origin import AnalysisOptions
from robots_intel.application.use_cases.collect_history import HistoryOptions
from robots_intel.application.use_cases.discover_hosts import DiscoveryOptions
from robots_intel.application.use_cases.job_worker import OutcomeKind
from robots_intel.application.use_cases.queued_run import (
    AnalyseQueuedOrigin,
    options_from_run,
    origin_job_payload,
    origin_resource_id,
    resource_from_payload,
)
from robots_intel.config import DatabaseSettings, RetrievalSettings, Settings
from robots_intel.domain.bots.models import BotCatalogue
from robots_intel.domain.errors import ConfigurationError, HostNotAllowedError
from robots_intel.domain.origins.models import DiscoveredHost, Origin, RobotsResourceRef
from robots_intel.domain.status import (
    AdapterName,
    DiscoverySource,
    HistoricalStatus,
    ResourceKind,
    RetrievalStatus,
    RunState,
)
from robots_intel.infrastructure.retrieval.browser import BrowserRetrievalAdapter
from robots_intel.interfaces.composition import Container, build_container
from tests.fixtures.server import FixtureServer
from tests.integration.test_history_run import CannedHistory, archive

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


# --------------------------------------------------------------------------- #
# Per-run retrieval methods (ADR 0029)
# --------------------------------------------------------------------------- #


async def _attempted(container: Container, run_id: str) -> list[list[str]]:
    stored = await container.stored_results().run_result(run_id)
    assert stored is not None
    return [[str(a.execution.adapter) for a in origin.attempts] for origin in stored[1]]


async def test_a_queued_run_uses_the_rungs_it_was_created_with(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    """The configured ladder is http only; this run asked for curl_cffi alone, and curl_cffi
    is what fetched the file. The selection is recorded with the run."""
    assert local_container.configured_adapters() == (AdapterName.HTTP,)
    chosen = dataclasses.replace(options(local_container), adapters=(AdapterName.CURL_CFFI,))
    run_id = await local_container.enqueue_run()(plan_origins([fixture_server.origin]), chosen)
    assert await drain(local_container) == 1
    run = await run_state(local_container, run_id)
    assert run.state is RunState.COMPLETED
    assert json.loads(run.options)["adapters"] == ["curl_cffi"]
    assert await _attempted(local_container, run_id) == [["curl_cffi"]]
    assert list(fixture_server.log.paths) == ["/robots.txt"]


async def test_a_run_without_a_selection_uses_the_configured_ladder(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    run_id = await local_container.enqueue_run()(
        plan_origins([fixture_server.origin]), options(local_container)
    )
    await drain(local_container)
    run = await run_state(local_container, run_id)
    assert json.loads(run.options)["adapters"] is None
    assert await _attempted(local_container, run_id) == [["http"]]


async def test_selected_rungs_escalate_only_on_no_answer_and_stop_on_a_challenge(
    local_container: Container,
) -> None:
    """A challenge stops the selected ladder at its first rung: the second selected rung is
    never tried, whatever was selected (``may_escalate``)."""
    with FixtureServer(root_mode="challenge") as server:
        chosen = dataclasses.replace(
            options(local_container), adapters=(AdapterName.HTTP, AdapterName.CURL_CFFI)
        )
        run_id = await local_container.enqueue_run()(plan_origins([server.origin]), chosen)
        await drain(local_container)
        assert await _attempted(local_container, run_id) == [["http"]]
        assert list(server.log.paths) == ["/robots.txt"]


def test_options_from_an_older_run_without_adapters_mean_the_configured_ladder() -> None:
    assert options_from_run(_older_run_record(), None).adapters is None


def _older_run_record() -> RunRecord:
    return RunRecord(
        run_id="run_old",
        state=RunState.COMPLETED,
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
        started_at=None,
        finished_at=None,
        options=json.dumps(
            {
                "agents": ["*"],
                "probe_paths": ["/"],
                "profile": "rfc9309",
                "user_agent": "ua",
                "timeout_seconds": 5.0,
                "max_bytes": 1024,
                "max_redirects": 5,
                "bot_catalogue": None,
                "compare_profiles": True,
            }
        ),
        origin_count=0,
        completed_count=0,
        failed_count=0,
    )


@dataclasses.dataclass
class _SkippingRung:
    """A rung that refuses every request before sending anything, as a browser does for a
    host off its allow-list. No browser is launched in the default suite."""

    name: AdapterName = AdapterName.PLAYWRIGHT
    calls: int = 0

    async def availability(self) -> AdapterAvailability:
        return AdapterAvailability(adapter=self.name, installed=True)

    async def health(self) -> AdapterHealth:  # pragma: no cover - never asked here
        raise NotImplementedError

    async def fetch(self, request: RobotsFetchRequest) -> AdapterExecution:
        self.calls += 1
        raise HostNotAllowedError(str(self.name), reason="not on the allow-list; nothing was requested")

    async def aclose(self) -> None:
        return None


async def test_a_skipped_rung_is_stored_with_its_reason_and_never_shown_as_attempted(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    """Playwright chosen first but skipped for this host, then http. Playwright is stored as
    skipped with its reason; http is the only attempt and the only request."""
    skipping = _SkippingRung()
    local_container._adapters.append(skipping)  # the container's own rung for that name
    chosen = dataclasses.replace(
        options(local_container), adapters=(AdapterName.PLAYWRIGHT, AdapterName.HTTP)
    )
    run_id = await local_container.enqueue_run()(plan_origins([fixture_server.origin]), chosen)
    await drain(local_container)
    assert skipping.calls == 1
    assert await _attempted(local_container, run_id) == [["http"]]
    stored = await local_container.stored_results().run_result(run_id)
    assert stored is not None
    record = stored[1][0].record
    assert record.skipped_adapters == (
        (AdapterName.PLAYWRIGHT, "not on the allow-list; nothing was requested"),
    )
    assert list(fixture_server.log.paths) == ["/robots.txt"]


# --------------------------------------------------------------------------- #
# Discovery, variants and history on the queued path (open issue 38, ADR 0029)
# --------------------------------------------------------------------------- #


async def _origins_of(container: Container, run_id: str) -> list[tuple[str, str]]:
    async with container.unit_of_work() as uow:
        page = await uow.origins.list_for_run(run_id, limit=50)
    return sorted((o.origin.key, o.provenance.source) for o in page.items)


async def test_a_queued_run_with_discovery_analyses_the_evidenced_host_one_hop_only(
    local_container: Container,
) -> None:
    """Same evidence as the synchronous run's discovery test: ``Host: localhost`` is analysed
    as an additional origin through its own job; ``127.0.0.2`` (below the threshold) and the
    ``/shop/robots.txt`` candidate are recorded only, and the additional origin's own
    evidence is not followed. Exactly two robots.txt requests, no bait."""
    with FixtureServer(root_mode="discovery") as server:
        run_id = await local_container.enqueue_run()(
            plan_origins([server.origin]),
            options(local_container),
            discovery=DiscoveryOptions(enabled=True),
        )
        assert await drain(local_container) == 2
        paths, bait, port = server.log.paths, server.log.bait_hits(), server.port

    assert paths == ("/robots.txt", "/robots.txt")
    assert bait == ()
    origins = await _origins_of(local_container, run_id)
    assert [key for key, _ in origins] == [f"http://127.0.0.1:{port}", f"http://localhost:{port}"]
    assert dict(origins)[f"http://localhost:{port}"] == "discovery"
    run = await run_state(local_container, run_id)
    assert run.origin_count == 1, "an additional origin is not an input"
    assert run.state is RunState.COMPLETED
    assert json.loads(run.options)["discovery"]["enabled"] is True


async def test_discovery_off_on_a_queued_run_adds_nothing(local_container: Container) -> None:
    with FixtureServer(root_mode="discovery") as server:
        run_id = await local_container.enqueue_run()(plan_origins([server.origin]), options(local_container))
        assert await drain(local_container) == 1
        assert server.log.paths == ("/robots.txt",)
    assert len(await _origins_of(local_container, run_id)) == 1


async def test_a_queued_run_collects_history_for_its_input_only(
    local_container: Container, fixture_server: FixtureServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The archives are the labelled fakes of the history tests: nothing leaves the machine."""
    asked: list[str] = []
    canned = CannedHistory((archive(),), asked)
    monkeypatch.setattr(Container, "collect_history", lambda _self: canned)
    run_id = await local_container.enqueue_run()(
        plan_origins([fixture_server.origin]),
        options(local_container),
        history=HistoryOptions(enabled=True),
    )
    assert await drain(local_container) == 1
    assert asked == [fixture_server.origin]
    async with local_container.unit_of_work() as uow:
        (origin,) = (await uow.origins.list_for_run(run_id, limit=5)).items
        snapshots = await uow.origins.list_snapshots(origin.origin_id)
    assert origin.historical_status is not HistoricalStatus.NOT_REQUESTED
    assert len(snapshots) >= 1
    assert list(fixture_server.log.paths) == ["/robots.txt"]
    run = await run_state(local_container, run_id)
    assert json.loads(run.options)["history"]["enabled"] is True


def test_an_additional_origin_survives_the_job_payload() -> None:
    discovered = DiscoveredHost(
        host="localhost",
        source=DiscoverySource.HOST_DIRECTIVE,
        evidence="Host: localhost",
        discovered_at=datetime(2026, 12, 10, tzinfo=UTC),
        confidence=0.5,
    )
    origin = Origin("http", "localhost", 8081)
    resource = RobotsResourceRef(
        url=origin.robots_url,
        origin=origin,
        kind=ResourceKind.ADDITIONAL,
        discovered_from=discovered,
        notes=("named by a Host: line",),
    )
    assert resource_from_payload(origin_job_payload(resource)) == resource


@dataclasses.dataclass
class _NoFileRung:
    """A rung that answers "no robots.txt here" (404) for any URL without a network.

    The variants of ``https://shop.example`` need a dotted name on the default port,
    which no loopback fixture can be; this fake is what lets the queued path be shown
    without one byte leaving the machine."""

    name: AdapterName = AdapterName.CAMOUFOX
    asked: list[str] = dataclasses.field(default_factory=list)

    async def availability(self) -> AdapterAvailability:
        return AdapterAvailability(adapter=self.name, installed=True)

    async def health(self) -> AdapterHealth:  # pragma: no cover - never asked here
        raise NotImplementedError

    async def fetch(self, request: RobotsFetchRequest) -> AdapterExecution:
        self.asked.append(request.resource.url)
        at = datetime(2026, 12, 10, tzinfo=UTC)
        return AdapterExecution(
            adapter=self.name,
            adapter_version="fake",
            profile="fake-no-network",
            requested_url=request.resource.url,
            final_url=request.resource.url,
            started_at=at,
            finished_at=at,
            status=RetrievalStatus.NOT_FOUND,
            http_status=404,
            headers=(),
            redirect_chain=(),
            resolved_ips=(),
            timing=TimingBreakdown(total_ms=1.0),
            tls=None,
            body=None,
            validation=None,
        )

    async def aclose(self) -> None:
        return None


async def test_variants_on_a_queued_run_become_their_own_origins_and_jobs(
    local_container: Container,
) -> None:
    """``https://shop.example`` with both variant switches: ``http://shop.example`` and
    ``https://www.shop.example`` are added as additional origins, each analysed by its own
    job (ADR 0029). The variants' own evidence is never followed, and the run's count is
    its one input."""
    rung = _NoFileRung()
    local_container._adapters.append(rung)  # the container's own rung for that name
    chosen = dataclasses.replace(options(local_container), adapters=(AdapterName.CAMOUFOX,))
    run_id = await local_container.enqueue_run()(
        plan_origins(["https://shop.example"]),
        chosen,
        discovery=DiscoveryOptions(enabled=True, scheme_variant=True, www_variant=True),
    )
    assert await drain(local_container) == 3
    origins = dict(await _origins_of(local_container, run_id))
    assert set(origins) == {"https://shop.example", "http://shop.example", "https://www.shop.example"}
    assert origins["http://shop.example"] == origins["https://www.shop.example"] == "discovery"
    assert sorted(rung.asked) == [
        "http://shop.example/robots.txt",
        "https://shop.example/robots.txt",
        "https://www.shop.example/robots.txt",
    ]
    run = await run_state(local_container, run_id)
    assert run.origin_count == 1, "a variant is not an input"
    assert run.state is RunState.COMPLETED_WITH_FAILURES, "the input's own 404 counts, its variants do not"


async def test_a_run_whose_every_method_is_skipped_fails_the_job_once_with_the_reasons(
    local_container: Container,
) -> None:
    """Camoufox chosen alone for a host off its allow-list: nothing is sent, the origin
    is not given an invented status, and the job fails once (not three times) with each
    skipped method and its reason in the record."""
    skipping = _SkippingRung(name=AdapterName.CAMOUFOX)
    local_container._adapters.append(skipping)  # the container's own rung for that name
    chosen = dataclasses.replace(options(local_container), adapters=(AdapterName.CAMOUFOX,))
    run_id = await local_container.enqueue_run()(plan_origins(["https://shop.example"]), chosen)
    job = await _the_job(local_container, run_id)
    outcome = await _handler(local_container)(job)
    assert outcome.kind is OutcomeKind.FAIL
    assert "nothing was sent" in outcome.detail
    assert "camoufox: not on the allow-list; nothing was requested" in outcome.detail
    assert skipping.calls == 1
    assert await _origins_of(local_container, run_id) == []
