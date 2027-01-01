"""Stage 10 T2: the CLI's output is unchanged now that it no longer keeps every analysis.

The command describes each origin as the run stores it, buffers the summary
and spools the report, and writes both after the run. These golden tests run
the real command and compare its stdout, stderr, report bytes and exit code
with what the previous code produced from the same run: the run is made to
keep its analyses as well (``retain_analyses=True``), and the reference is
``render_json`` of that result and a verbatim copy of the previous
``_print_summary`` (commit ``c70bee2``).
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

import pytest

from robots_intel.application.use_cases.analyse_origin import AnalysisOptions, OriginAnalysis
from robots_intel.application.use_cases.analyse_run import AnalyseRun, RunResult
from robots_intel.config import DatabaseSettings
from robots_intel.domain.errors import DomainError
from robots_intel.domain.origins.models import RobotsResourceRef
from robots_intel.infrastructure.persistence.engine import create_engine
from robots_intel.infrastructure.persistence.tables import Base
from robots_intel.infrastructure.reporting.json_report import render_json
from robots_intel.interfaces.cli import main as cli
from robots_intel.interfaces.cli.main import EXIT_CONFIGURATION, EXIT_INCOMPLETE, EXIT_OK, main
from tests.fixtures.server import FixtureServer


@pytest.fixture(autouse=True)
def cli_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, http_only_environment: None) -> None:
    """As ``test_cli_analyse.py``: configured through the environment, tables created."""
    database = tmp_path / "cli.db"
    monkeypatch.setenv("ROBOTS_INTEL__ENVIRONMENT", "ci")
    monkeypatch.setenv("ROBOTS_INTEL__DATABASE__URL", f"sqlite+aiosqlite:///{database.as_posix()}")
    monkeypatch.setenv("ROBOTS_INTEL__RETRIEVAL__ALLOW_PRIVATE_ADDRESSES", "true")
    monkeypatch.setenv("ROBOTS_INTEL__RETRIEVAL__REQUESTS_PER_SECOND_PER_HOST", "10")
    monkeypatch.setenv("ROBOTS_INTEL__RETRIEVAL__TIMEOUT_SECONDS", "5")

    async def create() -> None:
        engine = create_engine(DatabaseSettings(url=f"sqlite+aiosqlite:///{database.as_posix()}"))
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        await engine.dispose()

    asyncio.run(create())


@pytest.fixture
def kept(monkeypatch: pytest.MonkeyPatch) -> list[RunResult]:
    """Every run the CLI makes also keeps its analyses, for the reference output."""
    results: list[RunResult] = []
    original = AnalyseRun.__call__

    async def keeping(self: AnalyseRun, *args: Any, **kwargs: Any) -> RunResult:
        result = await original(self, *args, **{**kwargs, "retain_analyses": True})
        results.append(result)
        return result

    monkeypatch.setattr(AnalyseRun, "__call__", keeping)
    return results


def previous_summary(result: RunResult, stream: TextIO) -> None:
    """``_print_summary`` as it was before Stage 10 T2 (commit ``c70bee2``), verbatim but for the stream."""
    print(f"run {result.run_id}: {result.plan.describe()}", file=stream)
    for analysis in result.analyses:
        verdicts = ", ".join(f"{agent.token}={agent.verdict}" for agent in analysis.agents)
        detail = f" [{verdicts}]" if verdicts else ""
        print(
            f"  {analysis.resource.origin.key}: {analysis.retrieval_status}"
            f" -> {analysis.policy_status}{detail}",
            file=stream,
        )
        if analysis.escalated:
            trail = " -> ".join(f"{attempt.adapter}:{attempt.status}" for attempt in analysis.attempts)
            print(f"      escalated: {trail} ({analysis.stop_reason})", file=stream)
        for skipped in analysis.skipped_adapters:
            print(f"      {skipped.adapter} was not tried: {skipped.reason}", file=stream)
        for warning in analysis.warnings:
            where = f"line {warning.line}" if warning.line is not None else "file"
            print(f"      {warning.severity} {warning.code} ({where}): {warning.message}", file=stream)
        cli._print_catalogue(analysis, stream)
        cli._print_diagnosis(analysis, stream)
        cli._print_discovery(result.discovery.get(analysis.resource.origin.key), stream)
        key = analysis.resource.origin.key
        cli._print_history(result.history.get(key), result.history_changes.get(key), stream)
        if not analysis.readable:
            print(
                "      the rules were not read, so no verdict here is permission to crawl",
                file=stream,
            )
    readable = sum(1 for analysis in result.analyses if analysis.readable)
    print(
        f"{readable} of {len(result.analyses)} origin(s) had their rules read; state {result.state}",
        file=stream,
    )
    for rejected in result.plan.rejected:
        print(f"rejected {rejected.provenance.describe()}: {rejected.reason}", file=stream)


def summary_of(result: RunResult) -> str:
    out = io.StringIO()
    previous_summary(result, out)
    return out.getvalue()


def previous_exit(result: RunResult) -> int:
    return EXIT_OK if all(analysis.readable for analysis in result.inputs) else EXIT_INCOMPLETE


def report_of(result: RunResult, written: bytes, *, indent: int | None) -> bytes:
    """``render_json`` of the kept run, stamped with the time the CLI's report carries."""
    generated_at = json.loads(written)["generated_at"]
    return render_json(result, generated_at=generated_at, indent=indent)


def own(stderr: str) -> str:
    """stderr without the log records the command also emits there (startup warnings, httpx)."""
    return "".join(
        line for line in stderr.splitlines(keepends=True) if not line.startswith(('{"', "HTTP Request: "))
    )


