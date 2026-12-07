"""``python -m benchmarks``: the ``bench`` command (§12).

Subcommands: ``smoke`` (P1) and ``nocrawl`` (P2, the §11.3 report from the
fixture servers' request logs). The adapter benchmark (P5) and the performance
benchmark (P6) are added as subcommands in their own phases.
Every run writes its evidence to ``var/bench/<UTC time>-<name>/`` (git-ignored).
Results are fixture results; nothing here makes a live request.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from benchmarks.memory import DEFAULT_INTERVAL_SECONDS
from benchmarks.nocrawl import run_nocrawl_report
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
    nocrawl = sub.add_parser("nocrawl", help="the section 11.3 report from the fixture request logs")
    nocrawl.add_argument("--evidence-dir", type=Path, default=None, help="default: var/bench")
    nocrawl.add_argument("--report", type=Path, default=None, help="also write the Markdown report here")
    arguments = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(arguments or ["smoke"])

    if args.benchmark == "nocrawl":
        return _nocrawl(args.evidence_dir, args.report, arguments)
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


def _nocrawl(evidence_dir: Path | None, report: Path | None, arguments: list[str]) -> int:
    run_dir, summary, jobs = run_nocrawl_report(
        out=evidence_dir, report=report, command=("python", "-m", "benchmarks", *arguments)
    )
    print(f"evidence: {run_dir}")
    for job in jobs:
        print(f"  job {job['name']}: exit code {job['exit_code']}")
    print(f"  tests: {summary.tests} {dict(summary.outcomes)}")
    for name, ok in summary.checks.items():
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    print("nocrawl:", "passed" if summary.passed else "FAILED")
    return 0 if summary.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
