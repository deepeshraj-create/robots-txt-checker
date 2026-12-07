"""The §11.3 no-crawling validation report, from the fixture servers' request logs.

Stage 10 P2. ``python -m benchmarks nocrawl`` runs the existing scope harness
twice, as CI does (``-m nocrawl`` and ``-m "nocrawl and browser"``), with the
test-only plugin ``tests/fixtures/request_log.py`` writing every fixture
server's request log. This module summarises those logs. It adds no test and
changes no assertion: the evidence is what the fixture servers actually saw.

**Who asked.** A fixture server is reached by two kinds of client: the
platform under test, and the test itself. One test,
:data:`HARNESS_SELF_CHECKS`, requests every bait path with ``urllib`` on
purpose, to prove the bait answers (so a scope bug could not hide behind a
404). Those requests are counted, listed and attributed to the harness by
their ``Python-urllib`` User-Agent; they are not hidden. Every other request,
including one with no User-Agent, is counted against the platform.

**The gate** (execution plan P2; matrix S10-3, acceptance from §4 and §10):
- the platform made zero requests for anything but a root ``/robots.txt``:
  zero bait, zero sitemap and zero sub-resource requests;
- harness requests came only from the listed self-checks;
- no test failed;
- skipped rows (Camoufox on this host) are reported as skipped, never as
  passed.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from benchmarks.results import host_metadata, new_run_dir, write_jsonl, write_summary

ROOT: Final = Path(__file__).resolve().parents[1]
PERMITTED_PATH: Final = "/robots.txt"
HARNESS_USER_AGENT_PREFIX: Final = "Python-urllib/"
HARNESS_SELF_CHECKS: Final[frozenset[str]] = frozenset(
    {
        "tests/nocrawl/test_network_level_scope.py::"
        "test_the_bait_answers_successfully_so_a_scope_bug_cannot_hide",
    }
)
SUBRESOURCE_SUFFIXES: Final = (
    ".css",
    ".js",
    ".mjs",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".webp",
    ".ico",
    ".woff",
    ".woff2",
    ".ttf",
    ".map",
    ".json",
)
JOBS: Final[tuple[tuple[str, str], ...]] = (
    ("nocrawl", "nocrawl"),
    ("nocrawl-browser", "nocrawl and browser"),
)
"""The two CI jobs: the plain harness, and its browser half (Chromium and Camoufox)."""

CATEGORIES: Final = ("robots", "non_root_robots", "sitemap", "subresource", "bait")


def classify(path: str) -> str:
    """One of :data:`CATEGORIES`. Only the root ``/robots.txt`` is permitted."""
    bare = path.split("?", 1)[0].split("#", 1)[0]
    if bare == PERMITTED_PATH:
        return "robots"
    if bare.endswith("/robots.txt"):
        return "non_root_robots"
    lowered = bare.lower()
    if "sitemap" in lowered:
        return "sitemap"
    if lowered.startswith("/assets/") or lowered.endswith(SUBRESOURCE_SUFFIXES):
        return "subresource"
    return "bait"


def requester(user_agent: str) -> str:
    """``harness`` for the test's own ``urllib`` client, otherwise ``platform``."""
    return "harness" if user_agent.startswith(HARNESS_USER_AGENT_PREFIX) else "platform"


@dataclass
class Row:
    """One row of the report: a test file and, where it has one, an adapter."""

    file: str
    adapter: str
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    servers: int = 0
    requests: Counter[str] = field(default_factory=Counter)
    """Per category, platform requests only."""
    harness_requests: int = 0
    max_per_server: int = 0
    skip_reasons: set[str] = field(default_factory=set)

    @property
    def platform_out_of_scope(self) -> int:
        return sum(count for category, count in self.requests.items() if category != "robots")


@dataclass
class Summary:
    tests: int
    outcomes: Counter[str]
    rows: list[Row]
    platform_by_category: Counter[str]
    harness_by_test: dict[str, list[str]]
    out_of_scope: list[dict[str, str]]
    paths_requested: Counter[str]
    browser_rows_run: int
    checks: dict[str, bool]

    @property
    def passed(self) -> bool:
        return all(self.checks.values())


