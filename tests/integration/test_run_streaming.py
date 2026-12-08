"""Stage 10 T2: a run hands each origin on as it is stored, and keeps only a summary.

The synchronous run used to keep every full analysis until it returned, about
half a megabyte per large robots.txt. These tests pin what replaced that:

* each origin reaches the consumer once, in run order, only after its evidence
  is committed, with the discovery and history a reporter needs;
* the run's counts and state come from compact summaries, and agree with the
  full analyses when a caller asks to keep them (``retain_analyses=True``);
* no analysis outlives a run that did not ask to keep it;
* the streamed report (:class:`ReportStream`) is byte-for-byte the document
  ``render_json`` builds from the kept analyses: indented and compact, with no
  origins, one, several, discovery and history.
"""

from __future__ import annotations

import dataclasses
import gc
import io
from dataclasses import dataclass, replace

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.use_cases.analyse_origin import AnalysisOptions, OriginAnalysis
from robots_intel.application.use_cases.analyse_run import (
    AnalyseRun,
    CompletedOrigin,
    OriginSummary,
    RunResult,
)
from robots_intel.application.use_cases.collect_history import HistoryOptions
from robots_intel.application.use_cases.discover_hosts import DiscoveryOptions, DiscoveryOutcome
from robots_intel.domain.status import ResourceKind, RetrievalStatus, RunState
from robots_intel.infrastructure.reporting.json_report import ReportStream, render_json
from robots_intel.interfaces.composition import Container
from tests.fixtures.server import FixtureServer
from tests.integration.test_history_run import CannedHistory, archive

GENERATED_AT = "2026-12-08T00:00:00+00:00"


def options(container: Container) -> AnalysisOptions:
    return container.analysis_options(agents=("*", "GPTBot"), probe_paths=("/", "/admin"))


def streamed(result: RunResult, origins: list[CompletedOrigin], indent: int | None) -> bytes:
    with ReportStream(indent=indent) as report:
        for done in origins:
            report.add(done.analysis, done.origin_id, done.discovery, done.history, done.history_changes)
        out = io.BytesIO()
        report.write(result, out, generated_at=GENERATED_AT)
    return out.getvalue()


def assert_stream_matches(result: RunResult, origins: list[CompletedOrigin]) -> None:
    """The streamed report equals render_json of the kept analyses, both layouts."""
    for indent in (2, None):
        expected = render_json(result, generated_at=GENERATED_AT, indent=indent)
        assert streamed(result, origins, indent) == expected, indent


def live_analyses() -> int:
    gc.collect()
    return sum(1 for obj in gc.get_objects() if type(obj) is OriginAnalysis)


# --------------------------------------------------------------------------- #
# The consumer and the summaries
# --------------------------------------------------------------------------- #


async def test_by_default_a_run_keeps_summaries_and_counts_them_as_before(local_container: Container) -> None:
    with (
        FixtureServer() as ok,
        FixtureServer(root_mode="missing") as missing,
        FixtureServer(root_mode="challenge") as challenge,
    ):
        plan = plan_origins([ok.origin, missing.origin, challenge.origin])
        compact = await local_container.analyse_run()(plan, options(local_container))
        kept = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)

    assert compact.analyses == ()
    assert compact.inputs == ()
    assert [s.origin_key for s in compact.summaries] == [r.origin.key for r in plan.resources]
    stored_ids = [compact.origin_ids[r.origin.key] for r in plan.resources]
    assert [s.origin_id for s in compact.summaries] == stored_ids
    # Everything but the stored ids is the same as the full analyses say.
    assert [replace(s, origin_id="") for s in compact.summaries] == [
        OriginSummary.of(a, "") for a in kept.analyses
    ]
    assert kept.origins == kept.summaries
    for result in (compact, kept):
        assert result.state is RunState.COMPLETED_WITH_FAILURES
        # A 404 is an answer but not a retrieval success: completed counts successes.
        assert (result.completed, result.failed, result.readable) == (1, 2, 1)
        assert [s.readable for s in result.input_summaries] == [True, False, False]
    assert compact.summaries[2].retrieval_status is RetrievalStatus.CHALLENGE_DETECTED
    assert compact.summaries[2].stop_reason == kept.analyses[2].stop_reason


async def test_a_result_built_from_analyses_alone_derives_its_summaries(local_container: Container) -> None:
    """A stored run or a fixture passes analyses only; the counts still hold."""
    with FixtureServer(root_mode="missing") as server:
        kept = await local_container.analyse_run()(
            plan_origins([server.origin]), options(local_container), retain_analyses=True
        )
    rebuilt = RunResult(kept.run_id, kept.state, kept.analyses, kept.plan, origin_ids=kept.origin_ids)
    assert rebuilt.summaries == kept.summaries
    assert (rebuilt.completed, rebuilt.failed, rebuilt.readable) == (0, 1, 0)
    assert RunResult("r", RunState.COMPLETED, (), kept.plan).summaries == ()


