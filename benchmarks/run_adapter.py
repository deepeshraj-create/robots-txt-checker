"""One retrieval adapter, as its own measured process (Stage 10 P5, the §11.1 benchmark).

Started by ``benchmarks/adapters.py`` inside a Windows Job Object
(``memory.run_in_tree``). It waits for the harness's go line before importing
the platform, so everything it starts (a browser included) is in the job.

The adapter is the production one, built by the production wiring
(``Container.all_adapters``) through ``BenchmarkContainer``, so every request
passes the robots-only policy, the fixture-only SSRF guard and the shared rate
limiter. The fetches are made one at a time and paced by this process at no
more than one start per ``PACE_SECONDS`` on the host, and never sooner than a
``Retry-After`` allows. The limiter is therefore never the thing that waits,
except between the two hops of a redirect, which is its job; politeness is not
relaxed.

    python -m benchmarks.run_adapter --manifest m.json --adapter http \\
        --scenarios s.json --passes 20 --warmup 1 --launched-at 1765000000.0 --out r.json
"""

from __future__ import annotations

import sys

from benchmarks.memory import wait_for_go

if __name__ == "__main__":
    wait_for_go()

import argparse
import asyncio
import json
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from benchmarks.fleet import FleetManifest
from benchmarks.isolation import benchmark_settings, build_benchmark_container, check_input_origins

__all__ = ["PACE_SECONDS", "main", "run"]

PACE_SECONDS: Final = 1.1
"""Between fetch starts on the one fixture host: above the default 1 request/second."""
DETAIL_CHARS: Final = 300


def _retry_after(headers: Sequence[tuple[str, str]]) -> float:
    for name, value in headers:
        if name.lower() == "retry-after":
            try:
                return max(float(value), 0.0)
            except ValueError:
                return 0.0
    return 0.0


async def run(
    *,
    manifest: FleetManifest,
    adapter_name: str,
    scenarios: Sequence[dict[str, str]],
    passes: int,
    warmup: int,
    launched_at: float,
    work: Path,
) -> dict[str, object]:
    from robots_intel.application.inputs import plan_origins  # noqa: PLC0415
    from robots_intel.application.ports.retrieval import RobotsFetchRequest  # noqa: PLC0415
    from robots_intel.config import RetrievalSettings  # noqa: PLC0415
    from robots_intel.domain.errors import AdapterUnavailableError  # noqa: PLC0415

    imported_at = time.time()
    origins = [scenario["origin"] for scenario in scenarios]
    check_input_origins(origins, manifest)
    settings = benchmark_settings(
        database_url=f"sqlite+aiosqlite:///{(work / 'adapter.sqlite3').as_posix()}",
        export_dir=(work / "exports").as_posix(),
        retrieval=RetrievalSettings(
            enable_curl_cffi=adapter_name == "curl_cffi",
            enable_playwright=adapter_name == "playwright",
            enable_camoufox=adapter_name == "camoufox",
        ),
    )
    container = build_benchmark_container(settings, manifest)
    options = container.analysis_options()
    adapters = await container.all_adapters()
    rows: list[dict[str, object]] = []
    first_fetch_done: float | None = None
    try:
        adapter = next(a for a in adapters if str(a.name) == adapter_name)
        availability = await adapter.availability()
        plan = plan_origins(origins, source="benchmark")
        if len(plan.resources) != len(scenarios):
            msg = "every scenario must be its own origin"
            raise ValueError(msg)
        not_before = 0.0
        unavailable = False
        for index in range(warmup + passes):
            if unavailable:
                break
            for scenario, resource in zip(scenarios, plan.resources, strict=True):
                delay = not_before - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
                started = time.monotonic()
                try:
                    execution = await adapter.fetch(
                        RobotsFetchRequest(
                            resource=resource,
                            user_agent=options.user_agent,
                            timeout_seconds=options.timeout_seconds,
                            max_bytes=options.max_bytes,
                            max_redirects=options.max_redirects,
                        )
                    )
                except AdapterUnavailableError as error:
                    # The rung cannot launch here (Camoufox: issue 19). Recorded with the
                    # exact error; the passes stop, because every fetch would be the same.
                    rows.append(
                        {
                            "adapter": adapter_name,
                            "pass": index,
                            "warmup": index < warmup,
                            "scenario": scenario["name"],
                            "status": "adapter_unavailable",
                            "http_status": None,
                            "error_class": type(error).__name__,
                            "error_detail": str(error).splitlines()[0][:DETAIL_CHARS],
                            "wall_ms": (time.monotonic() - started) * 1000,
                        }
                    )
                    unavailable = True
                    break
                ended = time.monotonic()
                if first_fetch_done is None:
                    first_fetch_done = time.time()
                not_before = max(started + PACE_SECONDS, ended + _retry_after(execution.headers))
                detail = execution.error_detail
                rows.append(
                    {
                        "adapter": adapter_name,
                        "pass": index,
                        "warmup": index < warmup,
                        "scenario": scenario["name"],
                        "status": str(execution.status),
                        "http_status": execution.http_status,
                        "validity": str(execution.validation.validity) if execution.validation else None,
                        "total_ms": execution.timing.total_ms,
                        "ttfb_ms": execution.timing.ttfb_ms,
                        "wall_ms": (ended - started) * 1000,
                        "redirects": execution.redirect_count,
                        "error_class": execution.error_class,
                        "error_detail": detail.splitlines()[0][:DETAIL_CHARS] if detail else None,
                    }
                )
    finally:
        for each in adapters:
            await each.aclose()
        await container.aclose()
    return {
        "adapter": adapter_name,
        "availability": {
            "installed": availability.installed,
            "version": availability.version,
            "browser_present": availability.browser_present,
            "reason": availability.reason,
        },
        "launched_at": launched_at,
        "imported_at": imported_at,
        "first_fetch_completed_at": first_fetch_done,
        "cold_start_seconds": None if first_fetch_done is None else first_fetch_done - launched_at,
        "passes": passes,
        "warmup": warmup,
        "pace_seconds": PACE_SECONDS,
        "rows": rows,
        "settings": {
            "requests_per_second_per_host": settings.retrieval.requests_per_second_per_host,
            "allow_private_addresses": settings.retrieval.allow_private_addresses,
        },
        "executable": sys.executable,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmarks.run_adapter")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--adapter", required=True, choices=("http", "curl_cffi", "playwright", "camoufox"))
    parser.add_argument("--scenarios", type=Path, required=True)
    parser.add_argument("--passes", type=int, required=True)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--launched-at", type=float, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    args.work.mkdir(parents=True, exist_ok=True)
    outcome = asyncio.run(
        run(
            manifest=FleetManifest.read(args.manifest),
            adapter_name=args.adapter,
            scenarios=json.loads(args.scenarios.read_text(encoding="utf-8")),
            passes=args.passes,
            warmup=args.warmup,
            launched_at=args.launched_at,
            work=args.work,
        )
    )
    args.out.write_text(json.dumps(outcome, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
