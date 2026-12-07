"""The §11.4 performance benchmark against the §8 targets (Stage 10 P6, benchmark plan B4).

1,000 origins, one distinct loopback host each (so the per-host rate limiter is
not what is measured), served by the in-process fleet under §N isolation:

* **Mix A** (decides §8): every origin a valid robots.txt, sizes from a fixed
  seeded distribution: 60% under 2 KB, 30% 2-32 KB, 10% 32-256 KB;
* **Mix B** (reported only): 85% valid, 5% 404, 5% 403, 3% 5xx, 2% slow.

Two paths, 3 runs per path and mix, browsers off, default politeness:

* **queued** (decides T1): ``benchmarks/run_server.py``, uvicorn
  serving ``create_app(container=BenchmarkContainer)`` with its job worker, one
  process; a run is created through the API and timed from the POST until the
  API reports the run closed;
* **synchronous** (time reported only): ``benchmarks/run_platform.py``, ``AnalyseRun``.

T2 (memory) is judged over **every** run of both paths and both mixes: A9 says
"in each run", and the §8 target is for the platform without browsers, whichever
path runs it. A measured peak at or over the target is NOT MET even if another
run is unmeasured.

Each platform process is measured as a tree (§M). The concurrency invariants
(T6) are read from the fleet's own request log (arrival and completion time of
every request) and from the jobs table. Exports (T7) are each run in their own
measured process over the first queued Mix A run's database.

A target missed here is **not fixed here** (A12), and politeness is never
relaxed to reach a number.
"""

from __future__ import annotations

import contextlib
import json
import math
import random
import socket
import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import httpx

from benchmarks.fleet import EndpointSpec, Fleet, FleetRequest
from benchmarks.memory import ProcessPeak, TreeMemory, TreeRun, platform_interpreter, run_in_tree
from benchmarks.results import host_metadata, new_run_dir, write_jsonl, write_summary

ROOT: Final = Path(__file__).resolve().parents[1]
ORIGINS: Final = 1000
RUNS: Final = 3
SEED: Final = 20261207
TIME_TARGET_SECONDS: Final = 300.0
RSS_TARGET_BYTES: Final = 500_000_000
GLOBAL_CONCURRENCY: Final = 8
POLL_SECONDS: Final = 0.25
READY_SECONDS: Final = 120.0
RUN_TIMEOUT_SECONDS: Final = 3600.0
EXPORT_FORMATS: Final = ("json", "csv", "xlsx", "txt")
TERMINAL: Final = frozenset({"completed", "completed_with_failures", "cancelled", "failed"})
SIZE_BANDS: Final = ((0.6, 200, 2047), (0.3, 2048, 32 * 1024 - 1), (0.1, 32 * 1024, 256 * 1024 - 1))
MIX_B: Final = (
    ("valid", 0.85),
    ("missing", 0.05),
    ("forbidden", 0.05),
    ("server_error", 0.03),
    ("slow", 0.02),
)


# --------------------------------------------------------------------------- #
# The datasets
# --------------------------------------------------------------------------- #


def _sizes(count: int, rng: random.Random) -> list[int]:
    sizes: list[int] = []
    for index, (share, low, high) in enumerate(SIZE_BANDS):
        n = count - len(sizes) if index == len(SIZE_BANDS) - 1 else round(count * share)
        sizes += [rng.randint(low, high) for _ in range(n)]
    rng.shuffle(sizes)
    return sizes


def mix_specs(mix: str, count: int = ORIGINS, seed: int = SEED) -> list[EndpointSpec]:
    """The fleet for one mix: fixed by the seed, so every run serves the same dataset."""
    rng = random.Random(f"{seed}-{mix}")  # noqa: S311 - a seeded dataset, not security
    if mix == "A":
        return [EndpointSpec(mode="valid", size=size) for size in _sizes(count, rng)]
    if mix != "B":
        msg = f"unknown mix {mix!r}"
        raise ValueError(msg)
    modes: list[str] = []
    for index, (mode, share) in enumerate(MIX_B):
        n = count - len(modes) if index == len(MIX_B) - 1 else round(count * share)
        modes += [mode] * n
    rng.shuffle(modes)
    sizes = iter(_sizes(modes.count("valid"), rng))
    return [
        EndpointSpec(mode="valid", size=next(sizes)) if mode == "valid" else EndpointSpec(mode=mode)  # type: ignore[arg-type]
        for mode in modes
    ]


# --------------------------------------------------------------------------- #
# Concurrency (T6), from the fleet's own log
# --------------------------------------------------------------------------- #