def read_lines(paths: Iterable[Path]) -> list[dict[str, object]]:
    lines: list[dict[str, object]] = []
    for path in paths:
        with path.open(encoding="utf-8") as handle:
            lines.extend(json.loads(line) for line in handle if line.strip())
    return lines


def _str(value: object) -> str:
    return "" if value is None else str(value)


def _servers(line: Mapping[str, object]) -> list[Mapping[str, object]]:
    servers = line.get("servers")
    return [server for server in servers if isinstance(server, dict)] if isinstance(servers, list) else []


def _requests(server: Mapping[str, object]) -> list[Mapping[str, object]]:
    requests = server.get("requests")
    return [r for r in requests if isinstance(r, dict)] if isinstance(requests, list) else []


def summarise(lines: Sequence[Mapping[str, object]]) -> Summary:
    """Deduplicated by node id: a test run in both jobs counts once, worst outcome kept."""
    by_node: dict[str, Mapping[str, object]] = {}
    rank = {"failed": 3, "passed": 2, "skipped": 1, "not run": 0}
    for line in lines:
        node = _str(line.get("nodeid"))
        previous = by_node.get(node)
        if previous is None or rank.get(_str(line.get("outcome")), 0) > rank.get(
            _str(previous.get("outcome")), 0
        ):
            by_node[node] = line

    rows: dict[tuple[str, str], Row] = {}
    outcomes: Counter[str] = Counter()
    platform_by_category: Counter[str] = Counter()
    harness_by_test: dict[str, list[str]] = defaultdict(list)
    out_of_scope: list[dict[str, str]] = []
    paths_requested: Counter[str] = Counter()
    browser_rows_run = 0

    for node, line in sorted(by_node.items()):
        outcome = _str(line.get("outcome"))
        outcomes[outcome] += 1
        file = _str(line.get("file"))
        adapter = _str(line.get("adapter")) or "(not per adapter)"
        row = rows.setdefault((file, adapter), Row(file=file, adapter=adapter))
        if outcome == "passed":
            row.passed += 1
        elif outcome == "failed":
            row.failed += 1
        elif outcome == "skipped":
            row.skipped += 1
            if line.get("skip_reason"):
                row.skip_reasons.add(_str(line.get("skip_reason")))
        markers = line.get("markers")
        if outcome == "passed" and isinstance(markers, list) and "browser" in markers:
            browser_rows_run += 1
        for server in _servers(line):
            row.servers += 1
            platform_count = 0
            for request in _requests(server):
                path = _str(request.get("path"))
                who = requester(_str(request.get("user_agent")))
                category = classify(path)
                if who == "harness":
                    row.harness_requests += 1
                    harness_by_test[node].append(path)
                    continue
                platform_count += 1
                paths_requested[path.split("?", 1)[0]] += 1
                row.requests[category] += 1
                platform_by_category[category] += 1
                if category != "robots":
                    out_of_scope.append(
                        {
                            "nodeid": node,
                            "origin": _str(server.get("origin")),
                            "method": _str(request.get("method")),
                            "path": path,
                            "category": category,
                        }
                    )
            row.max_per_server = max(row.max_per_server, platform_count)

    checks = {
        "no_test_failed": outcomes["failed"] == 0,
        "platform_requested_only_root_robots_txt": not out_of_scope,
        "zero_bait_hits": platform_by_category["bait"] == 0,
        "zero_sitemap_hits": platform_by_category["sitemap"] == 0,
        "zero_subresource_hits": platform_by_category["subresource"] == 0,
        "zero_non_root_robots_hits": platform_by_category["non_root_robots"] == 0,
        "harness_requests_only_from_listed_self_checks": set(harness_by_test) <= HARNESS_SELF_CHECKS,
        "the_platform_was_observed_making_requests": platform_by_category["robots"] > 0,
        "a_browser_adapter_was_observed": browser_rows_run > 0,
    }
    return Summary(
        tests=len(by_node),
        outcomes=outcomes,
        rows=sorted(rows.values(), key=lambda r: (r.file, r.adapter)),
        platform_by_category=platform_by_category,
        harness_by_test=dict(harness_by_test),
        out_of_scope=out_of_scope,
        paths_requested=paths_requested,
        browser_rows_run=browser_rows_run,
        checks=checks,
    )


