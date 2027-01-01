"""The Master Agent, wired: CF-45, CF-43, R-11 and R-12 in ``docs/AUDIT.md``.

CF-45: the diagnosis runs after the ladder for every origin, and the active
probe runs only after a status that means no HTTP answer arrived. The skip is
recorded with its reason either way.
CF-43: a diagnosis report is recomputed from stored attempts on demand, and
once the run's rows are deleted there is nothing to report.
R-11: results are stored in a SQL database, not in files beside the code.
R-12: nothing a run writes lands in the source tree.
"""

from __future__ import annotations

import socket
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.probe import DnsResult, ProbeRequest, ProbeResult, TcpResult
from robots_intel.application.ports.retrieval import AdapterExecution, TimingBreakdown
from robots_intel.application.use_cases.diagnose_retrieval import DiagnoseRetrieval, DiagnosisOptions
from robots_intel.config import DatabaseSettings, Settings
from robots_intel.domain.origins.models import RobotsResourceRef
from robots_intel.domain.status import AdapterName, RetrievalStatus, RootCause
from robots_intel.infrastructure.persistence.unit_of_work import SqlUnitOfWork
from robots_intel.infrastructure.reporting.json_report import build_report
from robots_intel.interfaces.composition import Container
from tests.conftest import FakeClock
from tests.fixtures.server import FixtureServer

ROOT = Path(__file__).resolve().parents[2]
AT = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


class RecordingProbe:
    """A probe that records what it was asked and reaches TCP."""

    def __init__(self) -> None:
        self.requests: list[ProbeRequest] = []

    async def probe(self, request: ProbeRequest) -> ProbeResult:
        self.requests.append(request)
        return ProbeResult(
            host=request.host,
            port=request.port,
            dns=DnsResult(resolved=True, addresses=("8.8.8.8",)),
            tcp=TcpResult(connected=True, address="8.8.8.8", port=request.port),
        )


def resource() -> RobotsResourceRef:
    return plan_origins(["https://example.com"]).resources[0]


def attempt(status: RetrievalStatus, http_status: int | None, error: str | None = None) -> AdapterExecution:
    return AdapterExecution(
        adapter=AdapterName.HTTP,
        adapter_version="1.0.0",
        profile="httpx-default",
        requested_url="https://example.com/robots.txt",
        final_url="https://example.com/robots.txt",
        started_at=AT,
        finished_at=AT,
        status=status,
        http_status=http_status,
        headers=(),
        redirect_chain=(),
        resolved_ips=(),
        timing=TimingBreakdown(),
        tls=None,
        body=None,
        validation=None,
        error_class=error,
    )


NO_ANSWER = [
    (RetrievalStatus.TIMEOUT, "ReadTimeout"),
    (RetrievalStatus.DNS_FAILURE, "getaddrinfo failed"),
    (RetrievalStatus.TLS_FAILURE, "certificate verify failed"),
    (RetrievalStatus.CONNECTION_FAILURE, "connection refused"),
]
ANSWERED = [
    (RetrievalStatus.ACCESS_DENIED, 403),
    (RetrievalStatus.CHALLENGE_DETECTED, 403),
    (RetrievalStatus.RATE_LIMITED, 429),
    (RetrievalStatus.NOT_FOUND, 404),
    (RetrievalStatus.SERVER_ERROR, 500),
    (RetrievalStatus.SUCCESS, 200),
]


@pytest.mark.parametrize(("status", "error"), NO_ANSWER)
async def test_cf_45_the_probe_runs_after_a_no_answer_status(status: RetrievalStatus, error: str) -> None:
    probe = RecordingProbe()
    result = await DiagnoseRetrieval(clock=FakeClock(), probe=probe)(
        resource(), (attempt(status, None, error),), status=status
    )
    assert result.probe_ran
    assert [(r.host, r.port, r.use_tls) for r in probe.requests] == [("example.com", 443, True)]
    assert "probe" in result.diagnosis.modules_run
    assert "probe" not in dict(result.diagnosis.skipped)


@pytest.mark.parametrize(("status", "http_status"), ANSWERED)
async def test_cf_45_the_probe_never_runs_after_an_answer(status: RetrievalStatus, http_status: int) -> None:
    probe = RecordingProbe()
    result = await DiagnoseRetrieval(clock=FakeClock(), probe=probe)(
        resource(), (attempt(status, http_status),), status=status
    )
    assert probe.requests == []
    assert not result.probe_ran
    assert "uninvited traffic" in dict(result.diagnosis.skipped)["probe"]


async def test_an_interrupted_answer_is_not_described_as_served_or_as_no_answer() -> None:
    """ADR 0036: a 200 whose body was cut off used to read as both at once."""
    cut = attempt(
        RetrievalStatus.CONNECTION_FAILURE,
        200,
        "HTTP 200 arrived, then its body was interrupted: peer closed",
    )
    result = await DiagnoseRetrieval(clock=FakeClock())(resource(), (cut,), status=cut.status)
    diagnosis = result.diagnosis
    codes = {finding.code for finding in diagnosis.findings}
    assert "http_answer_interrupted" in codes
    assert "http_answered" not in codes
    assert not any(code.startswith("network_") for code in codes)
    assert not any("No HTTP answer" in finding.summary for finding in diagnosis.findings)


async def test_cf_45_a_missing_or_disabled_probe_is_recorded_as_skipped() -> None:
    status = RetrievalStatus.TIMEOUT
    unconfigured = await DiagnoseRetrieval(clock=FakeClock())(
        resource(), (attempt(status, None, "ReadTimeout"),), status=status
    )
    assert dict(unconfigured.diagnosis.skipped)["probe"] == "no network probe is configured"

    probe = RecordingProbe()
    disabled = await DiagnoseRetrieval(
        clock=FakeClock(), probe=probe, options=DiagnosisOptions(network_probe=False)
    )(resource(), (attempt(status, None, "ReadTimeout"),), status=status)
    assert probe.requests == []
    assert dict(disabled.diagnosis.skipped)["probe"] == "the network probe is disabled by configuration"


