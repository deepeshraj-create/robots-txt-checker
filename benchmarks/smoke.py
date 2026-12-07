"""The P1 smoke benchmark: a few origins, end to end, every safeguard checked.

Three separate processes, so only the platform is measured:

1. the **fleet** (``python -m benchmarks.fleet``), outside the measured tree;
2. the **platform** (``python -m benchmarks.run_platform``), the root of the
   measured tree (``memory.run_in_tree``), started with ``platform_interpreter``
   so the tree is one process;
3. this **harness**, outside the tree.

It is not a performance figure (that is P6, 1,000 origins, approved datasets).
It proves the harness works and that its safeguards hold on a real run:

* the fleet's own log shows only ``GET /robots.txt``, only on manifest pairs;
* every origin was retrieved, so the guard let the manifest through;
* the platform ran with ``allow_private_addresses`` off, discovery, history and
  HTTP IP intelligence off;
* the platform process used the venv (``sys.prefix``);
* the memory report says MEASURED only if the OS counted one process.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final

from benchmarks.fleet import FleetManifest
from benchmarks.memory import DEFAULT_INTERVAL_SECONDS, TreeRun, platform_interpreter, run_in_tree
from benchmarks.results import RESULT_CLASS, host_metadata, new_run_dir, write_jsonl, write_summary

__all__ = ["DEFAULT_ORIGINS", "SmokeResult", "run_smoke"]

DEFAULT_ORIGINS: Final = 10
REPOSITORY: Final = Path(__file__).resolve().parents[1]
FLEET_READY_SECONDS: Final = 60.0
PLATFORM_TIMEOUT_SECONDS: Final = 300.0


@dataclass(frozen=True, slots=True)
class SmokeResult:
    run_dir: Path
    passed: bool
    checks: dict[str, bool]
    summary: dict[str, object]


def _start_fleet(
    run_dir: Path, origins: int, stderr: IO[bytes]
) -> tuple[subprocess.Popen[bytes], FleetManifest]:
    manifest_path = run_dir / "fleet_manifest.json"
    fleet = subprocess.Popen(  # noqa: S603 - fixed argv, built here
        [
            sys.executable,
            "-m",
            "benchmarks.fleet",
            "--origins",
            str(origins),
            "--manifest",
            str(manifest_path),
            "--log",
            str(run_dir / "fleet_requests.jsonl"),
        ],
        cwd=REPOSITORY,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=stderr,
    )
    if fleet.stdout is None:  # pragma: no cover - stdout=PIPE always gives one
        raise RuntimeError("no stdout pipe to the fleet")
    deadline = time.monotonic() + FLEET_READY_SECONDS
    line = fleet.stdout.readline()
    if line.strip() != b"ready" or time.monotonic() > deadline:
        fleet.kill()
        fleet.wait()
        fleet.stdout.close()
        msg = f"the fleet did not start (said {line!r}); see fleet_stderr.txt"
        raise RuntimeError(msg)
    return fleet, FleetManifest.read(manifest_path)


def _stop_fleet(fleet: subprocess.Popen[bytes]) -> None:
    if fleet.stdin is not None:
        fleet.stdin.write(b"stop\n")
        fleet.stdin.close()
    try:
        fleet.wait(timeout=60)
    except subprocess.TimeoutExpired:
        fleet.kill()
        fleet.wait()
    if fleet.stdout is not None:
        fleet.stdout.close()


def _read_jsonl(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def run_smoke(
    *,
    origins: int = DEFAULT_ORIGINS,
    out: Path | None = None,
    interval: float = DEFAULT_INTERVAL_SECONDS,
    command: tuple[str, ...] = (),
) -> SmokeResult:
    run_dir = new_run_dir(out or REPOSITORY / "var" / "bench", "smoke")
    with (run_dir / "fleet_stderr.txt").open("wb") as fleet_stderr:
        tree = _run_with_fleet(run_dir, origins, interval, fleet_stderr)
    return _evaluate(run_dir, origins, tree, command)


def _run_with_fleet(run_dir: Path, origins: int, interval: float, fleet_stderr: IO[bytes]) -> TreeRun:
    fleet, _manifest = _start_fleet(run_dir, origins, fleet_stderr)
    try:
        executable, env = platform_interpreter()
        with (
            (run_dir / "platform_stdout.txt").open("wb") as stdout,
            (run_dir / "platform_stderr.txt").open("wb") as stderr,
        ):
            tree = run_in_tree(
                [
                    executable,
                    "-m",
                    "benchmarks.run_platform",
                    "--manifest",
                    str(run_dir / "fleet_manifest.json"),
                    "--database",
                    str(run_dir / "platform.db"),
                    "--exports",
                    str(run_dir / "exports"),
                    "--out",
                    str(run_dir / "platform_result.json"),
                ],
                cwd=REPOSITORY,
                env=env,
                stdout=stdout,
                stderr=stderr,
                interval=interval,
                timeout=PLATFORM_TIMEOUT_SECONDS,
            )
    finally:
        _stop_fleet(fleet)
    return tree


def _evaluate(run_dir: Path, origins: int, tree: TreeRun, command: tuple[str, ...]) -> SmokeResult:
    manifest = FleetManifest.read(run_dir / "fleet_manifest.json")
    requests = _read_jsonl(run_dir / "fleet_requests.jsonl")
    result_path = run_dir / "platform_result.json"
    platform_result: dict[str, object] = (
        json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else {}
    )
    status_counts = platform_result.get("retrieval_status_counts", {})
    settings = platform_result.get("settings", {})
    succeeded = status_counts.get("success", 0) if isinstance(status_counts, dict) else 0

    checks = {
        "platform_exit_zero": tree.returncode == 0,
        "every_origin_succeeded": succeeded == origins,
        "fleet_saw_only_get_robots_txt": bool(requests)
        and all(r.get("method") == "GET" and r.get("path") == "/robots.txt" for r in requests),
        "fleet_requests_only_on_manifest_pairs": all(
            manifest.allows(str(r.get("address")), int(str(r.get("port")))) for r in requests
        ),
        "one_request_per_origin": len(requests) == origins,
        "allow_private_addresses_off": isinstance(settings, dict)
        and settings.get("allow_private_addresses") is False,
        "discovery_history_ip_intel_off": isinstance(settings, dict)
        and settings.get("discovery_enabled") is False
        and settings.get("history_enabled") is False
        and settings.get("ip_intel_provider") != "http",
        "platform_used_the_venv": platform_result.get("sys_prefix") == sys.prefix,
    }

    write_jsonl(
        run_dir / "memory_samples.jsonl",
        (
            {
                "elapsed_seconds": s.elapsed_seconds,
                "process_count": s.process_count,
                "working_set_sum_bytes": s.working_set_sum_bytes,
            }
            for s in tree.memory.samples
        ),
    )
    summary: dict[str, object] = {
        **host_metadata(command or ("python", "-m", "benchmarks", "smoke", "--origins", str(origins))),
        "benchmark": "smoke",
        "result_class": RESULT_CLASS,
        "note": "P1 smoke: proves the harness and its safeguards; not a performance figure",
        "origins": origins,
        "platform_process_wall_seconds": tree.wall_seconds,
        "platform": {k: v for k, v in platform_result.items() if k != "per_origin"},
        "memory": {k: v for k, v in tree.memory.as_dict().items() if k != "samples"},
        "memory_samples_file": "memory_samples.jsonl",
        "fleet_requests_file": "fleet_requests.jsonl",
        "fleet_request_count": len(requests),
        "checks": checks,
        "passed": all(checks.values()),
    }
    write_summary(run_dir / "summary.json", summary)
    return SmokeResult(run_dir=run_dir, passed=all(checks.values()), checks=checks, summary=summary)
