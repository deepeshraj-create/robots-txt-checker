"""Write ``docs/api/report.schema.json``, the JSON Schema of the JSON report (Stage 9c).

Generated from ``infrastructure/reporting/report_schema.py`` so its enums follow
the domain. ``--check`` fails if the committed file is out of date.

PowerShell::

    uv run python scripts/export_report_schema.py
    uv run python scripts/export_report_schema.py --check
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from robots_intel.infrastructure.reporting.report_schema import report_schema

DEFAULT_OUTPUT = Path("docs") / "api" / "report.schema.json"


def render() -> str:
    return json.dumps(report_schema(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export the report JSON Schema.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--check", action="store_true", help="Exit non-zero if the file differs.")
    args = parser.parse_args(argv)
    rendered = render()
    output: Path = args.output
    if args.check:
        current = output.read_bytes().decode("utf-8").replace("\r\n", "\n") if output.exists() else None
        if current != rendered:
            print(f"{output} is out of date. Run: uv run python scripts/export_report_schema.py")
            return 1
        print(f"{output} is up to date.")
        return 0
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(rendered.encode("utf-8"))  # bytes: LF on every platform
    print(f"Wrote {output} ({len(rendered)} bytes).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
