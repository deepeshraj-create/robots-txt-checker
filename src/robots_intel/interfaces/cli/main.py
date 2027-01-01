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
import io
import sys
from collections.abc import Sequence
from dataclasses import replace
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Final, TextIO

from robots_intel.application.inputs import InputPlan, plan_origins
from robots_intel.application.use_cases.analyse_origin import OriginAnalysis
from robots_intel.application.use_cases.analyse_run import CompletedOrigin, RunResult
from robots_intel.application.use_cases.collect_history import HistoryOptions, HistoryOutcome
from robots_intel.application.use_cases.discover_hosts import DiscoveryOptions, DiscoveryOutcome
from robots_intel.application.use_cases.history_changes import HistoryChanges
from robots_intel.config import Settings
from robots_intel.domain.errors import ConfigurationError, DomainError
from robots_intel.domain.status import AdapterName, DiscoveryStatus, HistoricalStatus, ParserProfile
from robots_intel.infrastructure.reporting.json_report import ReportStream
from robots_intel.infrastructure.retrieval.browser import BrowserRetrievalAdapter
from robots_intel.infrastructure.retrieval.browser_selftest import run_browser_selftest
from robots_intel.interfaces.composition import Container, build_container

__all__ = ["build_parser", "main"]

EXTRA_ADAPTERS: Final = ("curl_cffi", "playwright", "camoufox")
"""The rungs above plain HTTP, each on unless the configuration turns it off (ADR 0036)."""
VARIANTS: Final = ("http", "www", "port")
SOURCES: Final = ("ct", "cc")
ARCHIVES: Final = ("wayback", "cc")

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
    analyse.add_argument(
        "--adapter",
        action="append",
        choices=list(EXTRA_ADAPTERS),
        default=None,
        metavar="NAME",
        help=(
            "limit this run to http plus the rungs named here. Repeatable. Without it the run uses "
            "the configured ladder: all four rungs, unless one is turned off. The ladder escalates "
            "only when the server gave no answer at all, and never after a refusal."
        ),
    )

    analyse.add_argument(
        "--discover",
        action="store_true",
        help=(
            "record hosts named by Sitemap:/Host: lines and redirects, and analyse the root "
            "robots.txt of those at or above the confidence threshold. One hop; nothing else "
            "is requested."
        ),
    )
    analyse.add_argument(
        "--source",
        action="append",
        choices=list(SOURCES),
        default=None,
        metavar="NAME",
        help=(
            "also ask a third-party evidence source about each input's domain: ct "
            "(Certificate Transparency, crt.sh) or cc (Common Crawl index, robots.txt records "
            "only). Repeatable. Implies --discover. The site itself is not contacted."
        ),
    )
    analyse.add_argument(
        "--variant",
        action="append",
        choices=list(VARIANTS),
        default=None,
        metavar="KIND",
        help="also analyse a configured variant: http (the other scheme), www, port. Repeatable.",
    )
    analyse.add_argument(
        "--history",
        action="store_true",
        help=(
            "also ask the archives for past copies of each input's root robots.txt, store a "
            "sample, and print the per-bot timeline. Only the archives' servers are asked."
        ),
    )
    analyse.add_argument(
        "--archive",
        action="append",
        choices=list(ARCHIVES),
        default=None,
        metavar="NAME",
        help=(
            "which archive to ask: wayback (Wayback CDX and replay) or cc (Common Crawl "
            "robots.txt records). Repeatable; replaces the configured choice. Implies --history."
        ),
    )
    analyse.add_argument(
        "--max-snapshots",
        type=int,
        default=None,
        metavar="N",
        help="keep at most N archived versions per origin, sampled evenly over time",
    )

    serve = sub.add_parser(
        "serve",
        help="start the API and dashboard on the configured server.host and server.port",
        description=(
            "Start the API and dashboard with uvicorn on server.host:server.port (default "
            "127.0.0.1:8000). There is no --host flag on purpose: the address comes only from "
            "the validated setting, so a non-loopback bind needs server.allow_remote_bind=true "
            "and server.api_key, or the command refuses to start (ADR 0005, open issue 46)."
        ),
    )
    serve.add_argument("--reload", action="store_true", help="reload on source changes (development)")

    sub.add_parser("version", help="print the version and the configured User-Agent")
    sub.add_parser(
        "egress",
        help=(
            "report the egress region check (ADR 0030): VPN tunnel interfaces on this machine and, "
            "if egress.required_country is set, the provider's country for diagnostics.egress_ip. "
            "Exit 1 when a requirement is not verified. Changes nothing."
        ),
    )
    adapters = sub.add_parser("adapters", help="report which retrieval adapters are usable here")
    adapters.add_argument(
        "--selftest",
        action="store_true",
        help=(
            "also run each launchable browser through the JavaScript self-test, against a probe "
            "site this command serves on 127.0.0.1. No origin is contacted."
        ),
    )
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

    simple = _simple_command(args, settings)
    if simple is not None:
        return simple
    try:
        settings = _with_adapters(settings, args.adapter)
    except (ConfigurationError, ValueError) as error:
        print(f"the configuration was refused: {error}", file=sys.stderr)
        return EXIT_CONFIGURATION
    return asyncio.run(_analyse(args, settings))


