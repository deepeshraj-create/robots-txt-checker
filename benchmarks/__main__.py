"""``python -m benchmarks``: the ``bench`` command (§12).

Stage 10 P1 provides one benchmark, ``smoke``. The adapter benchmark (P5) and
the performance benchmark (P6) are added as subcommands in their own phases.
Every run writes its evidence to ``var/bench/<UTC time>-<name>/`` (git-ignored).
Results are fixture results; nothing here makes a live request.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from benchmarks.memory import DEFAULT_INTERVAL_SECONDS
from benchmarks.smoke import DEFAULT_ORIGINS, run_smoke


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmarks", description=__doc__)
    sub = parser.add_subparsers(dest="benchmark")
    smoke = sub.add_parser("smoke", help="a few fixture origins end to end, every safeguard checked")
    smoke.add_argument("--origins", type=int, default=DEFAULT_ORIGINS)
    # Not "--out": PowerShell would prefix-match it against -OutVariable and -OutBuffer
    # when it is passed through tasks.ps1.
    smoke.add_argument("--evidence-dir", type=Path, default=None, help="default: var/bench")
    smoke.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_SECONDS)
    arguments = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(arguments or ["smoke"])

    result = run_smoke(
        origins=args.origins,
        out=args.evidence_dir,
        interval=args.interval,
        command=("python", "-m", "benchmarks", *(arguments or ["smoke"])),
    )
    memory = result.summary["memory"]
    print(f"evidence: {result.run_dir}")
    for name, ok in result.checks.items():
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    if isinstance(memory, dict):
        print(
            f"  tree peak RSS: {memory.get('tree_peak_rss_status')} "
            f"{memory.get('tree_peak_rss_bytes')} bytes "
            f"(processes ever in tree: {memory.get('total_processes')})"
        )
    print("smoke:", "passed" if result.passed else "FAILED")
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
