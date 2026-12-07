"""The §11.4 performance benchmark's datasets, invariants and verdicts (Stage 10 P6).

A verdict is MET only from three measured runs that each meet it. Fewer runs,
a missing time or a multi-process tree is NOT MEASURED, never MET.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections import Counter
from pathlib import Path

import pytest

from benchmarks.fleet import FleetRequest
from benchmarks.memory import TreeMemory, TreeRun
from benchmarks.performance import (
    ORIGINS,
    RunResult,
    _run_public,
    concurrency,
    jobs_check,
    mix_specs,
    peak_overlap,
    rerender,
    t1,
    t2,
    t6,
)


def test_mix_a_is_all_valid_with_the_approved_size_bands() -> None:
    specs = mix_specs("A")
    assert len(specs) == ORIGINS
    assert {s.mode for s in specs} == {"valid"}
    small = sum(1 for s in specs if s.size < 2048)
    medium = sum(1 for s in specs if 2048 <= s.size < 32 * 1024)
    large = sum(1 for s in specs if 32 * 1024 <= s.size < 256 * 1024)
    assert (small, medium, large) == (600, 300, 100)


def test_mix_b_has_the_approved_proportions() -> None:
    assert Counter(s.mode for s in mix_specs("B")) == {
        "valid": 850,
        "missing": 50,
        "forbidden": 50,
        "server_error": 30,
        "slow": 20,
    }


def test_the_datasets_are_fixed_by_the_seed() -> None:
    assert mix_specs("A") == mix_specs("A")
    assert mix_specs("A") != mix_specs("A", seed=1)
    with pytest.raises(ValueError, match="unknown mix"):
        mix_specs("C")


@pytest.mark.parametrize(
    ("intervals", "peak"),
    [
        ([], 0),
        ([(0.0, 1.0)], 1),
        ([(0.0, 1.0), (1.0, 2.0)], 1),
        ([(0.0, 2.0), (1.0, 3.0), (1.5, 1.6)], 3),
    ],
)
def test_peak_overlap(intervals: list[tuple[float, float]], peak: int) -> None:
    assert peak_overlap(intervals) == peak


def _request(address: str, at: float, done: float | None, path: str = "/robots.txt") -> FleetRequest:
    return FleetRequest(address, 9000, "GET", path, at, done)


def test_concurrency_reads_the_fleet_log() -> None:
    result = concurrency(
        [
            _request("127.0.1.1", 0.0, 1.0),
            _request("127.0.1.1", 2.0, 2.5),
            _request("127.0.1.2", 0.5, 1.5),
            _request("127.0.1.3", 0.6, None),
        ]
    )
    assert result["peak_in_flight"] == 3
    assert result["max_in_flight_per_host"] == 1
    assert result["max_requests_per_host"] == 2
    assert result["min_spacing_seconds_same_host"] == 2.0
    assert result["unfinished"] == 1


def _tree(processes: int, peak: int | None) -> TreeRun:
    return TreeRun(
        0,
        1.0,
        TreeMemory(
            platform="win32",
            method="test",
            sampling_interval_seconds=0.1,
            total_processes=processes,
            tree_peak_rss_bytes=peak,
            tree_peak_rss_status="MEASURED" if peak is not None else "NOT MEASURED",
            tree_peak_rss_reason="r",
        ),
    )


def _run(index: int, wall: float | None, *, processes: int = 1, peak: int | None = 200_000_000) -> RunResult:
    return RunResult("queued", "A", index, _tree(processes, peak), wall, "completed")


def test_t1_needs_three_runs_each_under_five_minutes() -> None:
    assert t1([_run(i, 100.0) for i in range(3)])[0] == "MET"
    assert t1([_run(0, 100.0), _run(1, 100.0), _run(2, 300.0)])[0] == "NOT MET"
    assert t1([_run(0, 100.0), _run(1, 100.0)])[0] == "NOT MEASURED"
    assert t1([_run(0, 100.0), _run(1, 100.0), _run(2, None)])[0] == "NOT MEASURED"


def test_t2_is_measured_only_for_a_one_process_tree() -> None:
    assert t2([_run(i, 1.0) for i in range(3)])[0] == "MET"
    assert t2([_run(0, 1.0), _run(1, 1.0), _run(2, 1.0, peak=500_000_000)])[0] == "NOT MET"
    assert t2([_run(0, 1.0), _run(1, 1.0), _run(2, 1.0, processes=2)])[0] == "NOT MEASURED"
    assert t2([_run(0, 1.0), _run(1, 1.0), _run(2, 1.0, peak=None)])[0] == "NOT MEASURED"


def test_t2_judges_every_run_of_both_paths() -> None:
    queued = [_run(i, 1.0) for i in range(3)]
    synchronous = RunResult("synchronous", "A", 0, _tree(1, 761_950_208), 1.0, "completed")
    verdict, detail = t2([*queued, synchronous])
    assert verdict == "NOT MET"
    assert "synchronous-A-1 761,950,208" in detail


def test_t2_a_measured_miss_is_not_hidden_by_an_unmeasured_run() -> None:
    runs = [_run(0, 1.0), _run(1, 1.0, processes=2), _run(2, 1.0, peak=600_000_000)]
    assert t2(runs)[0] == "NOT MET"


def test_t2_needs_the_three_queued_mix_a_runs() -> None:
    synchronous = [RunResult("synchronous", "A", i, _tree(1, 1), 1.0, "completed") for i in range(3)]
    assert t2(synchronous)[0] == "NOT MEASURED"


def test_rerender_derives_the_verdicts_from_the_saved_figures(tmp_path: Path) -> None:
    runs = [_measured(1, 1) for _ in range(3)]
    for i, r in enumerate(runs):
        r.index = i
        r.wall_seconds = 250.0 + i
    over = RunResult("synchronous", "A", 0, _tree(1, 700_000_000), 200.0, "completed")
    over.concurrency = dict(runs[0].concurrency)
    summary = {
        "result_class": "fixture",
        "metadata": {"commit": "x"},
        "runs": [_run_public(r) for r in [*runs, over]],
        "exports": [],
        "export_source": None,
        "targets": {},
        "invariants": {},
    }
    (tmp_path / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    report = tmp_path / "out" / "PERFORMANCE.md"
    evidence = tmp_path / "out" / "summary.json"
    result = rerender(tmp_path, report=report, evidence=evidence)
    targets = result["targets"]
    assert isinstance(targets, dict)
    assert targets["T1_time"]["verdict"] == "MET"
    assert targets["T2_memory"]["verdict"] == "NOT MET"
    assert "**NOT MET**" in report.read_text(encoding="utf-8")
    assert json.loads(evidence.read_text(encoding="utf-8"))["targets"] == targets


def _measured(
    peak: int, per_host: int, mismatched: int = 0, paths: dict[str, int] | None = None
) -> RunResult:
    run = _run(0, 1.0)
    run.concurrency = {
        "peak_in_flight": peak,
        "max_in_flight_per_host": per_host,
        "paths": paths or {"/robots.txt": ORIGINS},
        "unfinished": 0,
    }
    run.jobs = {"jobs": ORIGINS, "jobs_whose_claims_differ_from_requests": mismatched}
    return run


def test_t6_invariants_pass_and_each_can_fail() -> None:
    assert all(t6([_measured(8, 1)]).values())
    assert not t6([_measured(9, 1)])["peak_jobs_within_global_concurrency"]
    assert not t6([_measured(8, 2)])["at_most_one_request_in_flight_per_host"]
    assert not t6([_measured(8, 1, mismatched=1)])["no_job_handed_to_two_workers"]
    assert not t6([_measured(8, 1, paths={"/robots.txt": 1, "/": 1})])["only_robots_txt_requested"]
    assert not any(t6([]).values())


def test_jobs_are_matched_to_the_requests_their_host_received(tmp_path: Path) -> None:
    database = tmp_path / "jobs.db"
    with contextlib.closing(sqlite3.connect(database)) as db:
        db.execute("CREATE TABLE jobs (job_id, state, attempts, lease_owner, origin_id)")
        db.execute("CREATE TABLE origins (origin_id, host)")
        db.executemany("INSERT INTO origins VALUES (?, ?)", [("o1", "127.0.1.1"), ("o2", "127.0.1.2")])
        db.executemany(
            "INSERT INTO jobs VALUES (?, ?, ?, ?, ?)",
            [("j1", "succeeded", 1, None, "o1"), ("j2", "succeeded", 1, None, "o2")],
        )
        db.commit()
    once = [_request("127.0.1.1", 0.0, 1.0), _request("127.0.1.2", 0.0, 1.0)]
    assert jobs_check(database, once)["jobs_whose_claims_differ_from_requests"] == 0
    twice = [*once, _request("127.0.1.2", 2.0, 3.0)]
    assert jobs_check(database, twice)["jobs_whose_claims_differ_from_requests"] == 1