# --------------------------------------------------------------------------- #


def _simple_command(args: argparse.Namespace, settings: Settings) -> int | None:
    """The commands that take the settings as they are; ``None`` for ``analyse``."""
    if args.command == "serve":
        return _serve(settings, reload=args.reload)
    if args.command == "version":
        return _version(settings)
    if args.command == "egress":
        return asyncio.run(_egress(settings))
    if args.command == "adapters":
        return asyncio.run(_adapters(settings, selftest=args.selftest))
    return None


def _serve(settings: Settings, *, reload: bool) -> int:
    """Bind exactly the validated ``server.host`` and ``server.port``.

    ``Settings()`` has already refused a non-loopback host without ``allow_remote_bind``
    and a key, so a bad address never reaches uvicorn (open issue 46).
    """
    import uvicorn  # noqa: PLC0415 - only this command needs the server

    uvicorn.run(
        "robots_intel.interfaces.api.app:create_app",
        factory=True,
        host=settings.server.host,
        port=settings.server.port,
        reload=reload,
        # The remote-access guard trusts only the TCP peer. Uvicorn's proxy-header middleware
        # would rewrite that peer from X-Forwarded-For for any host in FORWARDED_ALLOW_IPS,
        # so a spoofed header could make a remote client look local (issue 46).
        proxy_headers=False,
        server_header=False,
    )
    return 0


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


def _with_adapters(settings: Settings, names: Sequence[str] | None) -> Settings:
    """``--adapter`` chooses the rungs above http for this run only, replacing the configured ones.

    A copy rather than a mutation: ``Settings`` is the one place the
    environment is read, and a command-line flag that edited it in place would
    make "what was this run configured with" unanswerable afterwards.
    """
    if not names:
        return settings
    chosen = set(names)
    return settings.model_copy(
        update={
            "retrieval": settings.retrieval.model_copy(
                update={
                    "enable_curl_cffi": "curl_cffi" in chosen,
                    "enable_playwright": "playwright" in chosen,
                    "enable_camoufox": "camoufox" in chosen,
                }
            )
        }
    )


async def _egress(settings: Settings) -> int:
    """The egress check as a run would see it, asked afresh. Reads; never connects anything."""
    container = build_container(settings)
    try:
        report = await container.check_egress()(fresh=True)
    finally:
        await container.aclose()
    print(f"egress: {report.status} ({report.reason})")
    print(
        f"  required country: {report.required_country or 'none'}; require tunnel: "
        f"{'yes' if settings.egress.require_tunnel else 'no'}"
    )
    if report.observed_country is not None:
        print(
            f"  provider {report.provider} places the configured egress address in {report.observed_country}"
        )
    if report.tunnels is None:
        print("  VPN interfaces: could not be read on this machine")
    elif not report.tunnels:
        print("  VPN interfaces: none found")
    for tunnel in report.tunnels or ():
        print(f"  VPN interface: {tunnel.name} ({tunnel.description}): {'up' if tunnel.up else 'down'}")
    return EXIT_OK if report.allows_requests else EXIT_INCOMPLETE


