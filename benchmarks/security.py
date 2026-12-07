"""The §11.5 security summary (Stage 10 P3), generated from real runs.

``python -m benchmarks security`` does four things and writes the report:

1. runs the security test files with JUnit XML output: once in the default
   selection, and once with ``-m browser`` for the browser adapter's file;
2. maps every §7.3.1 SSRF class and every §8 security item to the tests that
   prove it, and reads each test's outcome from the JUnit XML. A class whose
   tests are missing is reported as a **GAP**, never filled in silently; a
   class with a failing test is **FAILED**; a class whose tests were all
   skipped is **SKIPPED**;
3. runs bandit over ``src`` (as CI does) and over ``benchmarks``, as JSON;
4. reads the ``pip-audit`` JSON written by the one approved online run (A10).
   This module never runs pip-audit itself, so re-generating the report makes
   no network request.

The accepted risks are quoted by pointer to ``docs/LIMITATIONS.md``.
"""

from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from benchmarks.results import host_metadata, new_run_dir, write_summary

ROOT: Final = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Selector:
    """One test, or one parametrised case of it: ``file::name[param]``."""

    file: str
    name: str
    param: str | None = None

    def matches(self, file: str, name: str) -> bool:
        base, _, rest = name.partition("[")
        if file != self.file or base != self.name:
            return False
        return self.param is None or rest[:-1] == self.param


@dataclass(frozen=True)
class SecurityClass:
    section: str
    name: str
    requirement: str
    selectors: tuple[Selector, ...]


def _ssrf(param: str) -> Selector:
    return Selector(
        "tests/unit/test_ssrf_guard.py", "test_everything_private_or_unroutable_is_refused", param
    )


def _s(file: str, name: str, param: str | None = None) -> Selector:
    return Selector(file, name, param)


GUARD = "tests/unit/test_ssrf_guard.py"
HTTP = "tests/integration/test_http_adapter.py"
CURL = "tests/integration/test_curl_adapter.py"
BROWSER = "tests/integration/test_browser_adapter.py"
ISOLATION = "tests/benchmarks/test_isolation.py"