def peak_overlap(intervals: Sequence[tuple[float, float]]) -> int:
    """The most intervals open at one instant (an end at t closes before a start at t)."""
    events = sorted([(start, 1) for start, _ in intervals] + [(end, -1) for _, end in intervals])
    peak = current = 0
    for _, step in events:
        current += step
        peak = max(peak, current)
    return peak


def concurrency(requests: Sequence[FleetRequest]) -> dict[str, object]:
    intervals = [(r.at, r.done if r.done is not None else math.inf) for r in requests]
    per_host: dict[str, list[tuple[float, float]]] = {}
    for request, interval in zip(requests, intervals, strict=True):
        per_host.setdefault(request.address, []).append(interval)
    spacing = [
        b[0] - a[0]
        for spans in per_host.values()
        for a, b in zip(sorted(spans), sorted(spans)[1:], strict=False)
    ]
    return {
        "requests": len(requests),
        "unfinished": sum(1 for r in requests if r.done is None),
        "peak_in_flight": peak_overlap(intervals),
        "max_in_flight_per_host": max((peak_overlap(spans) for spans in per_host.values()), default=0),
        "hosts": len(per_host),
        "max_requests_per_host": max((len(spans) for spans in per_host.values()), default=0),
        "min_spacing_seconds_same_host": min(spacing) if spacing else None,
        "paths": dict(Counter(r.path.split("?", 1)[0] for r in requests)),
    }


def jobs_check(database: Path, requests: Sequence[FleetRequest]) -> dict[str, object]:
    """Every job claimed as often as its host was asked, by one owner: no job handed to two workers."""
    with contextlib.closing(sqlite3.connect(database)) as db:
        rows = db.execute(
            "SELECT j.job_id, j.state, j.attempts, j.lease_owner, o.host "
            "FROM jobs j LEFT JOIN origins o ON o.origin_id = j.origin_id"
        ).fetchall()
    asked = Counter(r.address for r in requests)
    mismatched = [row[0] for row in rows if row[4] is not None and asked.get(row[4], 0) != row[2]]
    return {
        "jobs": len(rows),
        "states": dict(Counter(str(row[1]) for row in rows)),
        "attempts": dict(Counter(int(row[2]) for row in rows)),
        "jobs_whose_claims_differ_from_requests": len(mismatched),
    }


# --------------------------------------------------------------------------- #
# One run
# --------------------------------------------------------------------------- #


@dataclass
class RunResult:
    path: str
    mix: str
    index: int
    tree: TreeRun | None
    wall_seconds: float | None
    run_state: str | None
    counts: dict[str, object] = field(default_factory=dict)
    statuses: dict[str, int] = field(default_factory=dict)
    concurrency: dict[str, object] = field(default_factory=dict)
    jobs: dict[str, object] = field(default_factory=dict)
    error: str | None = None
    database: Path | None = None
    run_id: str | None = None

    @property
    def label(self) -> str:
        return f"{self.path}-{self.mix}-{self.index + 1}"

    @property
    def origins_per_second(self) -> float | None:
        if not self.wall_seconds:
            return None
        return ORIGINS / self.wall_seconds


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _migrate(database: Path) -> None:
    from alembic import command  # noqa: PLC0415
    from alembic.config import Config  # noqa: PLC0415

    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{database.as_posix()}")
    command.upgrade(config, "head")


@dataclass
class _Driver:
    """Drives the queued run through the API, from a thread, while the tree runs."""

    base: str
    origins: Sequence[str]
    stop_file: Path
    result: dict[str, object] = field(default_factory=dict)

    def __call__(self) -> None:
        try:
            self._drive()
        except Exception as error:  # reported in the result, never swallowed
            self.result["error"] = f"{type(error).__name__}: {error}"
        finally:
            self.stop_file.touch()

    def _drive(self) -> None:
        with httpx.Client(base_url=self.base, timeout=60.0, trust_env=False) as client:
            deadline = time.monotonic() + READY_SECONDS
            while True:
                with contextlib.suppress(httpx.TransportError):
                    if client.get("/readyz").status_code == 200:  # noqa: PLR2004 - HTTP OK
                        break
                if time.monotonic() > deadline:
                    msg = "the API never became ready"
                    raise RuntimeError(msg)
                time.sleep(POLL_SECONDS)
            posted = time.monotonic()
            created = client.post("/api/v1/runs", json={"urls": list(self.origins)})
            created.raise_for_status()
            run = created.json()
            self.result["run_id"] = run["run_id"]
            while run["state"] not in TERMINAL:
                if time.monotonic() - posted > RUN_TIMEOUT_SECONDS:
                    msg = "the run did not close in time"
                    raise RuntimeError(msg)
                time.sleep(POLL_SECONDS)
                run = client.get(f"/api/v1/runs/{run['run_id']}").json()
            self.result["wall_seconds"] = time.monotonic() - posted
            self.result["run"] = run


