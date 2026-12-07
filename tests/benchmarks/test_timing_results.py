"""Latency statistics (A6 correction 1), the result writer, and the fleet's helpers."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from benchmarks.fleet import loopback_addresses, robots_body
from benchmarks.results import RESULT_CLASS, host_metadata, new_run_dir, write_jsonl, write_summary
from benchmarks.timing import P99_LABEL, Stopwatch, nearest_rank, summarise


def test_nearest_rank_returns_observed_values() -> None:
    values = [float(v) for v in range(1, 101)]  # 1..100
    assert nearest_rank(values, 50) == 50.0
    assert nearest_rank(values, 95) == 95.0
    assert nearest_rank(values, 99) == 99.0
    assert nearest_rank(values, 100) == 100.0
    assert nearest_rank([3.0], 99) == 3.0
    assert nearest_rank([5.0, 1.0, 3.0], 50) == 3.0  # order does not matter


@pytest.mark.parametrize("q", [0, -1, 101])
def test_nearest_rank_refuses_a_percentile_out_of_range(q: float) -> None:
    with pytest.raises(ValueError, match="q must be"):
        nearest_rank([1.0], q)


def test_nearest_rank_refuses_no_values() -> None:
    with pytest.raises(ValueError, match="no values"):
        nearest_rank([], 50)


def test_median_and_p95_are_primary_and_p99_is_always_labelled_exploratory() -> None:
    summary = summarise([float(v) for v in range(1, 261)])  # n = 260, as for HTTP and curl_cffi
    report = summary.as_dict()
    assert report["primary"] == {"median_seconds": 130.0, "p95_seconds": 247.0}
    assert summary.p99_label == f"{P99_LABEL} (n=260)"
    # Only a handful of observations lie above p99 at this n: why it is not reliable.
    assert summary.observations_above_p99 == 2
    assert summary.observations_above_p95 == 13
    small = summarise([float(v) for v in range(1, 131)])  # n = 130, as for Playwright
    assert small.observations_above_p99 == 1
    assert "low-confidence" in small.p99_label


def test_the_stopwatch_is_monotonic() -> None:
    watch = Stopwatch()
    first = watch.seconds
    assert watch.seconds >= first >= 0


def test_run_directories_are_fresh_and_named_by_utc_time(tmp_path: Path) -> None:
    now = dt.datetime(2026, 12, 7, 9, 30, tzinfo=dt.UTC)
    first = new_run_dir(tmp_path, "smoke", now=now)
    second = new_run_dir(tmp_path, "smoke", now=now)
    assert first.name == "20261207T093000Z-smoke"
    assert second.name == "20261207T093000Z-smoke-2"
    assert first.is_dir()
    assert second.is_dir()


def test_raw_rows_are_written_as_json_lines(tmp_path: Path) -> None:
    path = tmp_path / "rows.jsonl"
    assert write_jsonl(path, [{"b": 2, "a": 1}, {"a": 3}]) == 2
    assert [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] == [
        {"a": 1, "b": 2},
        {"a": 3},
    ]


def test_a_summary_can_only_be_a_fixture_result(tmp_path: Path) -> None:
    write_summary(tmp_path / "ok.json", {"result_class": RESULT_CLASS, "x": 1})
    assert json.loads((tmp_path / "ok.json").read_text(encoding="utf-8"))["x"] == 1
    with pytest.raises(ValueError, match="fixture results only"):
        write_summary(tmp_path / "live.json", {"result_class": "live"})


def test_host_metadata_records_the_command_commit_and_class() -> None:
    meta = host_metadata(["python", "-m", "benchmarks", "smoke"])
    assert meta["result_class"] == "fixture"
    assert meta["command"] == ["python", "-m", "benchmarks", "smoke"]
    assert isinstance(meta["commit"], str)
    assert len(meta["commit"]) == 40
    assert isinstance(meta["host"], dict)
    assert meta["host"]["cpu_count"]


def test_fleet_addresses_are_distinct_loopback_hosts_from_127_0_1_1() -> None:
    addresses = loopback_addresses(600)
    assert addresses[0] == "127.0.1.1"
    assert len(set(addresses)) == 600
    assert "127.0.0.1" not in addresses
    assert not any(a.endswith((".0", ".255")) for a in addresses)
    with pytest.raises(ValueError, match="negative"):
        loopback_addresses(-1)


@pytest.mark.parametrize("size", [0, 14, 15, 256, 32_768])
def test_robots_bodies_are_valid_deterministic_and_sized(size: int) -> None:
    body = robots_body(size, seed=7)
    assert body.startswith(b"User-agent: *\n")
    assert len(body) == max(size, len(b"User-agent: *\n"))
    assert body == robots_body(size, seed=7)