@dataclass(slots=True)
class LoggedRun(AnalyseRun):
    """Records when each origin's evidence was committed, beside the consumer's calls."""

    log: list[tuple[str, str]] = dataclasses.field(default_factory=list)

    async def _store(
        self, run_id: str, analysis: OriginAnalysis, outcome: DiscoveryOutcome, options: AnalysisOptions
    ) -> str:
        origin_id = await AnalyseRun._store(self, run_id, analysis, outcome, options)
        self.log.append(("stored", analysis.resource.origin.key))
        return origin_id


def logged(container: Container) -> LoggedRun:
    run = container.analyse_run()
    return LoggedRun(**{f.name: getattr(run, f.name) for f in dataclasses.fields(AnalyseRun)})


async def test_each_origin_reaches_the_consumer_once_in_order_after_it_is_stored(
    local_container: Container,
) -> None:
    run = logged(local_container)
    seen: list[CompletedOrigin] = []

    def consume(done: CompletedOrigin) -> None:
        run.log.append(("consumed", done.analysis.resource.origin.key))
        seen.append(done)

    with FixtureServer(root_mode="discovery") as server:
        result = await run(
            plan_origins([server.origin]),
            options(local_container),
            discovery=DiscoveryOptions(enabled=True),
            consumer=consume,
        )
        port = server.port
    first, second = f"http://127.0.0.1:{port}", f"http://localhost:{port}"
    # Inputs first, then the additional origin; each handed on only once committed.
    assert run.log == [("stored", first), ("consumed", first), ("stored", second), ("consumed", second)]
    assert [d.origin_id for d in seen] == [result.origin_ids[first], result.origin_ids[second]]
    assert [d.analysis.resource.kind for d in seen] == [ResourceKind.AUTHORITATIVE, ResourceKind.ADDITIONAL]
    assert seen[0].discovery is result.discovery[first]
    assert seen[1].discovery is result.discovery[second]
    assert all(d.history is None and d.history_changes is None for d in seen)
    async with local_container.unit_of_work() as uow:
        for done in seen:
            assert await uow.origins.get(done.origin_id) is not None


