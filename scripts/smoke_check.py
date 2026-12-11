"""Does a built application actually answer?

The gate for Stage 4 is that ``/healthz`` and ``/readyz`` answer on a clean
checkout. A unit test with a mounted app is not quite that claim: this runs the
real lifespan, which builds the real composition root against the configured
database, and prints what it got so the output is evidence rather than an
assertion that passed silently.

Run after ``alembic upgrade head``, or it will correctly report that the schema
is not at head.

PowerShell:

    uv run alembic upgrade head
    uv run python scripts/smoke_check.py
"""

from __future__ import annotations

import argparse
import json
import sys

from fastapi import status
from fastapi.testclient import TestClient

from robots_intel.config import DatabaseSettings, Settings
from robots_intel.interfaces.api.app import create_app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database-url",
        default=None,
        help="Override the configured database URL (defaults to the environment).",
    )
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="Exit non-zero unless /readyz reports ready. Used by CI.",
    )
    args = parser.parse_args(argv)

    settings = Settings(
        environment="ci",
        database=DatabaseSettings(url=args.database_url) if args.database_url else DatabaseSettings(),
    )

    with TestClient(create_app(settings=settings), client=("127.0.0.1", 50000)) as client:
        health = client.get("/healthz")
        ready = client.get("/readyz")
        metrics = client.get("/metrics")

    print(f"GET /healthz  -> {health.status_code} {health.text}")
    print(f"GET /readyz   -> {ready.status_code} {json.dumps(ready.json(), indent=2)}")
    print(f"GET /metrics  -> {metrics.status_code} ({len(metrics.text)} bytes)")

    problems: list[str] = []
    if health.status_code != status.HTTP_200_OK:
        problems.append(f"/healthz answered {health.status_code}")
    if ready.status_code not in {status.HTTP_200_OK, status.HTTP_503_SERVICE_UNAVAILABLE}:
        problems.append(f"/readyz answered {ready.status_code}, which is neither ready nor unready")
    if metrics.status_code != status.HTTP_200_OK:
        problems.append(f"/metrics answered {metrics.status_code}")
    if args.require_ready and not ready.json()["ready"]:
        problems.append(f"/readyz is not ready: {ready.json()['warnings']}")

    for problem in problems:
        print(f"FAIL: {problem}", file=sys.stderr)
    if problems:
        return 1
    print("OK: the application answered on all three operational routes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