def run_cli(argv: list[str], *modes: str | None) -> tuple[int, list[str]]:
    servers = [FixtureServer(root_mode=mode) for mode in modes]
    for server in servers:
        server.start()
    try:
        origins = [server.origin for server in servers]
        return main(["analyse", *origins, *argv]), origins
    finally:
        for server in servers:
            server.stop()


MIXED = (None, "missing", "challenge", "error")


# --------------------------------------------------------------------------- #
# stdout, stderr and the exit code
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("modes", [(None,), MIXED], ids=["one", "mixed"])
def test_the_summary_and_exit_code_are_unchanged(
    modes: tuple[str | None, ...], kept: list[RunResult], capsys: pytest.CaptureFixture[str]
) -> None:
    code, _ = run_cli([], *modes)
    captured = capsys.readouterr()
    (result,) = kept
    assert captured.out == summary_of(result)
    assert own(captured.err) == ""
    assert code == previous_exit(result)
    assert code == (EXIT_OK if modes == (None,) else EXIT_INCOMPLETE)


def test_discovery_lines_are_unchanged(kept: list[RunResult], capsys: pytest.CaptureFixture[str]) -> None:
    code, _ = run_cli(["--discover"], "discovery")
    captured = capsys.readouterr()
    (result,) = kept
    assert len(result.analyses) == 2, "the confident discovered host was analysed too"
    assert "discovered:" in captured.out
    assert captured.out == summary_of(result)
    assert code == previous_exit(result)


# --------------------------------------------------------------------------- #
# The report, byte for byte
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("compact", [False, True], ids=["indented", "compact"])
@pytest.mark.parametrize("modes", [(None,), MIXED], ids=["one", "mixed"])
def test_a_report_file_is_byte_identical(
    modes: tuple[str | None, ...],
    compact: bool,
    kept: list[RunResult],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    destination = tmp_path / "out" / "report.json"
    code, _ = run_cli(["--output", str(destination), *(["--compact"] if compact else [])], *modes)
    captured = capsys.readouterr()
    (result,) = kept
    written = destination.read_bytes()
    assert written == report_of(result, written, indent=None if compact else 2)
    assert captured.out == summary_of(result)
    assert own(captured.err) == f"report written to {destination}\n"
    assert code == previous_exit(result)
    assert [p.name for p in destination.parent.iterdir()] == ["report.json"], "no partial file left"


@pytest.mark.parametrize("compact", [False, True], ids=["indented", "compact"])
def test_a_report_on_stdout_is_byte_identical_and_the_summary_goes_to_stderr(
    compact: bool, kept: list[RunResult], capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    code, _ = run_cli(["--output", "-", *(["--compact"] if compact else [])], *MIXED)
    captured = capsysbinary.readouterr()
    (result,) = kept
    assert captured.out.endswith(b"\n")
    written = captured.out[:-1]
    assert written == report_of(result, written, indent=None if compact else 2)
    assert own(captured.err.decode("utf-8")) == summary_of(result)
    assert code == previous_exit(result) == EXIT_INCOMPLETE


def test_a_discovery_report_is_byte_identical(kept: list[RunResult], tmp_path: Path) -> None:
    destination = tmp_path / "report.json"
    run_cli(["--discover", "--output", str(destination)], "discovery")
    (result,) = kept
    written = destination.read_bytes()
    assert written == report_of(result, written, indent=2)
    assert json.loads(written)["origins"][0]["discovery"] is not None


# --------------------------------------------------------------------------- #
# A stopped run
# --------------------------------------------------------------------------- #


def test_a_run_stopped_part_way_prints_only_why_and_writes_no_report(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """As before: one line on stderr, nothing on stdout, no report, exit 3,
    even though the first origin was already described when the second failed."""
    original: Callable[..., Any] = AnalyseRun._analyse
    calls = 0

    async def failing_second(
        self: AnalyseRun, resource: RobotsResourceRef, opts: AnalysisOptions
    ) -> OriginAnalysis:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise DomainError("the second origin could not be analysed")
        result: OriginAnalysis = await original(self, resource, opts)
        return result

    monkeypatch.setattr(AnalyseRun, "_analyse", failing_second)
    destination = tmp_path / "report.json"
    code, _ = run_cli(["--output", str(destination)], None, None)
    captured = capsys.readouterr()
    assert code == EXIT_CONFIGURATION
    assert captured.out == ""
    assert own(captured.err) == "the run stopped: the second origin could not be analysed\n"
    assert list(tmp_path.glob("*.json")) == []
    assert not any(p.name.startswith(".partial-") for p in tmp_path.iterdir())


def test_a_spool_failure_is_raised_after_the_run_is_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A full disk while spooling does not leave the run open: the run finishes, then the error surfaces."""
    from robots_intel.infrastructure.reporting.json_report import ReportStream  # noqa: PLC0415

    def full_disk(*_args: object, **_kwargs: object) -> None:
        raise OSError("no space left on device")

    monkeypatch.setattr(ReportStream, "add", full_disk)
    destination = tmp_path / "report.json"
    with pytest.raises(OSError, match="no space left"):
        run_cli(["--output", str(destination)], None, None)
    with contextlib.closing(sqlite3.connect(tmp_path / "cli.db")) as db:
        states = db.execute("SELECT state FROM analysis_runs").fetchall()
    assert states == [("completed",)]
    assert not destination.exists()
    assert not any(p.name.startswith(".partial-") for p in tmp_path.iterdir())
