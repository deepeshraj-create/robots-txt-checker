"""The command line, run in process, against the fixture server.

``main(argv)`` returns its exit code instead of calling ``sys.exit``, so these
tests drive the real command — argument parsing, configuration, container,
adapter, database, report writing — without a subprocess. What they check is
what a script wrapping this tool would depend on: the exit code, the report
file, and the fact that only one URL was requested.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from robots_intel.config import DatabaseSettings, Settings
from robots_intel.infrastructure.persistence.engine import create_engine
from robots_intel.infrastructure.persistence.tables import Base
from robots_intel.interfaces.cli.main import (
    EXIT_CONFIGURATION,
    EXIT_INCOMPLETE,
    EXIT_NO_INPUT,
    EXIT_OK,
    EXTRA_ADAPTERS,
    build_parser,
    main,
)
from tests.conftest import EXTRA_RUNG_SWITCHES
from tests.fixtures.server import FixtureServer


@pytest.fixture(autouse=True)
def cli_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, http_only_environment: None) -> None:
    """Configure the CLI the way an operator would: through the environment.

    ``config.py`` is the only module that reads it, so this is the honest way
    to drive the command. ``allow_private_addresses`` is what lets the SSRF
    guard reach a loopback fixture server, and it is refused outside a test
    environment.
    """
    monkeypatch.setenv("ROBOTS_INTEL__ENVIRONMENT", "ci")
    monkeypatch.setenv(
        "ROBOTS_INTEL__DATABASE__URL",
        f"sqlite+aiosqlite:///{(tmp_path / 'cli.db').as_posix()}",
    )
    monkeypatch.setenv("ROBOTS_INTEL__RETRIEVAL__ALLOW_PRIVATE_ADDRESSES", "true")
    monkeypatch.setenv("ROBOTS_INTEL__RETRIEVAL__REQUESTS_PER_SECOND_PER_HOST", "10")
    monkeypatch.setenv("ROBOTS_INTEL__RETRIEVAL__TIMEOUT_SECONDS", "5")


@pytest.fixture
def migrated_database(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The CLI needs tables. Created from the models, as the test engine is."""
    path = tmp_path / "cli.db"

    async def create() -> None:
        engine = create_engine(DatabaseSettings(url=f"sqlite+aiosqlite:///{path.as_posix()}"))
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        await engine.dispose()

    asyncio.run(create())
    return path


def server_in(mode: str | None = None) -> Iterator[FixtureServer]:
    with FixtureServer(root_mode=mode) as running:
        yield running


# --------------------------------------------------------------------------- #
# The parser itself
# --------------------------------------------------------------------------- #


def test_a_command_is_required() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args([])


def test_the_help_text_says_only_robots_txt_is_requested() -> None:
    """A tool whose scope is its main claim should say so in --help."""
    text = build_parser().format_help()
    assert "/robots.txt" in text
    assert "never any other page" in text


def test_the_exit_codes_are_documented_in_the_epilog() -> None:
    assert "Exit codes" in build_parser().format_help()


# --------------------------------------------------------------------------- #
# analyse
# --------------------------------------------------------------------------- #