def _closed_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
    return port


async def test_cf_45_a_refused_connection_is_probed_for_real(local_container: Container) -> None:
    """Nothing listens on the port: the ladder gets no answer, so the real probe runs."""
    origin = f"http://127.0.0.1:{_closed_port()}"
    plan = plan_origins([origin])
    options = local_container.analysis_options(agents=("*",), probe_paths=("/",))
    result = await local_container.analyse_run()(plan, options, retain_analyses=True)
    analysis = result.analyses[0]
    assert analysis.retrieval_status is RetrievalStatus.CONNECTION_FAILURE
    assert analysis.diagnosis is not None
    assert analysis.diagnosis.probe_ran
    codes = {f.code for f in analysis.diagnosis.diagnosis.findings}
    assert {"probe_dns_resolved", "probe_tcp_failed"} <= codes
    root = analysis.diagnosis.diagnosis.root_cause
    assert root is not None
    assert root.cause is RootCause.NETWORK_PROBLEM


# --------------------------------------------------------------------------- #
# end to end
# --------------------------------------------------------------------------- #


async def test_cf_45_a_challenge_is_diagnosed_end_to_end_without_leaving_robots_txt(
    local_container: Container,
) -> None:
    with FixtureServer(root_mode="challenge") as server:
        plan = plan_origins([server.origin])
        options = local_container.analysis_options(agents=("*",), probe_paths=("/",))
        result = await local_container.analyse_run()(plan, options, retain_analyses=True)
        paths = server.log.paths
    assert set(paths) == {"/robots.txt"}

    analysis = result.analyses[0]
    assert analysis.retrieval_status is RetrievalStatus.CHALLENGE_DETECTED
    assert analysis.diagnosis is not None
    assert not analysis.diagnosis.probe_ran
    root = analysis.diagnosis.diagnosis.root_cause
    assert root is not None
    assert root.cause is RootCause.CHALLENGE
    plan_out = analysis.diagnosis.plan
    assert plan_out is not None
    assert plan_out.primary_action.value == "stop"

    report = build_report(result, generated_at="2026-12-05T00:00:00+00:00")
    diagnosis = report["origins"][0]["diagnosis"]
    assert diagnosis["root_cause"]["cause"] == "challenge"


async def test_a_success_is_diagnosed_without_a_root_cause(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    plan = plan_origins([fixture_server.origin])
    options = local_container.analysis_options(agents=("*",), probe_paths=("/",))
    result = await local_container.analyse_run()(plan, options, retain_analyses=True)
    analysis = result.analyses[0]
    assert analysis.diagnosis is not None
    assert analysis.diagnosis.diagnosis.root_cause is None
    assert analysis.diagnosis.plan is None
    assert fixture_server.log.paths == ("/robots.txt",)


# --------------------------------------------------------------------------- #
# CF-43, R-11
# --------------------------------------------------------------------------- #


async def test_cf_43_the_report_is_recomputed_from_storage_and_goes_with_the_run(
    local_container: Container,
) -> None:
    with FixtureServer(root_mode="challenge") as server:
        plan = plan_origins([server.origin])
        options = local_container.analysis_options(agents=("*",), probe_paths=("/",))
        result = await local_container.analyse_run()(plan, options, retain_analyses=True)
        requests_during_run = len(server.log.paths)
        (origin_id,) = result.origin_ids.values()

        report = await local_container.report_diagnosis()(origin_id)
        assert len(server.log.paths) == requests_during_run, "a report never makes a request"

    assert report is not None
    root = report.diagnosis.root_cause
    assert root is not None
    assert root.cause is RootCause.CHALLENGE
    assert dict(report.diagnosis.skipped)["probe"].startswith("not re-run")

    async with local_container.engine.begin() as connection:
        await connection.execute(text("DELETE FROM analysis_runs"))
    assert await local_container.report_diagnosis()(origin_id) is None


async def test_cf_43_an_unknown_origin_has_no_report(local_container: Container) -> None:
    assert await local_container.report_diagnosis()("origin_does_not_exist") is None


def test_r_11_results_are_stored_in_a_sql_database(local_container: Container) -> None:
    assert isinstance(local_container.unit_of_work(), SqlUnitOfWork)
    assert local_container.engine.dialect.name in {"sqlite", "postgresql"}


# --------------------------------------------------------------------------- #
# R-12
# --------------------------------------------------------------------------- #


def test_r_12_the_default_database_is_outside_the_source_and_ignored() -> None:
    url = DatabaseSettings().url
    assert "./var/" in url
    ignored = {line.strip() for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()}
    assert {"var/", "data/"} <= ignored


async def test_r_12_a_run_writes_nothing_into_the_source_tree(
    local_settings: Settings, local_container: Container, fixture_server: FixtureServer
) -> None:
    watched = [ROOT / "src", ROOT / "tests", ROOT / "docs"]

    def snapshot() -> set[Path]:
        return {path for folder in watched for path in folder.rglob("*") if "__pycache__" not in path.parts}

    before = snapshot()
    plan = plan_origins([fixture_server.origin])
    options = local_container.analysis_options(agents=("*",), probe_paths=("/",))
    await local_container.analyse_run()(plan, options, retain_analyses=True)
    assert snapshot() == before
    assert ROOT.as_posix() not in local_settings.database.url