def _tree_child(argv: list[str], run_dir: Path, label: str) -> TreeRun:
    with (
        (run_dir / f"{label}.stdout.txt").open("wb") as stdout,
        (run_dir / f"{label}.stderr.txt").open("wb") as stderr,
    ):
        return run_in_tree(
            argv,
            cwd=ROOT,
            env=platform_interpreter()[1],
            stdout=stdout,
            stderr=stderr,
            timeout=RUN_TIMEOUT_SECONDS,
        )


def queued_run(run_dir: Path, mix: str, index: int) -> RunResult:
    result = RunResult("queued", mix, index, None, None, None)
    work = run_dir / result.label
    work.mkdir()
    database = work / "platform.db"
    _migrate(database)
    port = _free_port()
    with Fleet(mix_specs(mix)) as fleet:
        manifest = fleet.manifest
        manifest_path = work / "fleet_manifest.json"
        manifest.write(manifest_path)
        stop = work / "stop"
        driver = _Driver(f"http://127.0.0.1:{port}", manifest.origins, stop)
        thread = threading.Thread(target=driver, name=f"driver-{result.label}", daemon=True)
        thread.start()
        executable = platform_interpreter()[0]
        tree = _tree_child(
            [
                executable,
                "-m",
                "benchmarks.run_server",
                "--manifest",
                str(manifest_path),
                "--database",
                str(database),
                "--exports",
                str(work / "exports"),
                "--port",
                str(port),
                "--stop-file",
                str(stop),
                "--out",
                str(work / "server.json"),
            ],
            work,
            "server",
        )
        stop.touch()
        thread.join(timeout=60)
        requests = fleet.requests
    result.tree = tree
    result.database = database
    result.error = _str(driver.result.get("error"))
    wall = driver.result.get("wall_seconds")
    result.wall_seconds = float(wall) if isinstance(wall, int | float) else None
    run = driver.result.get("run")
    if isinstance(run, dict):
        result.run_id = str(run["run_id"])
        result.run_state = str(run["state"])
        result.counts = {k: run.get(k) for k in ("origin_count", "completed_count", "failed_count")}
        result.counts["server_started_at"] = run.get("started_at")
        result.counts["server_finished_at"] = run.get("finished_at")
    result.statuses = _statuses(database)
    result.concurrency = concurrency(requests)
    result.jobs = jobs_check(database, requests)
    write_jsonl(work / "fleet_requests.jsonl", [r.as_dict() for r in requests])
    return result


def synchronous_run(run_dir: Path, mix: str, index: int) -> RunResult:
    result = RunResult("synchronous", mix, index, None, None, None)
    work = run_dir / result.label
    work.mkdir()
    database = work / "platform.db"
    with Fleet(mix_specs(mix)) as fleet:
        manifest_path = work / "fleet_manifest.json"
        fleet.manifest.write(manifest_path)
        executable = platform_interpreter()[0]
        started = time.monotonic()
        tree = _tree_child(
            [
                executable,
                "-m",
                "benchmarks.run_platform",
                "--manifest",
                str(manifest_path),
                "--database",
                str(database),
                "--exports",
                str(work / "exports"),
                "--out",
                str(work / "platform_result.json"),
            ],
            work,
            "platform",
        )
        process_wall = time.monotonic() - started
        requests = fleet.requests
    result.tree = tree
    result.database = database
    out = work / "platform_result.json"
    if out.exists():
        data = json.loads(out.read_text(encoding="utf-8"))
        result.wall_seconds = float(data["wall_seconds_in_use_case"])
        result.run_state = str(data["run_state"])
        result.statuses = dict(data["retrieval_status_counts"])
        result.counts = {"analysed": data["analysed"], "process_wall_seconds": process_wall}
    else:
        result.error = f"the platform process exited {tree.returncode} without a result"
    result.concurrency = concurrency(requests)
    write_jsonl(work / "fleet_requests.jsonl", [r.as_dict() for r in requests])
    return result


def _statuses(database: Path) -> dict[str, int]:
    with contextlib.closing(sqlite3.connect(database)) as db:
        rows = db.execute(
            "SELECT retrieval_status, COUNT(*) FROM origins GROUP BY retrieval_status"
        ).fetchall()
    return {str(status): int(count) for status, count in rows}