CLASSES: Final[tuple[SecurityClass, ...]] = (
    SecurityClass(
        "§7.3.1",
        "Private addresses (RFC 1918)",
        "block private addresses",
        (_ssrf("10.0.0.5"), _ssrf("10.1"), _ssrf("172.16.3.4"), _ssrf("192.168.1.1"), _ssrf("3232235777")),
    ),
    SecurityClass(
        "§7.3.1",
        "Loopback",
        "block loopback",
        (_ssrf("127.0.0.1"), _ssrf("::1"), _s(GUARD, "test_a_real_resolution_of_localhost_is_refused")),
    ),
    SecurityClass("§7.3.1", "Link-local", "block link-local", (_ssrf("169.254.1.1"), _ssrf("fe80::1"))),
    SecurityClass("§7.3.1", "CGNAT (100.64.0.0/10)", "block CGNAT", (_ssrf("100.64.0.1"),)),
    SecurityClass("§7.3.1", "Multicast", "block multicast", (_ssrf("224.0.0.1"), _ssrf("ff02::1"))),
    SecurityClass(
        "§7.3.1",
        "Reserved and unspecified",
        "block reserved addresses",
        (
            _ssrf("240.0.0.1"),
            _ssrf("255.255.255.255"),
            _ssrf("0.0.0.0"),  # noqa: S104 - a refused address, not a bind target
            _ssrf("::"),
            _ssrf("192.0.2.5"),
            _ssrf("2001:db8::1"),
        ),
    ),
    SecurityClass(
        "§7.3.1", "IPv6 unique local (ULA)", "block IPv6 ULA", (_ssrf("fc00::1"), _ssrf("fd00::1"))
    ),
    SecurityClass(
        "§7.3.1",
        "Cloud metadata addresses",
        "block cloud metadata IPs",
        (
            _ssrf("169.254.169.254"),
            _ssrf("169.254.170.2"),
            _ssrf("100.100.100.200"),
            _ssrf("fd00:ec2::254"),
            _s(GUARD, "test_the_metadata_endpoint_is_named_in_the_reason"),
        ),
    ),
    SecurityClass(
        "§7.3.1",
        "Alternative spellings and embeddings",
        "the same addresses written another way",
        (
            _ssrf("127.1"),
            _ssrf("2130706433"),
            _ssrf("0x7f000001"),
            _ssrf("0177.0.0.1"),
            _ssrf("::ffff:127.0.0.1"),
            _ssrf("::ffff:169.254.169.254"),
            _ssrf("2002:7f00:0001::"),
            _s(GUARD, "test_an_ipv4_mapped_private_address_is_refused_through_the_mapping"),
            _s(GUARD, "test_a_6to4_address_embedding_loopback_is_refused"),
        ),
    ),
    SecurityClass(
        "§7.3.1",
        "Resolve once, connect to the resolved address (pinning)",
        "resolve DNS once, connect to the resolved IP",
        (
            _s(GUARD, "test_resolution_happens_once_and_the_result_is_returned_for_pinning"),
            _s(GUARD, "test_connecting_to_an_address_the_guard_never_approved_is_refused"),
            _s(GUARD, "test_the_pin_check_refuses_an_address_from_a_later_resolution"),
            _s(GUARD, "test_a_name_resolving_to_anything_private_is_refused_even_if_one_address_is_public"),
            _s(HTTP, "test_the_resolved_address_is_recorded"),
        ),
    ),
    SecurityClass(
        "§7.3.1",
        "Re-check at every redirect hop (DNS rebinding)",
        "re-check at every redirect hop",
        (
            _s(HTTP, "test_a_redirect_to_a_loopback_address_is_blocked"),
            _s(HTTP, "test_a_redirect_to_the_cloud_metadata_address_is_blocked"),
            _s(CURL, "test_a_redirect_to_the_cloud_metadata_address_is_blocked"),
            _s(BROWSER, "test_a_redirect_to_the_cloud_metadata_address_is_blocked"),
            _s(ISOLATION, "test_the_synchronous_path_reaches_only_manifest_pairs"),
            _s(ISOLATION, "test_the_queued_path_through_the_api_reaches_only_manifest_pairs"),
        ),
    ),
    SecurityClass(
        "§7.3.1",
        "Non-HTTP ports",
        "only HTTP ports in production (ADR 0008 §6)",
        (_s(GUARD, "test_a_non_http_port_is_refused"), _s(GUARD, "test_the_http_ports_are_allowed")),
    ),
    SecurityClass(
        "§8",
        "Safe upload handling",
        "safe upload handling",
        (
            _s("tests/integration/test_api_runs.py", "test_unsafe_uploads_are_refused"),
            _s("tests/integration/test_api_runs.py", "test_an_oversized_body_is_refused_before_any_route"),
            _s("tests/integration/test_dashboard.py", "test_an_upload_is_reviewed_and_never_starts_a_run"),
        ),
    ),
    SecurityClass(
        "§8",
        "Output escaping",
        "output escaping",
        (
            _s(
                "tests/integration/test_dashboard_pages.py",
                "test_no_template_can_emit_unescaped_or_inline_code",
            ),
            _s(
                "tests/integration/test_exports.py",
                "test_xlsx_export_has_the_brief_sheets_frozen_headers_and_no_formulas",
            ),
        ),
    ),
    SecurityClass(
        "§8",
        "No cookie values or auth headers in logs",
        "no cookie values or auth headers in logs",
        (
            _s(
                "tests/unit/test_logging_redaction.py", "test_a_cookie_value_is_removed_but_the_name_survives"
            ),
            _s("tests/unit/test_logging_redaction.py", "test_a_bearer_token_is_redacted_wherever_it_appears"),
            _s("tests/unit/test_logging_redaction.py", "test_an_authorization_key_is_redacted_outright"),
            _s("tests/unit/test_logging_redaction.py", "test_a_token_or_password_field_is_redacted"),
            _s(HTTP, "test_a_cookie_value_never_reaches_the_evidence"),
            _s(CURL, "test_a_cookie_value_never_reaches_the_evidence"),
            _s(BROWSER, "test_a_cookie_value_never_reaches_the_evidence"),
            _s("tests/integration/test_api_security.py", "test_the_key_never_reaches_a_response_or_a_log"),
        ),
    ),
    SecurityClass(
        "§8",
        "Response size caps",
        "response size caps",
        (
            _s(CURL, "test_a_body_over_the_cap_is_truncated_at_the_cap"),
            _s(CURL, "test_truncating_below_the_parse_limit_is_reported_as_oversize"),
            _s(BROWSER, "test_an_oversize_body_is_truncated_for_storage"),
            _s(
                "tests/unit/test_robots_parser.py",
                "test_bytes_past_the_rfc_parse_limit_are_not_parsed_and_are_reported",
            ),
        ),
    ),
    SecurityClass(
        "§8",
        "Parser hardened against pathological input",
        "huge lines, deep wildcard patterns",
        (
            _s("tests/unit/test_robots_parser.py", "test_the_parser_never_raises_on_arbitrary_bytes"),
            _s(
                "tests/unit/test_robots_parser.py",
                "test_bytes_past_the_rfc_parse_limit_are_not_parsed_and_are_reported",
            ),
            _s("tests/unit/test_robots_matcher.py", "test_an_adversarial_pattern_stays_inside_a_time_bound"),
        ),
    ),
    SecurityClass(
        "§8",
        "API authentication",
        "API key on every protected route (Stage 9b)",
        (
            _s("tests/integration/test_api_security.py", "test_every_protected_route_refuses_a_missing_key"),
            _s("tests/integration/test_api_security.py", "test_a_wrong_key_is_refused_with_a_stable_code"),
            _s("tests/integration/test_api_security.py", "test_the_key_is_a_secret_in_settings"),
        ),
    ),
    SecurityClass(
        "Stage 10 §N",
        "Benchmark fixture-only isolation",
        "the benchmark reaches only its manifest (ADR 0026)",
        (
            _s(ISOLATION, "test_every_request_path_of_the_benchmark_container_gets_the_fixture_guard"),
            _s(ISOLATION, "test_no_code_path_builds_a_plain_ssrf_guard_outside_the_containers_factory"),
            _s(ISOLATION, "test_production_defaults_keep_private_addresses_off"),
            _s(ISOLATION, "test_the_production_guard_still_refuses_the_fleets_own_address"),
        ),
    ),
)