async def _adapters(settings: Settings, *, selftest: bool = False) -> int:
    """What is usable here, asked of each adapter rather than assumed.

    Prints every rung the ladder knows, not only the ones this configuration
    enables, and says which are off. The question this answers is "would
    Camoufox work here", so a rung somebody turned off is reported too.

    A browser rung is also *launched*, because this host is the reason that
    distinction exists: Camoufox's build is installed, passes every
    availability check, and does not start. An availability line alone would
    report it as fine. The launch is skipped for the other rungs, whose
    ``health()`` self-test needs a fixture server to aim at and would
    otherwise print a misleading failure.
    """
    enabled = {
        AdapterName.HTTP: True,
        AdapterName.CURL_CFFI: settings.retrieval.enable_curl_cffi,
        AdapterName.PLAYWRIGHT: settings.retrieval.enable_playwright,
        AdapterName.CAMOUFOX: settings.retrieval.enable_camoufox,
    }
    container = build_container(_with_adapters(settings, EXTRA_ADAPTERS))
    try:
        for adapter in container.retrieval_ladder().adapters:
            availability = await adapter.availability()
            state = "usable" if availability.usable else "UNUSABLE"
            print(f"{adapter.name}: {state} ({availability.version or 'unknown version'})")
            if not enabled[adapter.name]:
                print(f"  off in this configuration: pass --adapter {adapter.name} to use it for one run")
            if availability.browser_path:
                print(f"  browser: {availability.browser_path}")
            if availability.reason:
                print(f"  reason: {availability.reason}")
            if availability.install_hint:
                print(f"  hint: {availability.install_hint}")
            if availability.browser_present:
                health = await adapter.health()
                verdict = "launches" if health.healthy else "WILL NOT LAUNCH"
                print(f"  launch: {verdict} - {health.detail}")
                if selftest and health.healthy and isinstance(adapter, BrowserRetrievalAdapter):
                    await _print_selftest(adapter, settings)
    finally:
        await container.aclose()
    return EXIT_OK


async def _print_selftest(adapter: BrowserRetrievalAdapter, settings: Settings) -> None:
    """CF-23: the browser's JavaScript capability, measured on loopback only."""
    result = await run_browser_selftest(adapter.engine, user_agent=settings.retrieval.user_agent)
    print(f"  selftest: {result.category.value} (browser {result.browser_version or 'unknown'})")
    for page, report in result.pages.items():
        print(f"    {page}: {report.category.value}")
    if result.outside_requests:  # pragma: no cover - the route handler aborts them; reported if ever seen
        print(f"    requests outside the probe site, aborted: {len(result.outside_requests)}")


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
    # Each origin is described as it is stored and then let go (Stage 10 T2):
    # its summary lines into a buffer, its report block into a spool file.
    # Both are written only after the run, so a stopped run prints what it
    # always did, and a report is never left half-written.
    lines = io.StringIO()
    spool_errors: list[OSError] = []
    with ReportStream(indent=None if args.compact else 2) as report:

        def describe(done: CompletedOrigin) -> None:
            _print_origin(done, lines)
            if args.output and not spool_errors:
                # A full disk must not stop the run half-way: it is raised
                # after the run is closed, where a report error always surfaced.
                try:
                    report.add(
                        done.analysis, done.origin_id, done.discovery, done.history, done.history_changes
                    )
                except OSError as error:
                    spool_errors.append(error)

        try:
            result = await container.analyse_run()(
                plan,
                container.analysis_options(
                    agents=tuple(args.agent) if args.agent else ("*",),
                    probe_paths=tuple(args.path) if args.path else None,
                    profile=ParserProfile(args.profile) if args.profile else None,
                ),
                discovery=_discovery_options(args, container),
                history=_history_options(args, container),
                consumer=describe,
            )
        except DomainError as error:
            print(f"the run stopped: {error}", file=sys.stderr)
            return EXIT_CONFIGURATION
        finally:
            await container.aclose()

        if spool_errors:
            raise spool_errors[0]
        _write_report(args, result, container, report)
    _print_summary(result, lines.getvalue(), to_stderr=args.output == "-")
    return EXIT_OK if all(summary.readable for summary in result.input_summaries) else EXIT_INCOMPLETE