def _str(value: object) -> str | None:
    return None if value is None else str(value)


@dataclass
class ExportResult:
    report_format: str
    tree: TreeRun
    seconds: float | None
    size_bytes: int | None


def export_runs(run_dir: Path, source: RunResult) -> list[ExportResult]:
    if source.database is None or source.run_id is None:
        return []
    work = run_dir / "exports"
    work.mkdir()
    manifest_path = run_dir / source.label / "fleet_manifest.json"
    executable = platform_interpreter()[0]
    results = []
    for report_format in EXPORT_FORMATS:
        out = work / f"{report_format}.json"
        tree = _tree_child(
            [
                executable,
                "-m",
                "benchmarks.run_export",
                "--manifest",
                str(manifest_path),
                "--database",
                str(source.database),
                "--exports",
                str(work / "files"),
                "--run-id",
                source.run_id,
                "--format",
                report_format,
                "--out",
                str(out),
            ],
            work,
            f"export-{report_format}",
        )
        data = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
        seconds = data.get("seconds_in_use_case")
        size = data.get("size_bytes")
        results.append(
            ExportResult(
                report_format,
                tree,
                float(seconds) if isinstance(seconds, int | float) else None,
                int(size) if isinstance(size, int) else None,
            )
        )
    return results


# --------------------------------------------------------------------------- #
# Targets
# --------------------------------------------------------------------------- #


def t1(runs: Sequence[RunResult]) -> tuple[str, str]:
    deciding = [r for r in runs if r.path == "queued" and r.mix == "A"]
    if len(deciding) < RUNS or any(r.wall_seconds is None or r.run_state is None for r in deciding):
        return "NOT MEASURED", f"{len(deciding)} queued Mix A runs with a time; {RUNS} are required"
    walls = [float(r.wall_seconds or 0.0) for r in deciding]
    if any(r.run_state != "completed" for r in deciding):
        return "NOT MET", "a deciding run did not complete"
    if all(w < TIME_TARGET_SECONDS for w in walls):
        return "MET", "all under 300 s: " + ", ".join(f"{w:.1f} s" for w in walls)
    return "NOT MET", "at least one run took 300 s or more: " + ", ".join(f"{w:.1f} s" for w in walls)


def t2(runs: Sequence[RunResult]) -> tuple[str, str]:
    """Every run, both paths: under 500,000,000 bytes, judged only on a one-process tree (§M.6)."""
    queued_a = [r for r in runs if r.path == "queued" and r.mix == "A"]
    measured: list[tuple[str, int]] = []
    unmeasured: list[str] = []
    for r in runs:
        memory = r.tree.memory if r.tree else None
        if memory is None or memory.total_processes != 1 or memory.tree_peak_rss_bytes is None:
            processes = memory.total_processes if memory else None
            unmeasured.append(f"{r.label} ({processes} processes, or the peak was unread)")
        else:
            measured.append((r.label, memory.tree_peak_rss_bytes))
    over = [(label, peak) for label, peak in measured if peak >= RSS_TARGET_BYTES]
    if over:
        return "NOT MET", f"{len(over)} of {len(runs)} runs reached 500,000,000 bytes or more: " + ", ".join(
            f"{label} {peak:,}" for label, peak in over
        )
    if unmeasured:
        return "NOT MEASURED", "not defensible for: " + ", ".join(unmeasured)
    if len(queued_a) < RUNS:
        return "NOT MEASURED", f"only {len(queued_a)} queued Mix A runs; {RUNS} are required"
    return "MET", f"all {len(runs)} runs under 500,000,000 bytes; highest {max(p for _, p in measured):,}"


def t6(runs: Sequence[RunResult]) -> dict[str, bool]:
    measured = [r for r in runs if r.concurrency]
    queued = [r for r in measured if r.path == "queued"]
    return {
        "peak_jobs_within_global_concurrency": bool(measured)
        and all(int(str(r.concurrency["peak_in_flight"])) <= GLOBAL_CONCURRENCY for r in measured),
        "at_most_one_request_in_flight_per_host": bool(measured)
        and all(int(str(r.concurrency["max_in_flight_per_host"])) <= 1 for r in measured),
        "no_job_handed_to_two_workers": bool(queued)
        and all(
            r.jobs.get("jobs_whose_claims_differ_from_requests") == 0 and r.jobs.get("jobs") == ORIGINS
            for r in queued
        ),
        "only_robots_txt_requested": bool(measured)
        and all(
            set(dict(r.concurrency["paths"]).keys()) <= {"/robots.txt"}
            for r in measured
            if isinstance(r.concurrency["paths"], dict)
        ),
        "every_request_answered": bool(measured)
        and all(r.concurrency.get("unfinished") == 0 for r in measured),
    }


