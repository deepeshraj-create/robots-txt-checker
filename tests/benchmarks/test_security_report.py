"""The §11.5 summary generator (Stage 10 P3).

A class is VERIFIED only when every listed test ran and none failed. A listed
test that does not exist, or did not run, is a GAP; it is never filled in.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from benchmarks.security import (
    CLASSES,
    Selector,
    bandit_summary,
    evaluate,
    pip_audit_summary,
    read_junit,
    undocumented,
)

ROOT = Path(__file__).resolve().parents[2]


def test_every_listed_test_exists_in_its_file() -> None:
    """A renamed or deleted test must show up here, not as a silent GAP later."""
    missing = [
        (selector.file, selector.name)
        for cls in CLASSES
        for selector in cls.selectors
        if not re.search(rf"def {selector.name}\(", (ROOT / selector.file).read_text(encoding="utf-8"))
    ]
    assert missing == []


def test_every_section_7_3_1_class_is_listed() -> None:
    names = " ".join(cls.name.lower() for cls in CLASSES if cls.section == "§7.3.1")
    for word in ("private", "loopback", "link-local", "cgnat", "multicast", "reserved", "ula", "metadata"):
        assert word in names
    assert "pinning" in names
    assert "redirect" in names


@pytest.mark.parametrize(
    ("selector", "file", "name", "expected"),
    [
        (Selector("a.py", "test_x"), "a.py", "test_x", True),
        (Selector("a.py", "test_x"), "a.py", "test_x[1]", True),
        (Selector("a.py", "test_x", "1"), "a.py", "test_x[1]", True),
        (Selector("a.py", "test_x", "1"), "a.py", "test_x[10]", False),
        (Selector("a.py", "test_x"), "a.py", "test_xy", False),
        (Selector("a.py", "test_x"), "b.py", "test_x", False),
    ],
)
def test_a_selector_matches_its_test_or_case_only(
    selector: Selector, file: str, name: str, expected: bool
) -> None:
    assert selector.matches(file, name) is expected


def _cases(outcome: str) -> list[tuple[str, str, str]]:
    return [
        (s.file, s.name + (f"[{s.param}]" if s.param else ""), outcome) for c in CLASSES for s in c.selectors
    ]


def test_all_passing_is_verified() -> None:
    assert {r.verdict for r in evaluate(_cases("passed"))} == {"VERIFIED"}


def test_a_failure_is_failed_and_a_missing_test_is_a_gap() -> None:
    cases = _cases("passed")
    first = CLASSES[0].selectors[0]
    failing = [
        (f, n, "failed" if (f, n.partition("[")[0]) == (first.file, first.name) else o) for f, n, o in cases
    ]
    assert evaluate(failing)[0].verdict == "FAILED"
    last = CLASSES[-1].selectors[-1]
    without = [c for c in cases if not Selector(last.file, last.name, last.param).matches(c[0], c[1])]
    result = evaluate(without)[-1]
    assert result.verdict == "GAP"
    assert result.unmatched == [last]


def test_all_skipped_is_skipped_not_verified() -> None:
    assert {r.verdict for r in evaluate(_cases("skipped"))} == {"SKIPPED"}


def test_junit_outcomes_are_read(tmp_path: Path) -> None:
    xml = tmp_path / "j.xml"
    xml.write_text(
        '<testsuites><testsuite name="pytest">'
        '<testcase classname="tests.unit.test_ssrf_guard" name="test_a[10.0.0.5]"/>'
        '<testcase classname="tests.unit.test_ssrf_guard" name="test_b"><failure message="x"/></testcase>'
        '<testcase classname="tests.unit.test_ssrf_guard" name="test_c"><skipped message="y"/></testcase>'
        '<testcase classname="tests.unit.test_ssrf_guard" name="test_d"><error message="z"/></testcase>'
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    assert read_junit([xml]) == [
        ("tests/unit/test_ssrf_guard.py", "test_a[10.0.0.5]", "passed"),
        ("tests/unit/test_ssrf_guard.py", "test_b", "failed"),
        ("tests/unit/test_ssrf_guard.py", "test_c", "skipped"),
        ("tests/unit/test_ssrf_guard.py", "test_d", "failed"),
    ]


def test_bandit_findings_are_counted_by_severity(tmp_path: Path) -> None:
    path = tmp_path / "b.json"
    path.write_text(
        json.dumps(
            {
                "results": [
                    {"issue_severity": "LOW", "test_id": "B101", "filename": "x.py", "line_number": 1},
                    {"issue_severity": "HIGH", "test_id": "B602", "filename": "y.py", "line_number": 2},
                ],
                "metrics": {"_totals": {"loc": 10, "nosec": 0}},
            }
        ),
        encoding="utf-8",
    )
    summary = bandit_summary(path)
    assert summary["issues"] == 2
    assert summary["by_severity"] == {"LOW": 1, "HIGH": 1}


def test_pip_audit_not_run_is_said_so(tmp_path: Path) -> None:
    assert pip_audit_summary(tmp_path / "absent.json")["status"] == "NOT RUN"


def test_pip_audit_clean_and_findings(tmp_path: Path) -> None:
    clean = tmp_path / "clean.json"
    clean.write_text(
        json.dumps({"dependencies": [{"name": "a", "version": "1", "vulns": []}]}), encoding="utf-8"
    )
    assert pip_audit_summary(clean)["status"] == "clean"
    bad = tmp_path / "bad.json"
    bad.write_text(
        json.dumps({"dependencies": [{"name": "a", "version": "1", "vulns": [{"id": "GHSA-x"}]}]}),
        encoding="utf-8",
    )
    summary = pip_audit_summary(bad)
    assert summary["status"] == "findings"
    assert summary["vulnerable"] == [{"name": "a", "version": "1", "vulns": ["GHSA-x"]}]
    skipped = tmp_path / "skipped.json"
    skipped.write_text(json.dumps({"dependencies": [{"name": "a", "skip_reason": "x"}]}), encoding="utf-8")
    assert pip_audit_summary(skipped)["status"] == "findings"


def test_the_committed_pip_audit_output_is_the_clean_approved_run() -> None:
    summary = pip_audit_summary(ROOT / "docs" / "reports" / "evidence" / "pip_audit.json")
    assert summary["status"] == "clean"
    assert summary["dependencies"] == 133


def test_a_bandit_finding_without_a_reviewed_exception_is_undocumented() -> None:
    documented = {"test_id": "B603", "file": "benchmarks/smoke.py", "line": 56}
    other_file = {"test_id": "B603", "file": "benchmarks/new_module.py", "line": 1}
    new_kind = {"test_id": "B602", "file": "benchmarks/smoke.py", "line": 2}
    assert undocumented([documented]) == []
    assert undocumented([documented, other_file, new_kind]) == [other_file, new_kind]
    assert undocumented("not a list") != []
