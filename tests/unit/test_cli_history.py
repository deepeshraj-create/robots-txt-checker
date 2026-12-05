"""Stage 7e: the CLI's history options and lines, without a run (ADR 0019)."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta

from robots_intel.application.use_cases.collect_history import ArchiveReport, HistoryOutcome
from robots_intel.application.use_cases.history_changes import HistoryChanges
from robots_intel.config import Settings
from robots_intel.domain.history.changes import PolicyPeriod
from robots_intel.domain.status import BotVerdict, HistoricalStatus
from robots_intel.interfaces.cli.main import _history_options, _print_history, build_parser
from robots_intel.interfaces.composition import build_container

T0 = datetime(2023, 1, 1, tzinfo=UTC)


def options(*argv: str) -> tuple[bool, bool, bool, int]:
    container = build_container(Settings(environment="ci"))
    chosen = _history_options(build_parser().parse_args(["analyse", "example.com", *argv]), container)
    return chosen.enabled, chosen.wayback, chosen.common_crawl, chosen.max_snapshots


def test_history_is_off_unless_asked_for() -> None:
    enabled, *_ = options()
    assert not enabled


def test_history_flag_uses_the_configured_archives() -> None:
    configured = Settings(environment="ci").history
    assert options("--history") == (
        True,
        configured.wayback,
        configured.common_crawl,
        configured.max_snapshots,
    )


def test_archive_flags_replace_the_configured_choice_and_imply_history() -> None:
    assert options("--archive", "cc")[:3] == (True, False, True)
    assert options("--archive", "wayback", "--archive", "cc")[:3] == (True, True, True)


def test_max_snapshots_is_at_least_one() -> None:
    assert options("--history", "--max-snapshots", "4")[3] == 4
    assert options("--history", "--max-snapshots", "0")[3] == 1


def test_the_history_lines_name_archives_and_the_timeline() -> None:
    outcome = HistoryOutcome(
        HistoricalStatus.SNAPSHOTS_FOUND,
        archives=(
            ArchiveReport("wayback", 2, captures_seen=9, fetch_errors=1),
            ArchiveReport("common_crawl", 0, unavailable_reason="HTTP 504 from the index"),
        ),
    )
    period = PolicyPeriod(
        "gptbot", BotVerdict.FULLY_BLOCKED, T0 + timedelta(days=90), T0 + timedelta(days=200), T0, 2, ()
    )
    changes = HistoryChanges("o1", outcome.status, (), (), (), {"gptbot": (period,)}, unreadable=1)
    stream = io.StringIO()
    _print_history(outcome, changes, stream)
    out = stream.getvalue()
    assert "history: snapshots_found, 0 snapshot(s) kept" in out
    assert "archive wayback: 2 of 9 capture(s) kept, 1 not fetched" in out
    assert "archive common_crawl: HTTP 504 from the index" in out
    assert "timeline: gptbot fully_blocked since 2023-04 (changed between 2023-01-01 and 2023-04-01" in out
    assert "1 version(s) were not a readable robots.txt" in out


def test_nothing_is_printed_when_history_was_not_asked_for() -> None:
    stream = io.StringIO()
    _print_history(HistoryOutcome(HistoricalStatus.NOT_REQUESTED), None, stream)
    _print_history(None, None, stream)
    assert stream.getvalue() == ""