# --------------------------------------------------------------------------- #
# The benchmark and the report
# --------------------------------------------------------------------------- #


def run_performance_benchmark(
    *,
    out: Path | None,
    report: Path | None,
    evidence: Path | None,
    command: Sequence[str],
    runs: int = RUNS,
    paths: Sequence[str] = ("queued", "synchronous"),
    mixes: Sequence[str] = ("A", "B"),
    progress: Callable[[str], None] = print,
) -> tuple[Path, dict[str, object]]:
    run_dir = new_run_dir(out or ROOT / "var" / "bench", "performance")
    results: list[RunResult] = []
    for path in paths:
        for mix in mixes:
            for index in range(runs):
                runner = queued_run if path == "queued" else synchronous_run
                result = runner(run_dir, mix, index)
                results.append(result)
                # Kept as each run ends, so an interrupted benchmark loses no finished run's figures.
                write_summary(run_dir / f"{result.label}.result.json", _run_public(result))
                progress(
                    f"  {result.label}: {result.run_state}, "
                    f"{'n/a' if result.wall_seconds is None else f'{result.wall_seconds:.1f} s'}, "
                    f"processes {result.tree.memory.total_processes if result.tree else None}, "
                    f"peak {result.tree.memory.tree_peak_rss_bytes if result.tree else None}"
                    + (f", error {result.error}" if result.error else "")
                )
    source = next((r for r in results if r.path == "queued" and r.mix == "A" and r.run_id), None)
    exports = export_runs(run_dir, source) if source else []
    for e in exports:
        progress(f"  export {e.report_format}: {e.seconds} s, {e.size_bytes} bytes")

    time_verdict = t1(results)
    memory_verdict = t2(results)
    invariants = t6(results)
    summary: dict[str, object] = {
        "result_class": "fixture",
        "metadata": host_metadata(list(command)),
        "dataset": {"origins": ORIGINS, "seed": SEED, "size_bands": SIZE_BANDS, "mix_b": MIX_B},
        "runs": [_run_public(r) for r in results],
        "exports": [_export_public(e) for e in exports],
        "export_source": source.label if source else None,
        "targets": {
            "T1_time": {"verdict": time_verdict[0], "detail": time_verdict[1]},
            "T2_memory": {"verdict": memory_verdict[0], "detail": memory_verdict[1]},
        },
        "invariants": invariants,
        "invariants_pass": all(invariants.values()),
    }
    write_summary(run_dir / "summary.json", summary)
    markdown = render_markdown(summary, results, exports, run_dir)
    (run_dir / "PERFORMANCE.md").write_text(markdown, encoding="utf-8", newline="\n")
    if report is not None:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(markdown, encoding="utf-8", newline="\n")
    if evidence is not None:
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text(json.dumps(summary, indent=2, default=str) + "\n", encoding="utf-8", newline="\n")
    return run_dir, summary


def _tree_from(data: Mapping[str, object]) -> TreeRun | None:
    if not data:
        return None
    peaks = data.get("per_process_peaks") or []
    if not isinstance(peaks, list):
        raise TypeError("per_process_peaks")

    def number(key: str) -> float | None:
        value = data.get(key)
        return None if value is None else float(str(value))

    def whole(key: str) -> int | None:
        value = data.get(key)
        return None if value is None else int(str(value))

    memory = TreeMemory(
        platform=str(data["platform"]),
        method=str(data["method"]),
        sampling_interval_seconds=float(str(data["sampling_interval_seconds"])),
        total_processes=whole("total_processes"),
        tree_peak_rss_bytes=whole("tree_peak_rss_bytes"),
        tree_peak_rss_status=data["tree_peak_rss_status"],  # type: ignore[arg-type]
        tree_peak_rss_reason=str(data["tree_peak_rss_reason"]),
        per_process_peaks=tuple(
            ProcessPeak(
                pid=int(p["pid"]),
                role=p["role"],
                peak_working_set_bytes=p.get("peak_working_set_bytes"),
                source=str(p["source"]),
            )
            for p in peaks
        ),
        job_peak_commit_bytes=whole("job_peak_commit_bytes"),
        cpu_user_seconds=number("cpu_user_seconds"),
        cpu_kernel_seconds=number("cpu_kernel_seconds"),
        root_peak_read_after_exit=data.get("root_peak_read_after_exit"),  # type: ignore[arg-type]
    )
    return TreeRun(
        int(str(data.get("returncode", 0))), float(str(data.get("process_wall_seconds", 0.0))), memory
    )


