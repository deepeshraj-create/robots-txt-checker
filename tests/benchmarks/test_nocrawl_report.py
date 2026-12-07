"""The §11.3 summariser (Stage 10 P2) and the request-log plugin feeding it.

The summariser must never make a scope failure look like a pass: an
out-of-scope request by the platform, a harness request outside the listed
self-checks, a failed test, or a log with no platform request at all each
fail the gate. Skipped rows stay skipped.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from benchmarks.nocrawl import (
    HARNESS_SELF_CHECKS,
    classify,
    raw_log_path,
    read_lines,
    render_markdown,
    requester,
    summarise,
    write_raw_log,
)
from tests.fixtures import server as server_module
from tests.fixtures.server import BAIT_PATHS, FixtureServer

ROOT = Path(__file__).resolve().parents[2]
PLATFORM_UA = "RobotsIntelTest/1.0 (+https://example.invalid/robots-intelligence-bot)"
SELF_CHECK = next(iter(HARNESS_SELF_CHECKS))


def line(
    nodeid: str,
    *requests: tuple[str, str],
    outcome: str = "passed",
    adapter: str | None = None,
    markers: tuple[str, ...] = ("nocrawl",),
    skip_reason: str | None = None,
) -> dict[str, object]:
    return {
        "nodeid": nodeid,
        "file": nodeid.split("::", 1)[0],
        "adapter": adapter,
        "markers": list(markers),
        "outcome": outcome,
        "skip_reason": skip_reason,
        "servers": [
            {
                "origin": "http://127.0.0.1:1",
                "root_mode": None,
                "root_redirect_to": None,
                "requests": [{"method": "GET", "path": p, "user_agent": ua} for p, ua in requests],
            }
        ]
        if requests
        else [],
    }


GOOD = [
    line("tests/nocrawl/a.py::t1", ("/robots.txt", PLATFORM_UA), adapter="http"),
    line(
        "tests/nocrawl/b.py::t2",
        ("/robots.txt", PLATFORM_UA),
        adapter="playwright",
        markers=("browser", "nocrawl"),
    ),
    line(
        "tests/nocrawl/b.py::t3",
        outcome="skipped",
        adapter="camoufox",
        markers=("browser", "camoufox", "nocrawl"),
        skip_reason="camoufox will not launch here",
    ),
    line(SELF_CHECK, *[(path, "Python-urllib/3.12") for path in BAIT_PATHS]),
]


@pytest.mark.parametrize(
    ("path", "category"),
    [
        ("/robots.txt", "robots"),
        ("/robots.txt?x=1", "robots"),
        ("/challenge/robots.txt", "non_root_robots"),
        ("/sitemap.xml", "sitemap"),
        ("/sitemap_index.xml", "sitemap"),
        ("/assets/app.css", "subresource"),
        ("/favicon.ico", "subresource"),
        ("/static/x.js", "subresource"),
        ("/", "bait"),
        ("/login", "bait"),
        ("/products/42", "bait"),
        ("/robots.txt.bak", "bait"),
    ],
)
def test_only_the_root_robots_txt_is_permitted(path: str, category: str) -> None:
    assert classify(path) == category


def test_every_fixture_bait_path_is_out_of_scope() -> None:
    assert all(classify(path) != "robots" for path in BAIT_PATHS)


def test_only_urllib_is_the_harness() -> None:
    assert requester("Python-urllib/3.12") == "harness"
    assert requester(PLATFORM_UA) == "platform"
    assert requester("") == "platform"
    assert requester("Mozilla/5.0 HeadlessChrome") == "platform"


def test_a_clean_log_passes_with_skips_shown_as_skipped() -> None:
    summary = summarise(GOOD)
    assert summary.passed, summary.checks
    assert summary.outcomes == {"passed": 3, "skipped": 1}
    camoufox = next(row for row in summary.rows if row.adapter == "camoufox")
    assert (camoufox.passed, camoufox.skipped) == (0, 1)
    assert camoufox.skip_reasons == {"camoufox will not launch here"}
    assert summary.platform_by_category == {"robots": 2}
    assert len(summary.harness_by_test[SELF_CHECK]) == len(BAIT_PATHS)


@pytest.mark.parametrize("path", ["/", "/sitemap.xml", "/assets/app.css", "/challenge/robots.txt"])
def test_any_platform_request_outside_root_robots_txt_fails(path: str) -> None:
    summary = summarise([*GOOD, line("tests/nocrawl/c.py::bad", (path, PLATFORM_UA))])
    assert not summary.passed
    assert not summary.checks["platform_requested_only_root_robots_txt"]
    assert summary.out_of_scope[0]["path"] == path


def test_a_request_without_a_user_agent_counts_against_the_platform() -> None:
    summary = summarise([*GOOD, line("tests/nocrawl/c.py::bad", ("/login", ""))])
    assert not summary.checks["zero_bait_hits"]


def test_harness_requests_outside_the_listed_self_checks_fail() -> None:
    summary = summarise([*GOOD, line("tests/nocrawl/c.py::sneaky", ("/login", "Python-urllib/3.12"))])
    assert not summary.checks["harness_requests_only_from_listed_self_checks"]


def test_a_failed_test_fails_the_gate() -> None:
    summary = summarise(
        [*GOOD, line("tests/nocrawl/c.py::f", ("/robots.txt", PLATFORM_UA), outcome="failed")]
    )
    assert not summary.checks["no_test_failed"]


def test_a_log_with_no_platform_request_proves_nothing() -> None:
    summary = summarise([line(SELF_CHECK, ("/", "Python-urllib/3.12"))])
    assert not summary.checks["the_platform_was_observed_making_requests"]
    assert not summary.checks["a_browser_adapter_was_observed"]


def test_a_test_in_both_jobs_counts_once_with_its_worst_outcome() -> None:
    node = "tests/nocrawl/a.py::t1"
    summary = summarise([*GOOD, line(node, ("/robots.txt", PLATFORM_UA), outcome="failed", adapter="http")])
    assert summary.tests == len(GOOD)
    assert not summary.checks["no_test_failed"]


def test_the_report_states_the_gate_and_every_failure() -> None:
    summary = summarise([*GOOD, line("tests/nocrawl/c.py::bad", ("/login", PLATFORM_UA))])
    text = render_markdown(
        summary,
        metadata={"commit": "abc", "host": {"os": "test"}, "python": {"version": "3.12"}},
        jobs=[{"name": "nocrawl", "command": "pytest -m nocrawl", "exit_code": 0}],
        evidence="var/bench/x",
    )
    assert "**Gate: FAILED**" in text
    assert "`tests/nocrawl/c.py::bad`: GET `/login` (bait)" in text
    assert "NOT EXECUTED" in text
    assert "reason: camoufox will not launch here" in text
    assert f"`{SELF_CHECK}` (listed self-check)" in text


def test_the_server_hook_list_is_empty_unless_the_plugin_is_loaded() -> None:
    assert server_module.SERVER_STARTED_HOOKS == []


def test_history_survives_clear() -> None:
    with FixtureServer() as server:
        server.log.record("GET", "/robots.txt")
        server.log.record("GET", "/login")
        server.log.clear()
        assert server.log.paths == ()
        assert [record.path for record in server.log.history] == ["/robots.txt", "/login"]


def test_the_plugin_writes_one_line_per_test_with_every_request(tmp_path: Path) -> None:
    """Runs pytest on a tiny generated test file, with the plugin loaded by name."""
    test_file = tmp_path / "test_generated.py"
    test_file.write_text(
        "import urllib.request\n"
        "import pytest\n"
        "from tests.fixtures.server import FixtureServer\n"
        "\n"
        "def test_clears_its_log():\n"
        "    with FixtureServer() as server:\n"
        "        urllib.request.urlopen(server.url('/robots.txt'), timeout=5).close()\n"
        "        urllib.request.urlopen(server.url('/login'), timeout=5).close()\n"
        "        server.log.clear()\n"
        "\n"
        "@pytest.mark.parametrize('name', ['http'])\n"
        "def test_skipped(name):\n"
        "    pytest.skip('not here\\n  - C:/Users/someone/profile')\n",
        encoding="utf-8",
    )
    log = tmp_path / "requests.jsonl"
    completed = subprocess.run(  # noqa: S603 - fixed argv, built here
        [
            sys.executable,
            "-m",
            "pytest",
            str(test_file),
            "-p",
            "tests.fixtures.request_log",
            "--request-log",
            str(log),
            "-q",
            "-p",
            "no:cacheprovider",
            "--rootdir",
            str(ROOT),
            "-c",
            str(ROOT / "pyproject.toml"),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    lines = read_lines([log])
    assert [entry["outcome"] for entry in lines] == ["passed", "skipped"]
    servers = lines[0]["servers"]
    assert isinstance(servers, list)
    assert [request["path"] for request in servers[0]["requests"]] == ["/robots.txt", "/login"]
    assert lines[1]["adapter"] == "http"
    assert lines[1]["skip_reason"] == "Skipped: not here"
    assert str(lines[0]["nodeid"]).endswith("test_clears_its_log")


def test_the_raw_log_is_published_beside_the_report_tagged_by_job(tmp_path: Path) -> None:
    first = tmp_path / "a.jsonl"
    second = tmp_path / "b.jsonl"
    first.write_text(json.dumps(GOOD[0]) + "\n", encoding="utf-8")
    second.write_text(json.dumps(GOOD[1]) + "\n" + json.dumps(GOOD[2]) + "\n", encoding="utf-8")
    report = tmp_path / "reports" / "NO_CRAWL_VALIDATION.md"
    path = raw_log_path(report)
    assert path.name == "NO_CRAWL_VALIDATION.requests.jsonl"
    path.parent.mkdir()
    count = write_raw_log(
        path,
        [
            {"name": "nocrawl", "log": first},
            {"name": "nocrawl-browser", "log": second},
            {"name": "missing", "log": tmp_path / "absent.jsonl"},
        ],
    )
    assert count == 3
    assert [entry["job"] for entry in read_lines([path])] == ["nocrawl", "nocrawl-browser", "nocrawl-browser"]
