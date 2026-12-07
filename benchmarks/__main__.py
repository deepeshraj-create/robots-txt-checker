"""``python -m benchmarks``: the ``bench`` command (§12).

Subcommands: ``smoke`` (P1), ``nocrawl`` (P2, the §11.3 report from the
fixture servers' request logs), ``security`` (P3, the §11.5 summary) and
``cloudflare`` (P4, the §11.2 report over the labelled corpus) and
``adapters`` (P5, the §11.1 adapter benchmark) and ``performance`` (P6, the
§11.4 1,000-origin benchmark against the §8 targets).
Every run writes its evidence to ``var/bench/<UTC time>-<name>/`` (git-ignored).
Results are fixture results; nothing here makes a live request.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from benchmarks.adapters import run_adapter_benchmark
from benchmarks.cloudflare import run_cloudflare_report
from benchmarks.memory import DEFAULT_INTERVAL_SECONDS
from benchmarks.nocrawl import run_nocrawl_report
from benchmarks.performance import RUNS, rerender, run_performance_benchmark
from benchmarks.security import run_security_report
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
    security = sub.add_parser("security", help="the section 11.5 security summary (never runs pip-audit)")
    security.add_argument("--evidence-dir", type=Path, default=None, help="default: var/bench")
    security.add_argument("--report", type=Path, default=None, help="also write the Markdown report here")
    security.add_argument(
        "--pip-audit-json",
        type=Path,
        default=Path("docs/reports/evidence/pip_audit.json"),
        help="the JSON written by the one approved online pip-audit run",
    )
    security.add_argument(
        "--pip-audit-meta",
        type=Path,
        default=Path("docs/reports/evidence/pip_audit.meta.json"),
        help="how and when that run happened",
    )
    cloudflare = sub.add_parser("cloudflare", help="the section 11.2 report over the labelled corpus")
    cloudflare.add_argument("--evidence-dir", type=Path, default=None, help="default: var/bench")
    cloudflare.add_argument("--report", type=Path, default=None, help="also write the Markdown report here")
    cloudflare.add_argument(
        "--results",
        type=Path,
        default=Path("docs/reports/evidence/cloudflare_results.jsonl"),
        help="per-sample results, published beside the report",
    )
    adapters = sub.add_parser(
        "adapters", help="the section 11.1 adapter benchmark over the fixture scenarios"
    )
    adapters.add_argument("--evidence-dir", type=Path, default=None, help="default: var/bench")
    adapters.add_argument("--report", type=Path, default=None, help="also write the Markdown report here")
    adapters.add_argument(
        "--fetches",
        type=Path,
        default=Path("docs/reports/evidence/adapter_fetches.jsonl"),
        help="per-fetch rows, published beside the report (with adapter_trees.json)",
    )
    performance = sub.add_parser("performance", help="the section 11.4 benchmark: 1,000 origins, both paths")
    performance.add_argument("--evidence-dir", type=Path, default=None, help="default: var/bench")
    performance.add_argument("--report", type=Path, default=None, help="also write the Markdown report here")
    performance.add_argument(
        "--summary",
        type=Path,
        default=Path("docs/reports/evidence/performance_summary.json"),
        help="the run summary, published beside the report",
    )
    performance.add_argument("--runs", type=int, default=RUNS, help="runs per path and mix (3 decide T1/T2)")
    performance.add_argument(
        "--rerender",
        type=Path,
        default=None,
        help="re-derive the verdicts and the report from this run directory's summary.json; runs nothing",
    )
    arguments = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(arguments or ["smoke"])

    if args.benchmark == "security":
        return _security(args, arguments)
    if args.benchmark == "cloudflare":
        return _cloudflare(args, arguments)
    if args.benchmark == "adapters":
        return _adapters(args, arguments)
    if args.benchmark == "performance":
        return _performance(args, arguments)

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


def _security(args: argparse.Namespace, arguments: list[str]) -> int:
    meta_path: Path = args.pip_audit_meta
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    run_dir, summary = run_security_report(
        out=args.evidence_dir,
        report=args.report,
        pip_audit_json=args.pip_audit_json,
        pip_audit_meta=meta,
        command=("python", "-m", "benchmarks", *arguments),
    )
    print(f"evidence: {run_dir}")
    checks = summary["checks"]
    if not isinstance(checks, dict):
        raise TypeError("checks")
    for name, ok in checks.items():
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    print("security:", "all checks pass" if summary["passed"] else "NOT ALL CHECKS PASS")
    return 0 if summary["passed"] else 1


def _cloudflare(args: argparse.Namespace, arguments: list[str]) -> int:
    run_dir, summary = run_cloudflare_report(
        out=args.evidence_dir,
        report=args.report,
        evidence=args.results,
        command=("python", "-m", "benchmarks", *arguments),
    )
    print(f"evidence: {run_dir}")
    checks = summary["checks"]
    if not isinstance(checks, dict):
        raise TypeError("checks")
    for name, ok in checks.items():
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    for key in ("challenge_accuracy", "detection_accuracy", "provider_accuracy", "ladder_offline_agreement"):
        print(f"  {key}: {summary[key]}")
    print("cloudflare:", "all hard checks pass" if summary["passed"] else "NOT ALL HARD CHECKS PASS")
    return 0 if summary["passed"] else 1


def _adapters(args: argparse.Namespace, arguments: list[str]) -> int:
    run_dir, summary = run_adapter_benchmark(
        out=args.evidence_dir,
        report=args.report,
        evidence=args.fetches,
        command=("python", "-m", "benchmarks", *arguments),
    )
    print(f"evidence: {run_dir}")
    checks = summary["checks"]
    verdicts = summary["verdicts"]
    if not isinstance(checks, dict) or not isinstance(verdicts, dict):
        raise TypeError("summary")
    for name, ok in checks.items():
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    for name, item in verdicts.items():
        print(f"  verdict {name}: {item}")
    print("adapters:", "all checks pass" if summary["passed"] else "NOT ALL CHECKS PASS")
    return 0 if summary["passed"] else 1


def _performance(args: argparse.Namespace, arguments: list[str]) -> int:
    if args.rerender is not None:
        run_dir = args.rerender.resolve()
        summary = rerender(run_dir, report=args.report, evidence=args.summary)
    else:
        run_dir, summary = run_performance_benchmark(
            out=args.evidence_dir,
            report=args.report,
            evidence=args.summary,
            command=("python", "-m", "benchmarks", *arguments),
            runs=args.runs,
            progress=lambda line: print(line, flush=True),
        )
    print(f"evidence: {run_dir}")
    targets = summary["targets"]
    invariants = summary["invariants"]
    if not isinstance(targets, dict) or not isinstance(invariants, dict):
        raise TypeError("summary")
    for name, item in targets.items():
        print(f"  {name}: {item}")
    for name, ok in invariants.items():
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    # Exit 0 when the benchmark ran and every invariant held; a missed or unmeasured target is a
    # result for the report, not a harness failure.
    return 0 if summary["invariants_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