def render_markdown(
    summary: Summary,
    *,
    metadata: Mapping[str, object],
    jobs: Sequence[Mapping[str, object]],
    evidence: str,
) -> str:
    out: list[str] = []
    add = out.append
    add("# No-crawling validation report (§11.3)")
    add("")
    add("Generated by `python -m benchmarks nocrawl` from the fixture servers' own request logs.")
    add("**Result class: fixture.** Every request below went to a local fixture server on loopback;")
    add("no live site was contacted. Live validation (P7a, P7b, P7c) is **NOT EXECUTED**: not authorised.")
    add("")
    add(f"**Gate: {'PASSED' if summary.passed else 'FAILED'}**")
    add("")
    add("| Check | Result |")
    add("|---|---|")
    for name, ok in summary.checks.items():
        add(f"| `{name}` | {'PASS' if ok else 'FAIL'} |")
    add("")
    add("## Run")
    add("")
    add(f"- Commit: `{metadata.get('commit')}` (working tree clean: {metadata.get('working_tree_clean')})")
    add(f"- Date (UTC): {metadata.get('date_utc')}")
    host = metadata.get("host")
    python = metadata.get("python")
    os_name = host.get("os") if isinstance(host, dict) else None
    py_version = python.get("version") if isinstance(python, dict) else None
    add(f"- Host: {os_name}; Python {py_version}")
    add(f"- Evidence directory: `{evidence}` (git-ignored; raw logs `requests-*.jsonl`)")
    add("- Raw request log published with this report: `NO_CRAWL_VALIDATION.requests.jsonl`")
    for job in jobs:
        add(f"- Job `{job['name']}`: `{job['command']}`, exit code {job['exit_code']}")
    add("")
    _totals(summary, add)
    _rows(summary, add)
    _exceptions(summary, add)
    _limitations(add)
    return "\n".join(out)


def _totals(summary: Summary, add: Callable[[str], None]) -> None:
    add("## Totals")
    add("")
    add(f"- Tests: {summary.tests} (deduplicated across the two jobs)")
    for outcome in ("passed", "failed", "skipped"):
        add(f"  - {outcome}: {summary.outcomes[outcome]}")
    add(f"- Browser-marked tests that ran and passed: {summary.browser_rows_run}")
    add("- Platform requests by category:")
    for category in CATEGORIES:
        add(f"  - `{category}`: {summary.platform_by_category[category]}")
    add("")
    add("Paths the platform requested, with counts:")
    add("")
    for path, count in sorted(summary.paths_requested.items()):
        add(f"- `{path}`: {count}")
    add("")


def _rows(summary: Summary, add: Callable[[str], None]) -> None:
    add("## Per test file and adapter")
    add("")
    add(
        "| File | Adapter | Passed | Failed | Skipped | Servers | `/robots.txt` | Out of scope "
        "| Max per server | Harness requests |"
    )
    add("|---|---|---|---|---|---|---|---|---|---|")
    for row in summary.rows:
        add(
            f"| `{row.file}` | {row.adapter} | {row.passed} | {row.failed} | {row.skipped} "
            f"| {row.servers} | {row.requests['robots']} | {row.platform_out_of_scope} "
            f"| {row.max_per_server} | {row.harness_requests} |"
        )
    add("")
    add("Rows with no fixture server prove scope another way (the probe's raw socket, the archive")
    add("client's mock transport, static checks); their outcome is counted, their requests are not.")
    add("")


def _exceptions(summary: Summary, add: Callable[[str], None]) -> None:
    skipped = [row for row in summary.rows if row.skipped]
    add("## Skipped rows (shown as skipped, never as passed)")
    add("")
    if not skipped:
        add("None.")
    for row in skipped:
        add(f"- `{row.file}` / {row.adapter}: {row.skipped} skipped")
        for reason in sorted(row.skip_reasons):
            add(f"  - reason: {reason}")
    add("")
    add("## Requests made by the harness itself")
    add("")
    if not summary.harness_by_test:
        add("None.")
    for node, paths in sorted(summary.harness_by_test.items()):
        listed = "listed self-check" if node in HARNESS_SELF_CHECKS else "NOT a listed self-check"
        add(f"- `{node}` ({listed}): {len(paths)} requests")
        add(f"  - {', '.join(f'`{p}`' for p in paths)}")
    add("")
    add("## Out-of-scope requests by the platform")
    add("")
    if not summary.out_of_scope:
        add("None.")
    for hit in summary.out_of_scope:
        add(f"- `{hit['nodeid']}`: {hit['method']} `{hit['path']}` ({hit['category']}) on {hit['origin']}")
    add("")


