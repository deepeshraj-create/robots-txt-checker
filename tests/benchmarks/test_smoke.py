"""The 10-origin smoke benchmark, end to end (Stage 10 P1 deliverable).

Three real processes: the fleet, the platform (the root of a measured Job
Object tree) and the harness. Fixture only; no live request.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from benchmarks.__main__ import main
from benchmarks.smoke import run_smoke


@pytest.mark.slow
def test_the_ten_origin_smoke_benchmark_passes_every_check(tmp_path: Path) -> None:
    result = run_smoke(origins=10, out=tmp_path)
    assert result.checks == dict.fromkeys(result.checks, True), result.checks
    assert result.passed

    summary = json.loads((result.run_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["result_class"] == "fixture"
    assert summary["origins"] == 10
    assert summary["fleet_request_count"] == 10
    memory = summary["memory"]
    if sys.platform == "win32":
        assert memory["total_processes"] == 1
        assert memory["tree_peak_rss_status"] == "MEASURED"
        assert memory["tree_peak_rss_bytes"] > 0
    else:
        assert memory["tree_peak_rss_status"] == "NOT MEASURED"

    requests = [
        json.loads(line)
        for line in (result.run_dir / "fleet_requests.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert {(r["method"], r["path"]) for r in requests} == {("GET", "/robots.txt")}
    assert len({(r["address"], r["port"]) for r in requests}) == 10
    for name in ("fleet_manifest.json", "memory_samples.jsonl", "platform_result.json", "summary.json"):
        assert (result.run_dir / name).is_file(), name


@pytest.mark.slow
def test_the_bench_command_runs_the_smoke_benchmark(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["smoke", "--origins", "2", "--evidence-dir", str(tmp_path)]) == 0
    printed = capsys.readouterr().out
    assert "smoke: passed" in printed
    assert "FAIL" not in printed