def _dict(value: object) -> dict[str, object]:
    return dict(value) if isinstance(value, dict) else {}


def rerender(run_dir: Path, *, report: Path | None, evidence: Path | None) -> dict[str, object]:
    """Recompute the verdicts and the report from a run's saved ``summary.json``; nothing is re-run.

    The figures are the saved ones; only the verdicts and the Markdown are derived again.
    """
    summary: dict[str, object] = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    raw_runs = summary["runs"]
    raw_exports = summary["exports"]
    if not isinstance(raw_runs, list) or not isinstance(raw_exports, list):
        raise TypeError("summary")
    results = []
    for raw in raw_runs:
        label = str(raw["label"])
        result = RunResult(
            path=str(raw["path"]),
            mix=str(raw["mix"]),
            index=int(label.rsplit("-", 1)[1]) - 1,
            tree=_tree_from(_dict(raw.get("memory"))),
            wall_seconds=raw.get("wall_seconds"),
            run_state=raw.get("run_state"),
            counts=_dict(raw.get("counts")),
            statuses={str(k): int(v) for k, v in _dict(raw.get("retrieval_statuses")).items()},  # type: ignore[call-overload]
            concurrency=_dict(raw.get("concurrency")),
            jobs=_dict(raw.get("jobs")),
            error=raw.get("error"),
        )
        if result.label != label:
            raise ValueError(f"label {label} does not round-trip")
        results.append(result)
    exports = []
    for raw in raw_exports:
        tree = _tree_from(_dict(raw.get("memory")))
        if tree is None:
            raise ValueError("an export without its measurement")
        exports.append(ExportResult(str(raw["format"]), tree, raw.get("seconds"), raw.get("size_bytes")))
    time_verdict = t1(results)
    memory_verdict = t2(results)
    invariants = t6(results)
    summary["targets"] = {
        "T1_time": {"verdict": time_verdict[0], "detail": time_verdict[1]},
        "T2_memory": {"verdict": memory_verdict[0], "detail": memory_verdict[1]},
    }
    summary["invariants"] = invariants
    summary["invariants_pass"] = all(invariants.values())
    summary["verdicts_rederived"] = (
        "verdicts and report re-derived by `--rerender` from the run's saved summary.json; no figure changed"
    )
    markdown = render_markdown(summary, results, exports, run_dir)
    if report is not None:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(markdown, encoding="utf-8", newline="\n")
    if evidence is not None:
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text(json.dumps(summary, indent=2, default=str) + "\n", encoding="utf-8", newline="\n")
    return summary


def _memory(tree: TreeRun | None) -> dict[str, object]:
    if tree is None:
        return {}
    data = tree.memory.as_dict()
    samples = tree.memory.samples
    data.pop("samples", None)
    data["samples_count"] = len(samples)
    data["sampled_max_working_set_sum_bytes"] = max((s.working_set_sum_bytes for s in samples), default=None)
    data["returncode"] = tree.returncode
    data["process_wall_seconds"] = tree.wall_seconds
    return data


def _run_public(r: RunResult) -> dict[str, object]:
    return {
        "label": r.label,
        "path": r.path,
        "mix": r.mix,
        "wall_seconds": r.wall_seconds,
        "origins_per_second": r.origins_per_second,
        "run_state": r.run_state,
        "counts": r.counts,
        "retrieval_statuses": r.statuses,
        "concurrency": r.concurrency,
        "jobs": r.jobs,
        "memory": _memory(r.tree),
        "error": r.error,
    }


def _export_public(e: ExportResult) -> dict[str, object]:
    return {
        "format": e.report_format,
        "seconds": e.seconds,
        "size_bytes": e.size_bytes,
        "memory": _memory(e.tree),
    }


