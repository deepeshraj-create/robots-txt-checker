"""The platform under test for the queued path, as its own process (Stage 10 P6, §11.4).

Started by ``benchmarks/performance.py`` inside a Windows Job Object
(``memory.run_in_tree``). After the go line it serves
``create_app(container=BenchmarkContainer)`` with uvicorn: no ``--reload``,
one worker, in this one process (benchmark plan §M.2), with the job worker
running in the app's lifespan (``server.run_worker``). The harness drives it
through the API and creates the stop file when it is done; the server then
shuts down cleanly, draining the worker.

    python -m benchmarks.run_server --manifest m.json --database run.db \\
        --exports exports --port 8765 --stop-file stop --out server.json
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
from benchmarks.isolation import benchmark_settings, build_benchmark_container

__all__ = ["main", "serve"]

STOP_POLL_SECONDS: Final = 0.2


async def serve(
    manifest: FleetManifest, database: Path, exports: Path, port: int, stop_file: Path
) -> dict[str, object]:
    import uvicorn  # noqa: PLC0415

    from robots_intel.interfaces.api.app import create_app  # noqa: PLC0415

    settings = benchmark_settings(
        database_url=f"sqlite+aiosqlite:///{database.as_posix()}",
        export_dir=exports.as_posix(),
        run_worker=True,
    )
    container = build_benchmark_container(settings, manifest)
    app = create_app(container=container)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            access_log=False,
            lifespan="on",
            workers=1,
            reload=False,
        )
    )

    async def watch() -> None:
        # The harness is another process, so a file is the signal; polled off the event loop.
        while not await asyncio.to_thread(stop_file.exists):  # noqa: ASYNC110 - no in-process event to wait on
            await asyncio.sleep(STOP_POLL_SECONDS)
        server.should_exit = True

    started = time.time()
    watcher = asyncio.create_task(watch())
    try:
        await server.serve()
    finally:
        watcher.cancel()
        await container.aclose()
    return {
        "path": "queued (uvicorn, one worker, no reload, create_app(container=BenchmarkContainer))",
        "served_from": started,
        "stopped_at": time.time(),
        "settings": {
            "global_concurrency": settings.retrieval.global_concurrency,
            "requests_per_second_per_host": settings.retrieval.requests_per_second_per_host,
            "allow_private_addresses": settings.retrieval.allow_private_addresses,
            "run_worker": settings.server.run_worker,
            "discovery_enabled": settings.discovery.enabled,
            "history_enabled": settings.history.enabled,
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmarks.run_server")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--exports", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--stop-file", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    outcome = asyncio.run(
        serve(FleetManifest.read(args.manifest), args.database, args.exports, args.port, args.stop_file)
    )
    args.out.write_text(json.dumps(outcome, indent=2), encoding="utf-8")
    print("stopped", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
