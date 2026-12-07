"""One export of a finished run, as its own measured process (Stage 10 P6, T7).

Started inside a Windows Job Object after the queued run has closed, so the
export's time and memory are its own: the production ``ExportRun`` use case,
the one the API's ``POST /runs/{run_id}/exports`` calls, through
``BenchmarkContainer``. An export reads storage only; nothing is fetched.

    python -m benchmarks.run_export --manifest m.json --database run.db \\
        --exports exports --run-id RUN --format json --out export.json
"""

from __future__ import annotations

from benchmarks.memory import wait_for_go

if __name__ == "__main__":
    wait_for_go()

import argparse
import asyncio
import json
from collections.abc import Sequence
from pathlib import Path

from benchmarks.fleet import FleetManifest
from benchmarks.isolation import benchmark_settings, build_benchmark_container
from benchmarks.timing import Stopwatch

__all__ = ["export", "main"]


async def export(
    manifest: FleetManifest, database: Path, exports: Path, run_id: str, report_format: str
) -> dict[str, object]:
    from robots_intel.application.use_cases.export_run import ExportOptions  # noqa: PLC0415

    settings = benchmark_settings(
        database_url=f"sqlite+aiosqlite:///{database.as_posix()}",
        export_dir=exports.as_posix(),
    )
    container = build_benchmark_container(settings, manifest)
    try:
        watch = Stopwatch()
        record = await container.export_run()(run_id, report_format, ExportOptions())
        seconds = watch.seconds
    finally:
        await container.aclose()
    if record is None:
        msg = f"no run {run_id}"
        raise ValueError(msg)
    return {
        "format": report_format,
        "seconds_in_use_case": seconds,
        "size_bytes": record.size_bytes,
        "export_id": record.export_id,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmarks.run_export")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--exports", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--format", required=True, choices=("json", "csv", "xlsx", "txt"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    outcome = asyncio.run(
        export(FleetManifest.read(args.manifest), args.database, args.exports, args.run_id, args.format)
    )
    args.out.write_text(json.dumps(outcome, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