def _discovery_options(args: argparse.Namespace, container: Container) -> DiscoveryOptions:
    """Configuration, with ``--discover`` and ``--variant`` switching parts on for this run."""
    configured = container.discovery_options()
    variants = set(args.variant or ())
    sources = set(args.source or ())
    if not args.discover and not variants and not sources:
        return configured
    return replace(
        configured,
        enabled=True,
        certificate_transparency=configured.certificate_transparency or "ct" in sources,
        common_crawl_index=configured.common_crawl_index or "cc" in sources,
        scheme_variant=configured.scheme_variant or "http" in variants,
        www_variant=configured.www_variant or "www" in variants,
        default_port_variant=configured.default_port_variant or "port" in variants,
    )


def _history_options(args: argparse.Namespace, container: Container) -> HistoryOptions:
    """Configuration, with ``--history``, ``--archive`` and ``--max-snapshots`` for this run."""
    configured = container.history_options()
    archives = set(args.archive or ())
    if args.max_snapshots is not None:
        configured = replace(configured, max_snapshots=max(1, args.max_snapshots))
    if not args.history and not archives:
        return configured
    if not archives:
        return replace(configured, enabled=True)
    return replace(configured, enabled=True, wayback="wayback" in archives, common_crawl="cc" in archives)


def _print_catalogue(analysis: OriginAnalysis, stream: TextIO) -> None:
    """The catalogued bots grouped by verdict: names for any restriction, a count for the rest."""
    if not analysis.bots:
        return
    by_verdict: dict[str, list[str]] = {}
    for policy in analysis.bots:
        by_verdict.setdefault(str(policy.verdict), []).append(policy.bot.token)
    parts = []
    for verdict, tokens in sorted(by_verdict.items()):
        named = ", ".join(tokens)
        parts.append(f"{verdict} {len(tokens)}" if verdict == "allowed" else f"{verdict}: {named}")
    unverified = sum(1 for policy in analysis.bots if not policy.bot.verified)
    note = f", {unverified} entries unverified" if unverified else ""
    print(f"      catalogue ({len(analysis.bots)} bots{note}): {'; '.join(parts)}", file=stream)


def _print_history(outcome: HistoryOutcome | None, changes: HistoryChanges | None, stream: TextIO) -> None:
    if outcome is None or (outcome.status is HistoricalStatus.NOT_REQUESTED and not outcome.archives):
        return
    print(f"      history: {outcome.status}, {len(outcome.snapshots)} snapshot(s) kept", file=stream)
    for report in outcome.archives:
        state = report.unavailable_reason or f"{report.kept} of {report.captures_seen} capture(s) kept"
        errors = f", {report.fetch_errors} not fetched" if report.fetch_errors else ""
        print(f"      archive {report.archive}: {state}{errors}", file=stream)
    if changes is None:
        return
    for periods in changes.timelines.values():
        for period in periods:
            print(f"      timeline: {period.describe()}", file=stream)
    if changes.unreadable:
        print(f"      {changes.unreadable} version(s) were not a readable robots.txt", file=stream)


def _report_empty_plan(plan: InputPlan) -> None:
    print("no usable input.", file=sys.stderr)
    for rejected in plan.rejected:
        print(f"  {rejected.provenance.describe()}: {rejected.reason}", file=sys.stderr)