TEST_FILES: Final = tuple(sorted({s.file for c in CLASSES for s in c.selectors} - {BROWSER}))

ACCEPTED_RISKS: Final[tuple[tuple[str, str], ...]] = (
    (
        "LIMITATIONS §2.5",
        "Browser rungs have no DNS pin and a post-hoc byte cap (Playwright's own network stack).",
    ),
    (
        "LIMITATIONS §3.3",
        "High ports (≥ 1024) are reachable only with `allow_private_addresses`, refused outside tests.",
    ),
    ("LIMITATIONS §2.27", "The dashboard login has no attempt limit or lockout; the key is ≥ 32 characters."),
    ("LIMITATIONS §2.27", "Cookie `Secure` is set only when the request arrived over HTTPS."),
    (
        "LIMITATIONS §2.27",
        "HTMX is vendored; pip-audit does not cover it (advisory sources checked by hand, 2026-12-07).",
    ),
    ("LIMITATIONS §2.3", "Camoufox has never launched on this host; its security tests skip."),
    ("Issue 6", "The provider IP-range signal is absent (not a security control; listed for completeness)."),
)


BANDIT_EXCEPTIONS: Final[dict[tuple[str, str], str]] = {
    (
        "B404",
        "memory.py",
    ): "The harness starts the platform as a child process to measure its tree; argv is fixed.",
    (
        "B603",
        "memory.py",
    ): "Fixed argv built by the harness (the interpreter and a module name), never from input.",
    ("B404", "nocrawl.py"): "Runs pytest as a child process; argv is fixed.",
    ("B603", "nocrawl.py"): "Fixed argv: this interpreter, pytest and constant marker expressions.",
    ("B404", "results.py"): "Reads `git rev-parse` and `git status` for the evidence metadata.",
    ("B603", "results.py"): "Fixed `git` argv; no input reaches it.",
    ("B607", "results.py"): "`git` is found on PATH on purpose: the developer's own git.",
    ("B404", "security.py"): "Runs pytest and bandit as child processes; argv is fixed.",
    ("B603", "security.py"): "Fixed argv: this interpreter with pytest or bandit and constant paths.",
    ("B404", "smoke.py"): "Starts the loopback fixture fleet as a child process; argv is fixed.",
    (
        "B311",
        "performance.py",
    ): "Seeded `random` builds the fixed benchmark dataset (sizes, mix); not security.",
    ("B603", "smoke.py"): "Fixed argv: this interpreter and the fleet module.",
    (
        "B405",
        "security.py",
    ): "Parses the JUnit XML that pytest wrote moments before in this run's own directory.",
    ("B314", "security.py"): "Same file as B405: the harness's own pytest output, not untrusted XML.",
    (
        "B104",
        "security.py",
    ): "A string naming 0.0.0.0 as an address the SSRF guard must refuse; nothing binds to it.",
}
"""Reviewed exceptions for bandit over ``benchmarks/`` (outside CI's bandit scope).

Keyed by test id and file, so a new finding, or the same finding in another
file, is undocumented and fails the check. §8: "bandit clean, or exceptions
documented"."""


