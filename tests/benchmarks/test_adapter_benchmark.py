"""The §11.1 adapter benchmark's summariser and verdict (Stage 10 P5; AUDIT R-10).

The verdict is the property R-10 asks for: it is derived from measured cost and
value, it never calls a browser justified without measured value for it and
for the HTTP baseline, and it gives no verdict for a browser that did not run.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from benchmarks.adapters import (
    SCENARIOS,
    AdapterSummary,
    ChildRun,
    _requirement_names,
    scrub,
    summarise_adapter,
    verdict,
)
from benchmarks.memory import TreeMemory, TreeRun


def _summary(
    name: str, *, success: int, median: float, statuses: dict[str, dict[str, int]] | None = None
) -> AdapterSummary:
    return AdapterSummary(
        adapter=name,
        launched=True,
        n=13,
        success=success,
        valid=success,
        latency={"primary": {"median_seconds": median, "p95_seconds": median * 2}},
        statuses=statuses or {"valid": {"success": 1}},
        cpu_seconds=1.0,
        fetches_in_run=10,
        cold_starts=[1.0, 2.0, 3.0],
        footprint_bytes=1_000_000,
        footprint_note="x",
    )


HTTP = _summary("http", success=6, median=0.02)


def test_without_value_data_a_browser_is_never_justified() -> None:
    better = _summary("playwright", success=13, median=0.1)
    justified, text = verdict(HTTP, better, value_measured=False)
    assert justified is False
    assert "not justified on this evidence" in text
    assert "was not measured on fixtures" in text


def test_the_statement_cites_the_measured_figures() -> None:
    browser = _summary("playwright", success=6, median=0.1)
    _, text = verdict(HTTP, browser, value_measured=False)
    assert "5.0x HTTP's median latency (100.0 ms vs 20.0 ms)" in text
    assert "6/13 fetches against HTTP's 6/13" in text
    assert "the same outcome per scenario" in text


def test_measured_value_with_no_gain_is_not_justified() -> None:
    same = _summary("playwright", success=6, median=0.1)
    assert verdict(HTTP, same, value_measured=True)[0] is False


def test_measured_value_with_a_gain_can_be_justified() -> None:
    better = _summary("playwright", success=8, median=0.1, statuses={"valid": {"success": 1, "not_found": 1}})
    justified, text = verdict(HTTP, better, value_measured=True)
    assert justified is True
    assert "a different outcome per scenario" in text


def test_a_browser_that_did_not_launch_gets_no_verdict() -> None:
    absent = AdapterSummary(adapter="camoufox", launched=False, launch_error="spawn UNKNOWN")
    justified, text = verdict(HTTP, absent, value_measured=True)
    assert justified is None
    assert "spawn UNKNOWN" in text


def test_a_missing_http_baseline_gives_no_verdict() -> None:
    empty = AdapterSummary(adapter="http", launched=True)
    assert verdict(empty, _summary("playwright", success=6, median=0.1), value_measured=True)[0] is None


def _tree(total: int, rss: int | None) -> TreeRun:
    return TreeRun(
        returncode=0,
        wall_seconds=1.0,
        memory=TreeMemory(
            platform="win32",
            method="test",
            sampling_interval_seconds=0.1,
            total_processes=total,
            tree_peak_rss_bytes=rss,
            tree_peak_rss_status="MEASURED" if rss is not None else "NOT MEASURED",
            tree_peak_rss_reason="r",
            cpu_user_seconds=0.5,
            cpu_kernel_seconds=0.25,
        ),
    )


def _row(scenario: str, status: str, *, warmup: bool = False, http: int | None = 200) -> dict[str, object]:
    return {
        "scenario": scenario,
        "status": status,
        "validity": "valid_robots" if status == "success" else None,
        "warmup": warmup,
        "total_ms": 10.0,
        "http_status": http,
    }


def test_warmup_rows_are_discarded_and_redirected_success_counts() -> None:
    main = ChildRun(
        "m",
        "http",
        cold=False,
        tree=_tree(1, 100),
        result={
            "rows": [
                _row("valid", "success", warmup=True),
                _row("valid", "success"),
                _row("redirect_once", "redirected_success"),
                _row("forbidden_403", "access_denied", http=403),
            ]
        },
    )
    cold = ChildRun(
        "c",
        "http",
        cold=True,
        tree=_tree(1, 50),
        result={"rows": [_row("valid", "success")], "cold_start_seconds": 2.5},
    )
    summary = summarise_adapter("http", main, [cold])
    assert (summary.n, summary.success, summary.valid) == (3, 2, 1)
    assert summary.fetches_in_run == 4
    assert summary.cpu_ms_per_fetch == pytest.approx(750 / 4)
    assert summary.cold_starts == [2.5]
    assert summary.tree_peak_rss_bytes == 100
    assert summary.statuses["forbidden_403"] == {"access_denied": 1}


def test_an_adapter_that_never_got_an_answer_did_not_launch() -> None:
    row = {
        "scenario": "valid",
        "status": "adapter_unavailable",
        "http_status": None,
        "error_class": "AdapterUnavailableError",
        "error_detail": "Adapter 'camoufox' is unavailable: Error: BrowserType.launch: spawn UNKNOWN",
    }
    cold = ChildRun(
        "c",
        "camoufox",
        cold=True,
        tree=_tree(1, None),
        result={"rows": [row], "availability": {"installed": True}},
    )
    summary = summarise_adapter("camoufox", None, [cold])
    assert not summary.launched
    assert summary.launch_error == row["error_detail"]
    assert summary.availability == {"installed": True}
    assert summary.n == 0


def test_the_dataset_is_the_13_a6_scenarios() -> None:
    assert len(SCENARIOS) == 13
    assert len({name for name, _ in SCENARIOS}) == 13


def test_extras_are_read_from_either_quote_style() -> None:
    class Dist:
        requires = ("a>=1", "b; extra == 'x'", 'c; extra == "x"', "d; extra == 'y'")

    assert _requirement_names(Dist(), None) == ["a"]  # type: ignore[arg-type]
    assert _requirement_names(Dist(), "x") == ["b", "c"]  # type: ignore[arg-type]


def test_the_home_directory_is_scrubbed() -> None:
    home = str(Path.home())
    assert home not in scrub(f"launching {home}\\AppData\\x.exe")
    assert "%USERPROFILE%" in scrub(f"{home}/x")
