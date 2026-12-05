"""The command line.

``robots-intel analyse <url>...`` is the thin slice end to end: normalise the
input, derive the origin, request exactly one URL, validate the body, parse it
losslessly, match the rules, store the evidence, and write a JSON report.

Design points worth stating, because each one is a decision rather than a
default:

* **argparse, not a CLI framework.** One command and a handful of flags do not
  justify a dependency, and a dependency here would need an ADR.
* **The summary goes to stdout, the report to a file or to stdout.** Piping
  ``--output -`` into ``jq`` must produce JSON and nothing else, so when the
  report goes to stdout the human summary goes to stderr.
* **The exit code is the honest answer, not "did the program run".** Zero only
  when every origin's rules were actually read. An origin that answered with a
  challenge is a failure of the task even though nothing crashed, and a script
  that treats a green exit as "I have the policy" must not be misled.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Final

from robots_intel.application.inputs import InputPlan, plan_origins
from robots_intel.application.use_cases.analyse_run import RunResult
from robots_intel.config import Settings
from robots_intel.domain.errors import ConfigurationError, DomainError
from robots_intel.domain.status import ParserProfile
from robots_intel.infrastructure.reporting.json_report import render_json
from robots_intel.interfaces.composition import Container, build_container

__all__ = ["build_parser", "main"]

EXIT_OK: Final = 0
EXIT_INCOMPLETE: Final = 1
"""The run finished but at least one origin's rules could not be read."""
EXIT_NO_INPUT: Final = 2
EXIT_CONFIGURATION: Final = 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="robots-intel",
        description=(
            "Analyse the robots.txt of one or more origins. This tool requests only "
            "<origin>/robots.txt and never any other page of a site."
        ),
        epilog=(
            "Exit codes: 0 every origin's rules were read; 1 at least one could not be; "
            "2 no usable input; 3 the configuration was refused."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    analyse = sub.add_parser(
        "analyse",
        help="analyse one or more origins",
        description="Retrieve and analyse <origin>/robots.txt for each input.",
    )
    analyse.add_argument(
        "urls",
        nargs="*",
        help="origins or URLs. A path, query or fragment is dropped: only /robots.txt is requested.",
    )
    analyse.add_argument(
        "--input",
        type=Path,
        metavar="FILE",
        help="read one input per line from FILE. Blank lines and lines starting with # are skipped.",
    )
    analyse.add_argument(
        "--agent",
        action="append",
        default=None,
        metavar="TOKEN",
        help="a crawler product token to report on. Repeatable. Defaults to '*'.",
    )
    analyse.add_argument(
        "--path",
        action="append",
        default=None,
        metavar="PATH",
        help=(
            "a path to test against the rules. Repeatable. These are matched against the file; "
            "they are never requested."
        ),
    )
    analyse.add_argument(
        "--profile",
        choices=[str(profile) for profile in ParserProfile],
        default=None,
        help="which crawler's documented interpretation to apply. Defaults to rfc9309.",
    )
    analyse.add_argument(
        "--output",
        metavar="FILE",
        help="write the JSON report to FILE, or to stdout with '-'. Defaults to no report file.",
    )
    analyse.add_argument(
        "--compact",
        action="store_true",
        help="write the JSON report without indentation.",
    )

    sub.add_parser("version", help="print the version and the configured User-Agent")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point. Returns the exit code rather than calling ``sys.exit``.

    Returning the code keeps the whole command testable in-process: a test can
    assert on it without catching ``SystemExit`` and without a subprocess.
    """
    args = build_parser().parse_args(argv)
    try:
        settings = Settings()
    except (ConfigurationError, ValueError) as error:
        print(f"the configuration was refused: {error}", file=sys.stderr)
        return EXIT_CONFIGURATION

    if args.command == "version":
        return _version(settings)
    return asyncio.run(_analyse(args, settings))


# --------------------------------------------------------------------------- #


def _version(settings: Settings) -> int:
    try:
        installed = version("robots-intel")
    except PackageNotFoundError:  # pragma: no cover - only when run from a source tree
        installed = "unknown (not installed)"
    print(f"robots-intel {installed}")
    print(f"user-agent: {settings.retrieval.user_agent}")
    for warning in settings.startup_warnings():
        print(f"warning: {warning}", file=sys.stderr)
    return EXIT_OK


async def _analyse(args: argparse.Namespace, settings: Settings) -> int:
    values = list(args.urls)
    source = "argv"
    if args.input is not None:
        try:
            values = args.input.read_text(encoding="utf-8").splitlines()
        except OSError as error:
            print(f"could not read {args.input}: {error}", file=sys.stderr)
            return EXIT_NO_INPUT
        source = args.input.name

    plan = plan_origins(values, source=source)
    if not plan.resources:
        _report_empty_plan(plan)
        return EXIT_NO_INPUT

    container = build_container(settings)
    try:
        result = await container.analyse_run()(
            plan,
            container.analysis_options(
                agents=tuple(args.agent) if args.agent else ("*",),
                probe_paths=tuple(args.path) if args.path else None,
                profile=ParserProfile(args.profile) if args.profile else None,
            ),
        )
    except DomainError as error:
        print(f"the run stopped: {error}", file=sys.stderr)
        return EXIT_CONFIGURATION
    finally:
        await container.aclose()

    _write_report(args, result, container)
    _print_summary(result, to_stderr=args.output == "-")
    return EXIT_OK if all(analysis.readable for analysis in result.analyses) else EXIT_INCOMPLETE


def _report_empty_plan(plan: InputPlan) -> None:
    print("no usable input.", file=sys.stderr)
    for rejected in plan.rejected:
        print(f"  {rejected.provenance.describe()}: {rejected.reason}", file=sys.stderr)


def _write_report(args: argparse.Namespace, result: RunResult, container: Container) -> None:
    if not args.output:
        return
    payload = render_json(
        result,
        generated_at=container.clock.now().isoformat(),
        indent=None if args.compact else 2,
    )
    if args.output == "-":
        sys.stdout.buffer.write(payload)
        sys.stdout.buffer.write(b"\n")
        return
    destination = Path(args.output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(payload)
    print(f"report written to {destination}", file=sys.stderr)


def _print_summary(result: RunResult, *, to_stderr: bool) -> None:
    """One line per origin, then the totals.

    Each line carries the retrieval status *and* the effective policy, because
    either one alone is misleading: "404" does not say what a crawler should
    do, and "full_allow" does not say why.
    """
    stream = sys.stderr if to_stderr else sys.stdout
    print(f"run {result.run_id}: {result.plan.describe()}", file=stream)
    for analysis in result.analyses:
        verdicts = ", ".join(f"{agent.token}={agent.verdict}" for agent in analysis.agents)
        detail = f" [{verdicts}]" if verdicts else ""
        print(
            f"  {analysis.resource.origin.key}: {analysis.retrieval_status}"
            f" -> {analysis.policy_status}{detail}",
            file=stream,
        )
        for warning in analysis.warnings:
            where = f"line {warning.line}" if warning.line is not None else "file"
            print(f"      {warning.severity} {warning.code} ({where}): {warning.message}", file=stream)
        if not analysis.readable:
            print(
                "      the rules were not read, so no verdict here is permission to crawl",
                file=stream,
            )
    readable = sum(1 for analysis in result.analyses if analysis.readable)
    print(
        f"{readable} of {len(result.analyses)} origin(s) had their rules read; state {result.state}",
        file=stream,
    )
    for rejected in result.plan.rejected:
        print(f"rejected {rejected.provenance.describe()}: {rejected.reason}", file=stream)


if __name__ == "__main__":  # pragma: no cover - module entry point
    raise SystemExit(main())