def undocumented(findings: object) -> list[Mapping[str, object]]:
    """Every finding without a reviewed exception. Output that is not a list counts as one."""
    if not isinstance(findings, list):
        return [{"test_id": "unreadable bandit output"}]
    return [
        f
        for f in findings
        if not isinstance(f, dict)
        or (str(f.get("test_id")), Path(str(f.get("file"))).name) not in BANDIT_EXCEPTIONS
    ]


@dataclass
class ClassResult:
    cls: SecurityClass
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    unmatched: list[Selector] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        if self.unmatched:
            return "GAP"
        if self.failed:
            return "FAILED"
        if self.passed == 0:
            return "SKIPPED"
        return "VERIFIED"


def read_junit(paths: Sequence[Path]) -> list[tuple[str, str, str]]:
    """``(file, test name, outcome)`` per test case."""
    cases: list[tuple[str, str, str]] = []
    for path in paths:
        tree = ET.parse(path)  # noqa: S314 - our own pytest output, not untrusted input
        for case in tree.iter("testcase"):
            module = case.get("classname", "")
            name = case.get("name", "")
            file = module.replace(".", "/") + ".py"
            if case.find("failure") is not None or case.find("error") is not None:
                outcome = "failed"
            elif case.find("skipped") is not None:
                outcome = "skipped"
            else:
                outcome = "passed"
            cases.append((file, name, outcome))
    return cases


def evaluate(cases: Sequence[tuple[str, str, str]]) -> list[ClassResult]:
    results: list[ClassResult] = []
    for cls in CLASSES:
        result = ClassResult(cls)
        for selector in cls.selectors:
            hits = [outcome for file, name, outcome in cases if selector.matches(file, name)]
            if not hits:
                result.unmatched.append(selector)
            for outcome in hits:
                setattr(result, outcome, getattr(result, outcome) + 1)
        results.append(result)
    return results