def render_markdown(
    summary: Mapping[str, object],
    results: Sequence[RunResult],
    exports: Sequence[ExportResult],
    run_dir: Path,
) -> str:
    out: list[str] = []
    add = out.append
    targets = summary["targets"]
    invariants = summary["invariants"]
    meta = summary["metadata"]
    if not isinstance(targets, dict) or not isinstance(invariants, dict) or not isinstance(meta, dict):
        raise TypeError("summary")
    add("# Performance report (§11.4, against §8)")
    add("")
    add("Generated by `python -m benchmarks performance` from a real run. **Result class: fixture.** 1,000")
    add("origins on 1,000 distinct loopback hosts of the benchmark fleet; no live site was contacted.")
    add("**Fixture latency is near zero, so every throughput figure is an upper bound for real networks.**")
    add("")
    add("## Targets")
    add("")
    add("| Target | Verdict | Detail |")
    add("|---|---|---|")
    t1_ = targets["T1_time"]
    t2_ = targets["T2_memory"]
    add(
        f"| T1: 1,000 origins in under 5 minutes (queued path, Mix A, each of 3 runs) | **{t1_['verdict']}** | {t1_['detail']} |"  # noqa: E501 - one table row or check
    )
    add(
        f"| T2: peak RSS under 500 MB without browsers (§M.6; every run, both paths and mixes) | **{t2_['verdict']}** | {t2_['detail']} |"  # noqa: E501 - one table row or check
    )
    add("")
    if summary.get("verdicts_rederived"):
        add(f"Note: {summary['verdicts_rederived']}.")
        add("")
    add("T3: a target NOT MET or NOT MEASURED leaves the Stage 10 gate unpassed on that criterion until the")
    add("user decides. A miss is not fixed in this phase (A12).")
    add("")
    add("**Concurrency invariants (T6, hard checks):**")
    add("")
    add("| Check | Result |")
    add("|---|---|")
    for name, ok in invariants.items():
        add(f"| `{name}` | {'PASS' if ok else 'FAIL'} |")
    add("")
    _run_section(meta, run_dir, add)
    _runs_table(results, add)
    _memory_table(results, add)
    _concurrency_table(results, add)
    _exports_table(exports, summary.get("export_source"), add)
    _limits(add)
    return "\n".join(out)


def _run_section(meta: Mapping[str, object], run_dir: Path, add: Callable[[str], None]) -> None:
    try:
        where = run_dir.relative_to(ROOT).as_posix()
    except ValueError:
        where = run_dir.name
    add("## Run")
    add("")
    add(f"- Commit: `{meta.get('commit')}` (working tree clean: {meta.get('working_tree_clean')})")
    add(f"- Date (UTC): {meta.get('date_utc')}")
    host = meta.get("host")
    if isinstance(host, dict):
        add(f"- Host: {', '.join(f'{k}={v}' for k, v in host.items())}")
    add(f"- Evidence: `{where}` (git-ignored; fleet request logs, process output, databases); summary")
    add("  committed as `docs/reports/evidence/performance_summary.json`.")
    add(f"- Dataset (A6), seed {SEED}: Mix A, 1,000 valid robots.txt files, sizes 60% 200 B-2 KB,")
    add("  30% 2-32 KB, 10% 32-256 KB; Mix B, 85% valid (same size bands), 5% 404, 5% 403, 3% 500,")
    add("  2% slow (1.5 s). The proportions are a methodology choice, not a measurement.")
    add("- Configuration: production defaults through `benchmark_settings`: 1 request/second per host,")
    add(f"  `global_concurrency` {GLOBAL_CONCURRENCY}, HTTP adapter only, discovery and history off,")
    add("  `FixtureOnlyGuard` over the 1,000 `(address, port)` pairs of the fleet manifest.")
    add("- Queued path: `benchmarks/run_server.py`, uvicorn (one worker, no reload) serving")
    add(
        "  `create_app(container=BenchmarkContainer)` with the job worker; the schema migrated to head first."
    )
    add("  Time = from the harness's `POST /api/v1/runs` to the API reporting the run closed (polled every")
    add(f"  {POLL_SECONDS} s, so up to {POLL_SECONDS} s late).")
    add(
        "- Synchronous path: `benchmarks/run_platform.py`, `AnalyseRun`; time = the use case's own wall time."
    )
    add("")


def _fmt_s(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f} s"


def _runs_table(results: Sequence[RunResult], add: Callable[[str], None]) -> None:
    add("## Runs")
    add("")
    add("| Run | State | Time | Origins/s | Counts | Retrieval statuses |")
    add("|---|---|---|---|---|---|")
    for r in results:
        rate = "n/a" if r.origins_per_second is None else f"{r.origins_per_second:.1f}"
        counts = ", ".join(f"{k} {v}" for k, v in r.counts.items() if not str(k).startswith("server_"))
        statuses = ", ".join(f"{k} {v}" for k, v in sorted(r.statuses.items()))
        error = f" (error: {r.error})" if r.error else ""
        add(
            f"| {r.label} | {r.run_state}{error} | {_fmt_s(r.wall_seconds)} | {rate} | {counts} | {statuses} |"  # noqa: E501 - one table row or check
        )
    add("")