def _limitations(add: Callable[[str], None]) -> None:
    add("## Limitations")
    add("")
    add("- Fixture evidence only. It shows what the platform requests from servers it was pointed at;")
    add("  it is not a live run.")
    add("- The harness/platform split rests on the User-Agent: `Python-urllib/…` is the test's own")
    add("  client. Any other request, including one without a User-Agent, is counted against the")
    add("  platform, so the split can only make the platform's figure larger, never smaller.")
    add("- Tests without a fixture server (TLS/TCP probe, archive history over a mock transport,")
    add("  static checks) are counted by outcome only.")
    add("- Camoufox does not launch on this host (open issue 19); its rows are skipped, so the")
    add("  Camoufox rung has no request-log evidence here.")
    add("")


def run_jobs(run_dir: Path, *, python: str = sys.executable) -> list[dict[str, object]]:
    jobs: list[dict[str, object]] = []
    for name, expression in JOBS:
        log = run_dir / f"requests-{name}.jsonl"
        argv = [
            python,
            "-m",
            "pytest",
            "-m",
            expression,
            "-p",
            "tests.fixtures.request_log",
            "--request-log",
            str(log),
            "-q",
            "-p",
            "no:cacheprovider",
        ]
        with (run_dir / f"pytest-{name}.txt").open("wb") as output:
            completed = subprocess.run(  # noqa: S603 - fixed argv, built here
                argv, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT, check=False
            )
        jobs.append(
            {
                "name": name,
                "command": f'pytest -m "{expression}" -p tests.fixtures.request_log --request-log {log.name}',
                "exit_code": completed.returncode,
                "log": log,
            }
        )
    return jobs


def run_nocrawl_report(
    *, out: Path | None = None, report: Path | None = None, command: Sequence[str] = ()
) -> tuple[Path, Summary, list[dict[str, object]]]:
    run_dir = new_run_dir(out or ROOT / "var" / "bench", "nocrawl")
    jobs = run_jobs(run_dir)
    logs = [Path(str(job["log"])) for job in jobs if Path(str(job["log"])).exists()]
    summary = summarise(read_lines(logs))
    summary.checks["every_job_exited_zero"] = all(job["exit_code"] == 0 for job in jobs)
    summary.checks["every_job_wrote_a_log"] = len(logs) == len(jobs)
    metadata = host_metadata(list(command))
    try:
        evidence = run_dir.relative_to(ROOT).as_posix()
    except ValueError:
        evidence = run_dir.as_posix()
    markdown = render_markdown(summary, metadata=metadata, jobs=jobs, evidence=evidence)
    (run_dir / "NO_CRAWL_VALIDATION.md").write_text(markdown, encoding="utf-8", newline="\n")
    write_summary(
        run_dir / "summary.json",
        {
            "result_class": "fixture",
            "metadata": metadata,
            "jobs": [{k: (str(v) if isinstance(v, Path) else v) for k, v in job.items()} for job in jobs],
            "tests": summary.tests,
            "outcomes": dict(summary.outcomes),
            "platform_by_category": dict(summary.platform_by_category),
            "harness_by_test": summary.harness_by_test,
            "out_of_scope": summary.out_of_scope,
            "checks": summary.checks,
            "passed": summary.passed,
        },
    )
    if report is not None:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(markdown, encoding="utf-8", newline="\n")
        write_raw_log(raw_log_path(report), jobs)
    return run_dir, summary, jobs


def raw_log_path(report: Path) -> Path:
    """The raw request log published beside the report (matrix S10-3 deliverable)."""
    return report.with_name(f"{report.stem}.requests.jsonl")


def write_raw_log(path: Path, jobs: Sequence[Mapping[str, object]]) -> int:
    """Every job's lines in one file, each tagged with the job it came from."""
    rows: list[dict[str, object]] = []
    for job in jobs:
        log = Path(str(job["log"]))
        if log.exists():
            rows.extend({"job": job["name"], **entry} for entry in read_lines([log]))
    return write_jsonl(path, rows)