def _write_report(
    args: argparse.Namespace, result: RunResult, container: Container, report: ReportStream
) -> None:
    if not args.output:
        return
    generated_at = container.clock.now().isoformat()
    if args.output == "-":
        report.write(result, sys.stdout.buffer, generated_at=generated_at)
        sys.stdout.buffer.write(b"\n")
        return
    destination = Path(args.output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    report.write_file(result, destination, generated_at=generated_at)
    print(f"report written to {destination}", file=sys.stderr)


def _print_diagnosis(analysis: OriginAnalysis, stream: TextIO) -> None:
    """The Master Agent's conclusion in two lines, when something failed or a defect showed."""
    result = analysis.diagnosis
    if result is None:
        return
    root = result.diagnosis.root_cause
    if root is not None:
        cause = f"{root.cause} ({root.score:.2f})" if root.is_confident else f"unknown: {root.reason}"
        print(f"      diagnosis: {cause}", file=stream)
    if result.plan is not None:
        first = result.plan.recommendations[0]
        print(f"      next: {first.action} - {first.next_step}", file=stream)
    for found in result.diagnosis.defects:
        print(f"      defect: {found.defect} ({found.evidence})", file=stream)


def _print_discovery(outcome: DiscoveryOutcome | None, stream: TextIO) -> None:
    if outcome is None or outcome.status is DiscoveryStatus.NOT_REQUESTED:
        return
    for host in outcome.hosts:
        print(f"      discovered: {host.host} ({host.source}, {host.confidence:.2f})", file=stream)
    for planned in outcome.plan.planned:
        print(f"      analysing too: {planned.resource.origin.key}", file=stream)
    for key, reason in outcome.plan.not_analysed:
        print(f"      not analysed: {key} - {reason}", file=stream)
    for candidate in outcome.candidates:
        print(f"      candidate, not fetched: {candidate.url}", file=stream)
    for report in outcome.sources:
        state = report.unavailable_reason or f"{report.hosts} host(s)"
        print(f"      source {report.source}: {state}", file=stream)


def _print_summary(result: RunResult, origins: str, *, to_stderr: bool) -> None:
    """The run's line, one block per origin (``origins``, from :func:`_print_origin`), the totals."""
    stream = sys.stderr if to_stderr else sys.stdout
    print(f"run {result.run_id}: {result.plan.describe()}", file=stream)
    stream.write(origins)
    print(
        f"{result.readable} of {len(result.summaries)} origin(s) had their rules read; state {result.state}",
        file=stream,
    )
    for rejected in result.plan.rejected:
        print(f"rejected {rejected.provenance.describe()}: {rejected.reason}", file=stream)


def _print_origin(done: CompletedOrigin, stream: TextIO) -> None:
    """One origin's lines of the summary.

    Each line carries the retrieval status *and* the effective policy, because
    either one alone is misleading: "404" does not say what a crawler should
    do, and "full_allow" does not say why.
    """
    analysis = done.analysis
    verdicts = ", ".join(f"{agent.token}={agent.verdict}" for agent in analysis.agents)
    detail = f" [{verdicts}]" if verdicts else ""
    print(
        f"  {analysis.resource.origin.key}: {analysis.retrieval_status} -> {analysis.policy_status}{detail}",
        file=stream,
    )
    if analysis.escalated:
        trail = " -> ".join(f"{attempt.adapter}:{attempt.status}" for attempt in analysis.attempts)
        print(f"      escalated: {trail} ({analysis.stop_reason})", file=stream)
    for skipped in analysis.skipped_adapters:
        print(f"      {skipped.adapter} was not tried: {skipped.reason}", file=stream)
    for warning in analysis.warnings:
        where = f"line {warning.line}" if warning.line is not None else "file"
        print(f"      {warning.severity} {warning.code} ({where}): {warning.message}", file=stream)
    _print_catalogue(analysis, stream)
    _print_diagnosis(analysis, stream)
    _print_discovery(done.discovery, stream)
    _print_history(done.history, done.history_changes, stream)
    if not analysis.readable:
        print(
            "      the rules were not read, so no verdict here is permission to crawl",
            file=stream,
        )


if __name__ == "__main__":  # pragma: no cover - module entry point
    raise SystemExit(main())