def _memory_table(results: Sequence[RunResult], add: Callable[[str], None]) -> None:
    add("## Memory and CPU (§M)")
    add("")
    add(
        "| Run | Processes ever in the tree | Tree peak RSS | Job peak commit (not RSS) | CPU user + kernel |"
    )
    add("|---|---|---|---|---|")
    for r in results:
        if r.tree is None:
            add(f"| {r.label} | n/a | NOT MEASURED | n/a | n/a |")
            continue
        m = r.tree.memory
        if m.tree_peak_rss_status == "MEASURED" and m.tree_peak_rss_bytes is not None:
            rss = f"**{m.tree_peak_rss_bytes:,} bytes**"
        else:
            rss = f"NOT MEASURED ({m.tree_peak_rss_reason})"
        commit = f"{m.job_peak_commit_bytes:,}" if m.job_peak_commit_bytes is not None else "n/a"
        cpu = (
            "n/a"
            if m.cpu_user_seconds is None or m.cpu_kernel_seconds is None
            else f"{m.cpu_user_seconds + m.cpu_kernel_seconds:.1f} s"
        )
        add(f"| {r.label} | {m.total_processes} | {rss} | {commit} | {cpu} |")
    add("")
    add("On Windows, RSS means the working set (`PeakWorkingSetSize`, OS-tracked, not sampled). The figure")
    add("compared with 500,000,000 bytes is the tree's peak only when one process was ever in the tree. The")
    add("tree covers the platform process from start to shutdown, including the API server start and the")
    add("worker drain; the harness and the fleet are outside it. Linux: designed, UNVERIFIED.")
    add("")


def _concurrency_table(results: Sequence[RunResult], add: Callable[[str], None]) -> None:
    add("## Concurrency and politeness (from the fleet's request log)")
    add("")
    add(
        "| Run | Requests | Peak in flight | Max in flight on one host | Max requests to one host | Min spacing on one host | Jobs (claims = requests) |"  # noqa: E501 - one table row or check
    )
    add("|---|---|---|---|---|---|---|")
    for r in results:
        c = r.concurrency
        spacing = c.get("min_spacing_seconds_same_host")
        spacing_text = "n/a (one request per host)" if spacing is None else f"{float(str(spacing)):.2f} s"
        jobs = (
            f"{r.jobs.get('jobs')} jobs, attempts {r.jobs.get('attempts')}, mismatched "
            f"{r.jobs.get('jobs_whose_claims_differ_from_requests')}"
            if r.jobs
            else "n/a (synchronous path has no jobs)"
        )
        add(
            f"| {r.label} | {c.get('requests')} | {c.get('peak_in_flight')} | {c.get('max_in_flight_per_host')} | "  # noqa: E501 - one table row or check
            f"{c.get('max_requests_per_host')} | {spacing_text} | {jobs} |"
        )
    add("")
    add("Peak in flight is counted from each request's arrival and completion time at the fleet, so it")
    add("is the number of fetches open at once, which bounds the number of jobs fetching at once.")
    add("")


def _exports_table(exports: Sequence[ExportResult], source: object, add: Callable[[str], None]) -> None:
    add(f"## Exports (T7, reported only), from `{source}`")
    add("")
    if not exports:
        add("NOT MEASURED: no completed queued Mix A run to export.")
        add("")
        return
    add("| Format | Time in the use case | Size | Processes | Tree peak RSS |")
    add("|---|---|---|---|---|")
    for e in exports:
        m = e.tree.memory
        rss = (
            f"{m.tree_peak_rss_bytes:,} bytes"
            if m.tree_peak_rss_status == "MEASURED" and m.tree_peak_rss_bytes is not None
            else f"NOT MEASURED ({m.tree_peak_rss_reason})"
        )
        size = "n/a" if e.size_bytes is None else f"{e.size_bytes:,} bytes"
        add(f"| {e.report_format} | {_fmt_s(e.seconds)} | {size} | {m.total_processes} | {rss} |")
    add("")
    add("Each export ran in its own measured process (the `ExportRun` use case the API calls), so its")
    add("memory figure includes that process's start-up as well as the export itself.")
    add("")


def _limits(add: Callable[[str], None]) -> None:
    add("## Limitations")
    add("")
    add("- Fixture-only and loopback: real networks add latency the fleet does not, so the time is an upper")
    add("  bound on throughput. The rate limiter is not exercised by distinct hosts (one request each).")
    add("- SQLite (the default) on this host's disk; PostgreSQL was not measured.")
    add("- One host, Windows only; Linux memory measurement UNVERIFIED (§M.5).")
    add("- Issue 32 (real-world files) deferred (A6).")
    add("")