def test_analysing_one_origin_exits_zero_and_requests_one_url(
    migrated_database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for server in server_in():
        code = main(["analyse", server.origin])
        assert code == EXIT_OK
        assert server.log.paths == ("/robots.txt",)
        assert server.log.bait_hits() == ()
    out = capsys.readouterr().out
    assert "rules_apply" in out
    assert "1 of 1 origin(s) had their rules read" in out


def test_a_report_file_is_written_and_is_valid_json(migrated_database: Path, tmp_path: Path) -> None:
    destination = tmp_path / "reports" / "run.json"
    for server in server_in():
        assert main(["analyse", server.origin, "--output", str(destination)]) == EXIT_OK

    document = json.loads(destination.read_text(encoding="utf-8"))
    assert document["run"]["origin_count"] == 1
    origin = document["origins"][0]
    assert origin["robots_url"].endswith("/robots.txt")
    assert origin["policy_status"] == "rules_apply"
    assert origin["analysis"]["sitemaps"][0]["fetched"] is False


def test_the_report_on_stdout_is_json_and_nothing_else(
    migrated_database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--output -`` has to be pipeable into jq, so the human summary moves to
    stderr. A tool that mixed the two would be unusable in a script."""
    for server in server_in():
        assert main(["analyse", server.origin, "--output", "-"]) == EXIT_OK
    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert document["origins"][0]["robots_url"].endswith("/robots.txt")
    assert "had their rules read" in captured.err
    # json.loads above already refuses a second document; this refuses anything
    # printed in front of the first one, which is how the log line got in.
    assert captured.out.startswith("{")


def test_the_compact_report_is_smaller_and_identical(migrated_database: Path, tmp_path: Path) -> None:
    pretty = tmp_path / "pretty.json"
    compact = tmp_path / "compact.json"
    for server in server_in():
        assert main(["analyse", server.origin, "--output", str(pretty)]) == EXIT_OK
        assert main(["analyse", server.origin, "--output", str(compact), "--compact"]) == EXIT_OK

    assert compact.stat().st_size < pretty.stat().st_size
    first = json.loads(pretty.read_text(encoding="utf-8"))
    second = json.loads(compact.read_text(encoding="utf-8"))
    assert first["origins"][0]["analysis"] == second["origins"][0]["analysis"]


def test_agents_and_paths_are_matched_not_requested(migrated_database: Path, tmp_path: Path) -> None:
    """``--path`` is arithmetic on the rules. The one assertion that matters is
    that the request log still shows a single robots.txt."""
    destination = tmp_path / "run.json"
    for server in server_in():
        code = main(
            [
                "analyse",
                server.origin,
                "--agent",
                "Googlebot",
                "--agent",
                "*",
                "--path",
                "/admin",
                "--path",
                "/admin/public",
                "--output",
                str(destination),
            ]
        )
        assert code == EXIT_OK
        assert server.log.paths == ("/robots.txt",)

    bots = json.loads(destination.read_text(encoding="utf-8"))["origins"][0]["bots"]
    assert [bot["token"] for bot in bots] == ["Googlebot", "*"]
    for bot in bots:
        assert bot["blocked_paths"] == ["/admin"]
        assert bot["allowed_paths"] == ["/admin/public"]


def test_a_parser_profile_can_be_chosen(migrated_database: Path, tmp_path: Path) -> None:
    destination = tmp_path / "run.json"
    for server in server_in():
        assert (
            main(["analyse", server.origin, "--profile", "google", "--output", str(destination)]) == EXIT_OK
        )
    bots = json.loads(destination.read_text(encoding="utf-8"))["origins"][0]["bots"]
    assert bots[0]["profile_used"] == "google"


def test_inputs_are_read_from_a_file(migrated_database: Path, tmp_path: Path) -> None:
    for server in server_in():
        listing = tmp_path / "origins.txt"
        listing.write_text(
            f"# origins to analyse\n\n{server.origin}\n{server.origin}/products\n",
            encoding="utf-8",
        )
        assert main(["analyse", "--input", str(listing)]) == EXIT_OK
        assert server.log.paths == ("/robots.txt",)


def test_a_missing_input_file_is_reported_not_traced(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["analyse", "--input", str(tmp_path / "nope.txt")])
    assert code == EXIT_NO_INPUT
    assert "could not read" in capsys.readouterr().err


def test_no_usable_input_exits_two_and_says_why(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["analyse", "not a url at all", "Domain"])
    assert code == EXIT_NO_INPUT
    error = capsys.readouterr().err
    assert "no usable input" in error
    assert "row 1" in error
    assert "looks like a label" in error


# --------------------------------------------------------------------------- #
# The exit code is the honest answer
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("mode", ["challenge", "forbidden", "error", "soft404", "missing"])
def test_an_origin_whose_rules_were_not_read_exits_one(
    migrated_database: Path, mode: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Zero would tell a script "I have the policy" when the tool does not.

    A 404 is included on purpose: the effective policy is ``full_allow``, and
    the rules still were not read.
    """
    for server in server_in(mode):
        assert main(["analyse", server.origin]) == EXIT_INCOMPLETE
        assert server.log.bait_hits() == ()
    assert "no verdict here is permission to crawl" in capsys.readouterr().out


def test_a_successful_and_a_failed_origin_in_one_run_exits_one(
    migrated_database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for good in server_in():
        for bad in server_in("challenge"):
            assert main(["analyse", good.origin, bad.origin]) == EXIT_INCOMPLETE
    assert "1 of 2 origin(s) had their rules read" in capsys.readouterr().out


def test_a_refused_configuration_exits_three(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A browser-imitating User-Agent is refused at startup (ADR 0003), and the
    command says so rather than crashing."""
    monkeypatch.setenv(
        "ROBOTS_INTEL__RETRIEVAL__USER_AGENT",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    )
    assert main(["analyse", "https://example.com"]) == EXIT_CONFIGURATION
    assert "the configuration was refused" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# version
# --------------------------------------------------------------------------- #


def test_version_prints_the_version_and_the_user_agent(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The User-Agent is printed because it is what origins will see, and an
    operator should be able to check it without reading the configuration."""
    assert main(["version"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "robots-intel" in out
    assert "user-agent:" in out


# --------------------------------------------------------------------------- #
# The ladder, from the command line
# --------------------------------------------------------------------------- #


def test_all_four_rungs_are_on_by_default_and_the_first_answer_ends_the_walk(
    migrated_database: Path,
    fixture_server: FixtureServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With nothing set and no ``--adapter``, every rung is allowed and only the first is needed.

    Nothing is listed as skipped either: a rung the walk never reached was not passed over.
    """
    for name in EXTRA_RUNG_SWITCHES:
        monkeypatch.delenv(name)
    retrieval = Settings().retrieval
    assert (retrieval.enable_curl_cffi, retrieval.enable_playwright, retrieval.enable_camoufox) == (True,) * 3
    report = tmp_path / "default.json"
    code = main(["analyse", fixture_server.origin, "--output", str(report)])

    assert code == EXIT_OK
    payload = json.loads(report.read_text(encoding="utf-8"))
    ladder = payload["origins"][0]["ladder"]
    assert [attempt["adapter"] for attempt in ladder["attempts"]] == ["http"]
    assert ladder["escalated"] is False
    assert ladder["skipped"] == []


def test_an_extra_rung_is_enabled_for_one_run_by_a_flag(
    migrated_database: Path, fixture_server: FixtureServer, tmp_path: Path
) -> None:
    """``--adapter curl_cffi`` chooses the rung without touching the environment.

    It does not get *used* here — the first rung succeeds, and the ladder stops
    on a success — which is the point: enabling a rung is not the same as
    escalating to it.
    """
    pytest.importorskip("curl_cffi", reason="the 'curl' extra is not installed")
    report = tmp_path / "curl.json"
    code = main(["analyse", fixture_server.origin, "--adapter", "curl_cffi", "--output", str(report)])

    assert code == EXIT_OK
    payload = json.loads(report.read_text(encoding="utf-8"))
    ladder = payload["origins"][0]["ladder"]
    assert [attempt["adapter"] for attempt in ladder["attempts"]] == ["http"]
    assert ladder["stop_reason"] == "the attempt produced a conclusive result"
    assert fixture_server.log.paths == ("/robots.txt",)


def test_a_challenge_stops_the_ladder_and_the_report_says_so(migrated_database: Path, tmp_path: Path) -> None:
    """The end-to-end form of CF-31.

    Three rungs are enabled and the origin answers the first with a challenge.
    One request is made in total, the report names the refusal as the reason the
    walk ended, and no bait page is touched.
    """
    pytest.importorskip("curl_cffi", reason="the 'curl' extra is not installed")
    report = tmp_path / "challenge.json"
    for server in server_in("challenge"):
        code = main(
            [
                "analyse",
                server.origin,
                "--adapter",
                "curl_cffi",
                "--adapter",
                "playwright",
                "--output",
                str(report),
            ]
        )

        assert code == EXIT_INCOMPLETE
        payload = json.loads(report.read_text(encoding="utf-8"))
        origin = payload["origins"][0]
        assert origin["retrieval_status"] == "challenge_detected"
        assert origin["policy_status"] == "unknown"
        assert origin["ladder"]["escalated"] is False
        assert origin["ladder"]["stop_reason"] == ("the origin refused, and a refusal is not escalated past")
        assert [attempt["adapter"] for attempt in origin["ladder"]["attempts"]] == ["http"]
        assert server.log.paths == ("/robots.txt",)
        assert server.log.bait_hits() == ()


def test_the_adapters_command_reports_what_is_usable(capsys: pytest.CaptureFixture[str]) -> None:
    """A diagnostic, and the one place a browser is launched to answer honestly."""
    code = main(["adapters"])
    captured = capsys.readouterr()

    assert code == EXIT_OK
    assert "http: usable" in captured.out


def test_the_adapters_command_reports_every_rung_including_the_disabled_ones(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The question it answers is "would this work if I turned it on".

    The extra rungs are off in this test's environment, and a command that
    printed only the enabled ones would print one line about HTTP — so
    "Camoufox is not installed" would be indistinguishable from "Camoufox was
    never asked".
    """
    assert main(["adapters"]) == EXIT_OK
    out = capsys.readouterr().out

    for name in EXTRA_ADAPTERS:
        assert f"{name}: " in out, name
        assert f"pass --adapter {name} to use it for one run" in out, name


def test_the_adapter_flag_only_accepts_the_rungs_that_exist() -> None:
    """argparse refuses an unknown name, rather than silently enabling nothing."""
    with pytest.raises(SystemExit):
        build_parser().parse_args(["analyse", "https://example.test", "--adapter", "selenium"])


@pytest.mark.browser
def test_cf_23_the_adapters_selftest_runs_on_loopback_only(capsys: pytest.CaptureFixture[str]) -> None:
    """``robots-intel adapters --selftest`` prints a category per probe page."""
    assert main(["adapters", "--selftest"]) == EXIT_OK
    out = capsys.readouterr().out
    if (
        "playwright: usable" not in out
        or "WILL NOT LAUNCH" in out.split("playwright:")[1].split("camoufox:")[0]
    ):
        pytest.skip("Chromium is not launchable here")
    assert "selftest: ok" in out
    assert "probe-js-error: javascript_execution_issue" in out
    assert "requests outside the probe site" not in out


# --------------------------------------------------------------------------- #
# discovery (Stage 7a)
# --------------------------------------------------------------------------- #


def test_discover_records_hosts_and_analyses_the_confident_one(
    migrated_database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for server in server_in("discovery"):
        code = main(["analyse", server.origin, "--discover"])
        assert code == EXIT_OK
        assert server.log.paths == ("/robots.txt", "/robots.txt")
        port = server.port
    out = capsys.readouterr().out
    assert "discovered: localhost (host_directive, 0.50)" in out
    assert f"analysing too: http://localhost:{port}" in out
    assert f"not analysed: http://127.0.0.2:{port}" in out
    assert "candidate, not fetched:" in out
    assert "2 of 2 origin(s) had their rules read" in out


def test_without_discover_the_evidence_is_not_used(
    migrated_database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for server in server_in("discovery"):
        assert main(["analyse", server.origin]) == EXIT_OK
        assert server.log.paths == ("/robots.txt",)
    assert "discovered:" not in capsys.readouterr().out


def test_a_variant_flag_turns_discovery_on_for_that_variant_only(migrated_database: Path) -> None:
    """A port variant of a loopback fixture is port 80, which may refuse: the exit
    code still reflects only the origin that was asked for."""
    for server in server_in():
        assert main(["analyse", server.origin, "--variant", "port"]) == EXIT_OK
        assert server.log.paths == ("/robots.txt",)


def test_an_unknown_variant_is_refused_by_the_parser() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["analyse", "example.com", "--variant", "subdomains"])


def test_a_source_flag_asks_that_source_and_says_why_an_ip_was_not_asked(
    migrated_database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Stage 7b. The fixture is 127.0.0.1, so crt.sh is never contacted; the CLI says so."""
    for server in server_in("discovery"):
        assert main(["analyse", server.origin, "--source", "ct"]) == EXIT_OK
        assert server.log.paths == ("/robots.txt", "/robots.txt")
    out = capsys.readouterr().out
    assert "source certificate_transparency: 127.0.0.1 is not a domain name" in out
    assert "common_crawl_index" not in out


def test_an_unknown_source_is_refused_by_the_parser() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["analyse", "example.com", "--source", "dns-bruteforce"])


# --------------------------------------------------------------------------- #
# history (Stage 7e)
# --------------------------------------------------------------------------- #


def test_history_flag_says_why_a_loopback_origin_was_not_sent_to_an_archive(
    migrated_database: Path, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """The fixture is 127.0.0.1, so no archive is contacted; the CLI and the report say why."""
    report = tmp_path / "report.json"
    for server in server_in():
        assert main(["analyse", server.origin, "--history", "--output", str(report)]) == EXIT_OK
        assert server.log.paths == ("/robots.txt",)
    out = capsys.readouterr().out
    assert "history: not_requested, 0 snapshot(s) kept" in out
    assert "archive wayback: not asked: 127.0.0.1 is an IP address" in out
    (origin,) = json.loads(report.read_text(encoding="utf-8"))["origins"]
    assert origin["history"]["status"] == "not_requested"
    assert origin["history"]["snapshots"] == []


def test_an_archive_flag_asks_only_that_archive(
    migrated_database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for server in server_in():
        assert main(["analyse", server.origin, "--archive", "cc"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "archive common_crawl: not asked" in out
    assert "archive wayback" not in out


def test_without_history_no_history_line_is_printed(
    migrated_database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for server in server_in():
        assert main(["analyse", server.origin]) == EXIT_OK
    assert "history:" not in capsys.readouterr().out


def test_an_unknown_archive_is_refused_by_the_parser() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["analyse", "example.com", "--archive", "google-cache"])
