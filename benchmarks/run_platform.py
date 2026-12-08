"""The platform under test, as its own process: the synchronous path (``AnalyseRun``).

Started by the harness inside the measured tree (``memory.run_in_tree``). It
waits for the harness's go line before importing the platform, so it is in the
job before it can start anything.

It runs the production use case through the production wiring, with one
change: ``BenchmarkContainer`` supplies ``FixtureOnlyGuard`` for every request
path. The CLI binary (``robots-intel analyse``) builds its own container and so
cannot be given that guard; this is the same use case, called the same way the
CLI calls it (``interfaces/cli/main.py`` ``_analyse``).

    python -m benchmarks.run_platform --manifest m.json --database run.db --out result.json
"""

from __future__ import annotations

import sys

from benchmarks.memory import wait_for_go

if __name__ == "__main__":
    wait_for_go()

import argparse
import asyncio
import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from benchmarks.fleet import FleetManifest
from benchmarks.isolation import (
    benchmark_settings,
    build_benchmark_container,
    check_input_origins,
)
from benchmarks.timing import Stopwatch

__all__ = ["main", "run"]


async def run(
    manifest: FleetManifest, origins: Sequence[str], database: Path, export_dir: Path
) -> dict[str, object]:
    from robots_intel.application.inputs import plan_origins  # noqa: PLC0415
    from robots_intel.infrastructure.persistence.tables import Base  # noqa: PLC0415

    check_input_origins(origins, manifest)
    settings = benchmark_settings(
        database_url=f"sqlite+aiosqlite:///{database.as_posix()}",
        export_dir=export_dir.as_posix(),
    )
    container = build_benchmark_container(settings, manifest)
    try:
        async with container.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        plan = plan_origins(origins, source="benchmark")
        watch = Stopwatch()
        # As the CLI calls it: no analysis kept once it is stored (Stage 10 T2).
        result = await container.analyse_run()(plan, container.analysis_options())
        elapsed = watch.seconds
    finally:
        await container.aclose()

    statuses = Counter(str(summary.retrieval_status) for summary in result.summaries)
    return {
        "path": "synchronous (AnalyseRun in-process through BenchmarkContainer)",
        "run_state": str(result.state),
        "origins": len(origins),
        "analysed": len(result.summaries),
        "wall_seconds_in_use_case": elapsed,
        "retrieval_status_counts": dict(sorted(statuses.items())),
        "per_origin": [
            {
                "origin": summary.origin_key,
                "retrieval_status": str(summary.retrieval_status),
                "stop_reason": summary.stop_reason,
            }
            for summary in result.summaries
        ],
        "settings": {
            "allow_private_addresses": settings.retrieval.allow_private_addresses,
            "requests_per_second_per_host": settings.retrieval.requests_per_second_per_host,
            "global_concurrency": settings.retrieval.global_concurrency,
            "discovery_enabled": settings.discovery.enabled,
            "history_enabled": settings.history.enabled,
            "ip_intel_provider": settings.diagnostics.ip_intel_provider,
        },
        "sys_prefix": sys.prefix,
        "executable": sys.executable,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmarks.run_platform")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--exports", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--origin", action="append", default=None, help="default: every manifest origin")
    args = parser.parse_args(argv)

    manifest = FleetManifest.read(args.manifest)
    origins = tuple(args.origin) if args.origin else manifest.origins
    outcome = asyncio.run(run(manifest, origins, args.database, args.exports))
    args.out.write_text(json.dumps(outcome, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