async def test_with_discovery_off_the_consumer_gets_no_discovery(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    seen: list[CompletedOrigin] = []
    result = await local_container.analyse_run()(
        plan_origins([fixture_server.origin]), options(local_container), consumer=seen.append
    )
    assert result.discovery == {}
    assert [d.discovery for d in seen] == [None]


async def test_the_consumer_gets_an_inputs_history(local_container: Container) -> None:
    run = replace(local_container.analyse_run(), collect_history=CannedHistory((archive(),)))
    seen: list[CompletedOrigin] = []
    with FixtureServer() as server:
        result = await run(
            plan_origins([server.origin]),
            options(local_container),
            history=HistoryOptions(enabled=True),
            consumer=seen.append,
        )
        key = server.origin
    assert seen[0].history is result.history[key]
    assert seen[0].history_changes is result.history_changes[key]
    assert seen[0].history is not None
    assert seen[0].history_changes is not None


async def test_a_stopped_run_hands_on_only_what_was_stored(
    local_container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error part-way leaves the run as before; the consumer saw the stored origins only."""
    seen: list[CompletedOrigin] = []
    calls = 0
    original = AnalyseRun._analyse

    async def failing_second(self: AnalyseRun, resource: object, opts: AnalysisOptions) -> OriginAnalysis:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("stopped")
        return await original(self, resource, opts)  # type: ignore[arg-type]

    monkeypatch.setattr(AnalyseRun, "_analyse", failing_second)
    with FixtureServer() as first, FixtureServer() as second:
        with pytest.raises(RuntimeError, match="stopped"):
            await local_container.analyse_run()(
                plan_origins([first.origin, second.origin]), options(local_container), consumer=seen.append
            )
        stored = first.origin
    assert [d.analysis.resource.origin.key for d in seen] == [stored]


# --------------------------------------------------------------------------- #
# Nothing kept
# --------------------------------------------------------------------------- #


async def test_no_analysis_outlives_a_run_that_did_not_keep_them(local_container: Container) -> None:
    with FixtureServer() as ok, FixtureServer(root_mode="missing") as missing:
        plan = plan_origins([ok.origin, missing.origin])
        before = live_analyses()
        handed: list[str] = []
        compact = await local_container.analyse_run()(
            plan, options(local_container), consumer=lambda done: handed.append(done.origin_id)
        )
        assert len(handed) == 2
        assert live_analyses() == before
        # The check is sensitive: a run that keeps them leaves exactly these alive.
        kept = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
        assert live_analyses() == before + 2
    assert len(compact.summaries) == len(kept.analyses) == 2


# --------------------------------------------------------------------------- #
# The streamed report, byte for byte
# --------------------------------------------------------------------------- #


async def collected_run(
    run: AnalyseRun, plan_values: list[str], container: Container, **kwargs: object
) -> tuple[RunResult, list[CompletedOrigin]]:
    seen: list[CompletedOrigin] = []
    result = await run(
        plan_origins(plan_values),
        options(container),
        consumer=seen.append,
        retain_analyses=True,
        **kwargs,  # type: ignore[arg-type]
    )
    return result, seen


async def test_the_streamed_report_is_render_json_for_one_and_several_origins(
    local_container: Container,
) -> None:
    with (
        FixtureServer() as ok,
        FixtureServer(root_mode="missing") as missing,
        FixtureServer(root_mode="challenge") as challenge,
    ):
        one = await collected_run(local_container.analyse_run(), [ok.origin], local_container)
        several = await collected_run(
            local_container.analyse_run(), [ok.origin, missing.origin, challenge.origin], local_container
        )
    assert_stream_matches(*one)
    assert_stream_matches(*several)
    assert len(several[1]) == 3


async def test_the_streamed_report_carries_discovery_and_history_identically(
    local_container: Container,
) -> None:
    with FixtureServer(root_mode="discovery") as server:
        with_discovery = await collected_run(
            local_container.analyse_run(),
            [server.origin],
            local_container,
            discovery=DiscoveryOptions(enabled=True),
        )
    run = replace(local_container.analyse_run(), collect_history=CannedHistory((archive(),)))
    with FixtureServer() as server:
        with_history = await collected_run(
            run, [server.origin], local_container, history=HistoryOptions(enabled=True)
        )
    assert len(with_discovery[1]) == 2
    assert with_history[0].history
    assert_stream_matches(*with_discovery)
    assert_stream_matches(*with_history)


def test_the_streamed_report_of_no_origins_is_render_json() -> None:
    empty = RunResult(run_id="r", state=RunState.COMPLETED, analyses=(), plan=plan_origins(["not a url"]))
    assert_stream_matches(empty, [])


def test_the_streamed_report_honours_other_indents(sample_completed: list[CompletedOrigin]) -> None:
    """Not only the CLI's two layouts: any indent json.dumps takes as a number."""
    result = RunResult(
        run_id="r",
        state=RunState.COMPLETED,
        analyses=tuple(d.analysis for d in sample_completed),
        plan=plan_origins([d.analysis.resource.url for d in sample_completed]),
        origin_ids={d.analysis.resource.origin.key: d.origin_id for d in sample_completed},
    )
    for indent in (0, 1, 4):
        assert streamed(result, sample_completed, indent) == render_json(
            result, generated_at=GENERATED_AT, indent=indent
        )


@pytest.fixture
def sample_completed() -> list[CompletedOrigin]:
    from tests.fixtures.sample_run import sample_run, unreadable_run  # noqa: PLC0415

    # Both fixtures are https://example.com, so a run of the two reports one id for both.
    runs = (sample_run(), unreadable_run())
    ids = {key: value for run in runs for key, value in run.origin_ids.items()}
    return [
        CompletedOrigin(analysis, ids[analysis.resource.origin.key], None, None, None)
        for run in runs
        for analysis in run.analyses
    ]


def test_a_failed_report_file_leaves_neither_the_target_nor_a_partial(
    tmp_path: object, sample_completed: list[CompletedOrigin], monkeypatch: pytest.MonkeyPatch
) -> None:
    from pathlib import Path  # noqa: PLC0415

    root = Path(str(tmp_path))
    target = root / "report.json"
    result = RunResult(run_id="r", state=RunState.COMPLETED, analyses=(), plan=plan_origins(["not a url"]))
    with ReportStream() as report:
        for done in sample_completed:
            report.add(done.analysis, done.origin_id, None)

        def broken(*_args: object, **_kwargs: object) -> None:
            raise OSError("disk full")

        monkeypatch.setattr("shutil.copyfileobj", broken)
        with pytest.raises(OSError, match="disk full"):
            report.write_file(result, target, generated_at=GENERATED_AT)
    assert list(root.iterdir()) == []
