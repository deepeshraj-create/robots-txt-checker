"""Write ``docs/api/openapi.json`` from the FastAPI application.

The document is committed, so a contract change shows up as a diff in review
rather than only at runtime. CI runs this with ``--check``: if the committed
file no longer matches the code, the build fails.

PowerShell::

    uv run python scripts/export_openapi.py
    uv run python scripts/export_openapi.py --check
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from robots_intel.interfaces.api.app import create_app

DEFAULT_OUTPUT = Path("docs") / "api" / "openapi.json"


def render() -> str:
    """The OpenAPI document, sorted and newline-terminated for stable diffs."""
    schema = create_app().openapi()
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export the OpenAPI document.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit non-zero if the file on disk differs; write nothing.",
    )
    args = parser.parse_args(argv)

    rendered = render()
    output: Path = args.output

    if args.check:
        if not output.exists():
            print(f"{output} does not exist. Run: uv run python scripts/export_openapi.py")
            return 1
        current = output.read_text(encoding="utf-8")
        if current != rendered:
            print(f"{output} is out of date with the code. Regenerate and commit it.")
            return 1
        print(f"{output} is up to date.")
        return 0

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(rendered.encode("utf-8"))  # LF on every platform (the repository is eol=lf)
    print(f"Wrote {output} ({len(rendered)} bytes).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