def bandit_summary(path: Path) -> dict[str, object]:
    data = json.loads(path.read_text(encoding="utf-8"))
    results = data.get("results", [])
    by_severity: dict[str, int] = {}
    for item in results:
        severity = str(item.get("issue_severity"))
        by_severity[severity] = by_severity.get(severity, 0) + 1
    totals = data.get("metrics", {}).get("_totals", {})
    return {
        "issues": len(results),
        "by_severity": by_severity,
        "lines_of_code": totals.get("loc"),
        "nosec": totals.get("nosec"),
        "skipped_tests": totals.get("skipped_tests"),
        "findings": [
            {
                "test_id": item.get("test_id"),
                "severity": item.get("issue_severity"),
                "file": item.get("filename"),
                "line": item.get("line_number"),
                "text": item.get("issue_text"),
            }
            for item in results
        ],
    }


def pip_audit_summary(path: Path) -> dict[str, object]:
    if not path.exists():
        return {"status": "NOT RUN", "dependencies": 0, "vulnerable": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    deps = data.get("dependencies", [])
    vulnerable = [
        {"name": d["name"], "version": d["version"], "vulns": [v.get("id") for v in d.get("vulns", [])]}
        for d in deps
        if d.get("vulns")
    ]
    skipped = [d.get("name") for d in deps if "skip_reason" in d]
    return {
        "status": "clean" if not vulnerable and not skipped else "findings",
        "dependencies": len(deps),
        "vulnerable": vulnerable,
        "skipped": skipped,
        "fixes": data.get("fixes", []),
    }


def _run(argv: Sequence[str], output: Path) -> int:
    with output.open("wb") as handle:
        completed = subprocess.run(  # noqa: S603 - fixed argv, built here
            list(argv), cwd=ROOT, stdout=handle, stderr=subprocess.STDOUT, check=False
        )
    return completed.returncode


def run_security_report(
    *,
    out: Path | None,
    report: Path | None,
    pip_audit_json: Path,
    pip_audit_meta: Mapping[str, object],
    command: Sequence[str],
) -> tuple[Path, dict[str, object]]:
    run_dir = new_run_dir(out or ROOT / "var" / "bench", "security")
    python = sys.executable
    junit_default = run_dir / "junit-security.xml"
    junit_browser = run_dir / "junit-security-browser.xml"
    common = ["-q", "-p", "no:cacheprovider", "-o", "junit_family=xunit2"]
    jobs: list[dict[str, Any]] = [
        {
            "name": "security",
            "argv": [python, "-m", "pytest", *TEST_FILES, f"--junitxml={junit_default}", *common],
        },
        {
            "name": "security-browser",
            "argv": [
                python,
                "-m",
                "pytest",
                BROWSER,
                "-m",
                "browser",
                f"--junitxml={junit_browser}",
                *common,
            ],
        },
        {
            "name": "bandit-src",
            "argv": [
                python,
                "-m",
                "bandit",
                "-q",
                "-c",
                "pyproject.toml",
                "-r",
                "src",
                "-f",
                "json",
                "-o",
                str(run_dir / "bandit-src.json"),
            ],
        },
        {
            "name": "bandit-benchmarks",
            "argv": [
                python,
                "-m",
                "bandit",
                "-q",
                "-r",
                "benchmarks",
                "-f",
                "json",
                "-o",
                str(run_dir / "bandit-benchmarks.json"),
            ],
        },
    ]
    exit_codes = {str(job["name"]): _run(job["argv"], run_dir / f"{job['name']}.txt") for job in jobs}
    cases = read_junit([p for p in (junit_default, junit_browser) if p.exists()])
    results = evaluate(cases)
    bandit = {
        "src": bandit_summary(run_dir / "bandit-src.json"),
        "benchmarks": bandit_summary(run_dir / "bandit-benchmarks.json"),
    }
    audit = pip_audit_summary(pip_audit_json)
    totals = {o: sum(1 for *_, oc in cases if oc == o) for o in ("passed", "failed", "skipped")}
    checks = {
        "security_tests_exit_zero": exit_codes["security"] == 0 and exit_codes["security-browser"] == 0,
        "every_class_verified": all(r.verdict == "VERIFIED" for r in results),
        "no_class_failed": not any(r.verdict == "FAILED" for r in results),
        "no_gap": not any(r.verdict == "GAP" for r in results),
        "bandit_src_clean": bandit["src"]["issues"] == 0,
        "bandit_benchmarks_clean_or_exceptions_documented": not undocumented(
            bandit["benchmarks"]["findings"]
        ),
        "pip_audit_run_and_clean": audit["status"] == "clean",
    }
    metadata = host_metadata(list(command))
    summary: dict[str, object] = {
        "result_class": "fixture",
        "metadata": metadata,
        "jobs": [{"name": name, "exit_code": code} for name, code in exit_codes.items()],
        "tests": totals,
        "classes": [
            {
                "section": r.cls.section,
                "name": r.cls.name,
                "verdict": r.verdict,
                "passed": r.passed,
                "failed": r.failed,
                "skipped": r.skipped,
                "unmatched": [f"{s.file}::{s.name}[{s.param}]" for s in r.unmatched],
            }
            for r in results
        ],
        "bandit": bandit,
        "pip_audit": {**audit, **pip_audit_meta},
        "checks": checks,
        "passed": all(checks.values()),
    }
    write_summary(run_dir / "summary.json", summary)
    markdown = render_markdown(summary, results, run_dir)
    (run_dir / "SECURITY_SUMMARY.md").write_text(markdown, encoding="utf-8", newline="\n")
    if report is not None:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(markdown, encoding="utf-8", newline="\n")
    return run_dir, summary


def render_markdown(summary: Mapping[str, object], results: Sequence[ClassResult], run_dir: Path) -> str:
    out: list[str] = []
    add = out.append
    checks = summary["checks"]
    if not isinstance(checks, dict):
        raise TypeError("checks")
    metadata = summary["metadata"]
    if not isinstance(metadata, dict):
        raise TypeError("metadata")
    add("# Security summary (§11.5)")
    add("")
    add("Generated by `python -m benchmarks security` from real runs: the security tests with JUnit")
    add("output, bandit, and the one approved online `pip-audit` run (A10). Fixture and offline only;")
    add("no live site was contacted. Live validation (P7a, P7b, P7c) is **NOT EXECUTED**: not authorised.")
    add("")
    add(f"**Result: {'ALL CHECKS PASS' if summary['passed'] else 'NOT ALL CHECKS PASS'}**")
    add("")
    add("| Check | Result |")
    add("|---|---|")
    for name, ok in checks.items():
        add(f"| `{name}` | {'PASS' if ok else 'FAIL'} |")
    add("")
    add("## Run")
    add("")
    add(f"- Commit: `{metadata.get('commit')}` (working tree clean: {metadata.get('working_tree_clean')})")
    add(f"- Date (UTC): {metadata.get('date_utc')}")
    try:
        evidence = run_dir.relative_to(ROOT).as_posix()
    except ValueError:
        evidence = run_dir.as_posix()
    add(f"- Evidence directory: `{evidence}` (git-ignored): JUnit XML, bandit JSON, logs")
    jobs = summary["jobs"]
    if not isinstance(jobs, list):
        raise TypeError("jobs")
    for job in jobs:
        add(f"- Job `{job['name']}`: exit code {job['exit_code']}")
    add(f"- Security test cases: {summary['tests']}")
    add("")
    _classes(results, add)
    _bandit(summary, add)
    _pip_audit(summary, add)
    _risks(add)
    return "\n".join(out)


def _classes(results: Sequence[ClassResult], add: Callable[[str], None]) -> None:
    add("## SSRF classes (§7.3.1) and §8 security items, each mapped to its tests")
    add("")
    add("A class is VERIFIED only if every listed test was found in the JUnit output and none failed.")
    add("A listed test missing from the output makes it a GAP; it is reported, not filled in.")
    add("")
    add("| Section | Class | Verdict | Passed | Failed | Skipped | Tests |")
    add("|---|---|---|---|---|---|---|")
    for r in results:
        tests = "<br>".join(
            f"`{s.file.rsplit('/', 1)[-1]}::{s.name}{f'[{s.param}]' if s.param else ''}`"
            for s in r.cls.selectors
        )
        add(
            f"| {r.cls.section} | {r.cls.name} | **{r.verdict}** | {r.passed} | {r.failed} "
            f"| {r.skipped} | {tests} |"
        )
    add("")
    gaps = [(r, s) for r in results for s in r.unmatched]
    add("Gaps: " + ("none." if not gaps else ", ".join(f"`{s.file}::{s.name}`" for _, s in gaps)))
    add("")


def _bandit(summary: Mapping[str, object], add: Callable[[str], None]) -> None:
    bandit = summary["bandit"]
    if not isinstance(bandit, dict):
        raise TypeError("bandit")
    add("## bandit")
    add("")
    add("| Tree | Command | Issues | By severity | Lines of code | `# nosec` |")
    add("|---|---|---|---|---|---|")
    commands = {
        "src": "bandit -q -c pyproject.toml -r src -f json (as CI)",
        "benchmarks": "bandit -q -r benchmarks -f json",
    }
    for tree, data in bandit.items():
        add(
            f"| `{tree}` | `{commands[tree]}` | {data['issues']} | {data['by_severity'] or '-'} "
            f"| {data['lines_of_code']} | {data['nosec']} |"
        )
    add("")
    add("`tests/` is excluded by the project's bandit configuration: tests deliberately contain refused")
    add("addresses, fake credentials and asserts. `benchmarks/` is excluded from CI's bandit run too;")
    add('it is scanned here anyway, and every finding is listed with its reviewed exception (§8: "clean,')
    add('or exceptions documented"). A finding without an exception fails the check.')
    add("")
    findings = bandit["benchmarks"]["findings"]
    if findings:
        add("| Finding | Severity | Location | Exception |")
        add("|---|---|---|---|")
        for f in findings:
            reason = BANDIT_EXCEPTIONS.get((str(f["test_id"]), Path(str(f["file"])).name), "**UNDOCUMENTED**")
            location = f"{Path(str(f['file'])).as_posix()}:{f['line']}"
            add(f"| {f['test_id']} | {f['severity']} | `{location}` | {reason} |")
        add("")


def _pip_audit(summary: Mapping[str, object], add: Callable[[str], None]) -> None:
    audit = summary["pip_audit"]
    if not isinstance(audit, dict):
        raise TypeError("audit")
    add("## pip-audit (A10: one approved online run)")
    add("")
    add(
        f"- Status: **{audit['status']}**; dependencies audited: {audit['dependencies']}; "
        f"vulnerable: {len(audit['vulnerable'])}"
    )
    for key in ("command", "date_utc", "exit_code", "requirements", "service", "raw_output", "note"):
        if key in audit:
            add(f"- {key.replace('_', ' ').capitalize()}: `{audit[key]}`")
    add("- It sent package names and versions to the vulnerability service, nothing else. It installed")
    add("  nothing: `--no-deps --disable-pip` over a fully pinned export of `uv.lock`.")
    add("- CI's command differs (`pip-audit --strict -r requirements.audit.txt`, which lets pip resolve")
    add("  into a temporary environment); the export command is the same.")
    for item in audit["vulnerable"]:
        add(
            f"- VULNERABLE: {item['name']} {item['version']}: {', '.join(item['vulns'])} "
            "(an upgrade is a separate proposal, A12)"
        )
    add("")


def _risks(add: Callable[[str], None]) -> None:
    add("## Accepted risks (recorded, not changed here)")
    add("")
    for where, text in ACCEPTED_RISKS:
        add(f"- **{where}:** {text}")
    add("")
    add("## Limitations")
    add("")
    add("- The mapping is a curated list in `benchmarks/security.py`. A class is proven only as well as")
    add("  its listed tests prove it; the list is reviewable and a missing test shows as a GAP.")
    add("- Browser-adapter tests need Chromium; Camoufox's own tests skip on this host (issue 19).")
    add("- pip-audit is one point in time and audits Python packages only (not the vendored HTMX).")
    add("")
