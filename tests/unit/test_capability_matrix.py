"""Nothing in the inventory may be silently dropped.

``docs/AUDIT.md`` §5 lists 46 capabilities of the legacy Cloudflare Master
Agent, and §8 lists 13 known bugs. The audit says every one needs at least one
passing Python test before Stage 6 closes. That sentence is a promise about
fifty-nine things, which is exactly the kind of promise that quietly stops
being true.

So it is machine-checked. This file reads the ids out of the audit, collects
every id referenced anywhere under ``tests/``, and fails when one is
unreferenced and not on the explicit ``NOT_YET`` list below. The list is the
honest part: it says what is not covered and why, it is read in the Gate 6
report, and an id leaves it only when a test names it.

Referencing an id means writing it in a test's name, docstring or a comment —
``CF-04`` or ``R-05``. Grep is the mechanism on purpose: a decorator or a
marker would have to be imported, and the point is that the cost of claiming
coverage stays lower than the cost of not claiming it.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

import pytest

AUDIT = Path(__file__).resolve().parents[2] / "docs" / "AUDIT.md"
TESTS = Path(__file__).resolve().parents[1]

CAPABILITY_ID = re.compile(r"\bCF-(\d{2})\b")
DEFECT_ID = re.compile(r"\bR-(\d{2})\b")

NOT_YET: Final[dict[str, str]] = {
    "CF-01": (
        "Stage 6a: challenge confirmation discipline. No provider detection or challenge "
        "classifier exists yet."
    ),
    "CF-02": ("Stage 6a: the challenge taxonomy. ChallengeClass exists as an enum; nothing assigns it."),
    "CF-03": "Stage 6a: Cloudflare error-code pages (1020, 1009).",
    "CF-04": "Stage 6a: provider identification from response headers.",
    "CF-05": (
        "Stage 6a: bot-management detection from cookie names. The other half is covered - no "
        "cookie value reaches the evidence (tests/integration/test_browser_adapter.py) or a log "
        "(tests/unit/test_logging_redaction.py) - but nothing yet detects __cf_bm by name."
    ),
    "CF-06": "Stage 6a: protection indicators attached to a retrieval attempt.",
    "CF-07": "Stage 6a: 'served via Cloudflare' wording for a bare server header.",
    "CF-08": "Stage 6b: the active DNS/TCP/TLS probe. No probe adapter exists.",
    "CF-09": (
        "Stage 6b: network error classification into stable codes. The adapters classify into "
        "RetrievalStatus, which is coarser and is not this."
    ),
    "CF-10": "Stage 6b: classifying an error a caller describes, with no request made.",
    "CF-11": "Stage 6b: certificate findings - validity window, hostname mismatch, issuer.",
    "CF-12": (
        "Stage 6b: the TLS category. The adapters record a TLS summary; nothing turns it into "
        "findings, and the 'verification is never disabled' assertion is not written."
    ),
    "CF-13": (
        "Stage 6b: the trust-store question. AUDIT 12.1 says drop the Node workaround and keep "
        "the test; the self-signed fixture exists and the Let's-Encrypt-chain half does not."
    ),
    "CF-16": "Stage 6c: header analysis into findings.",
    "CF-17": "Stage 6c: the HTTP category with per-hop detail as findings.",
    "CF-18": (
        "Stage 6c: Retry-After. retry_after_seconds parses delta-seconds only, ignores the "
        "HTTP-date form by design, and has no test."
    ),
    "CF-19": "Stage 6c: rate-limit analysis including RateLimit-* headers.",
    "CF-20": (
        "Stage 6c: bounded backoff with jitter. TokenBucketRateLimiter implements it and has no "
        "test file at all."
    ),
    "CF-21": (
        "Stage 6c: the per-domain scheduler - concurrency cap, cancellation, stop conditions. "
        "Only the per-host interval exists."
    ),
    "CF-22": ("Stage 6c: analysing our own behaviour and advising only in the slower, politer direction."),
    "CF-23": "Stage 6d: browser diagnostics against a local probe site only.",
    "CF-24": "Stage 6d: the JavaScript capability categories.",
    "CF-25": "Stage 6d: telling a JS-only page from a challenge.",
    "CF-26": (
        "Stage 6d: navigator.webdriver read and never altered. The tree test forbids overriding "
        "it; nothing reads it."
    ),
    "CF-27": "Stage 6d: browser launch/load/crash/timeout/redirect outcomes as classifications.",
    "CF-28": (
        "Stage 6d: the operator host allow-list. availability() and the ladder's fallback "
        "exist; the allow-list does not."
    ),
    "CF-29": (
        "Stage 6d: the Camoufox policy gates. The engine hard-codes the safe options and "
        "nothing rejects a forbidden one."
    ),
    "CF-32": ("Stage 6e: orchestration of every module for one failure, with a recorded diagnostic version."),
    "CF-33": "Stage 6e: root-cause scoring with contradicting evidence and UNKNOWN on a tie.",
    "CF-34": (
        "Stage 6e: the common finding shape enforced at the boundary. Finding exists and is "
        "unused and untested."
    ),
    "CF-35": "Stage 6e: recovery planning, and the refusal list it must never propose.",
    "CF-36": "Stage 6e: allowed-method checking against the caller's authorization reference.",
    "CF-37": "Stage 6e: human verification as a task, never an automated action.",
    "CF-38": "Stage 6e: configuration-patch proposals, validated.",
    "CF-39": "Stage 6e: the diagnosis is pure - a network-less test proving no I/O.",
    "CF-40": "Stage 6e: observation validation, and a cookie value in the input refused.",
    "CF-41": "Stage 6e: a human explanation and a machine code for every failure class.",
    "CF-42": "Stage 6e: the known-defect catalogue.",
    "CF-43": "Stage 6e: reports built on demand, so deleting the record removes its report.",
    "CF-44": "Stage 6e: IP intelligence with none/mock/http providers and an honest unknown.",
    "CF-45": "Stage 6e: diagnosing a failed retrieval, probing only after a network failure.",
    "R-02": (
        "Stage 6: no global mutable state. The matcher is stateless by construction and no test asserts it."
    ),
    "R-08": "Stage 6e: the root-cause weights, with UNKNOWN below the threshold.",
    "R-09": "Stage 6b: the broader TLS fixture matrix - expired, wrong host, chain gap.",
    "R-10": (
        "Stage 10: the adapter benchmark must not assume a browser is better. LIMITATIONS 2.3 "
        "carries the honest Camoufox entry already."
    ),
    "R-11": (
        "Stage 6: the JSON store is replaced by SQLAlchemy and a DB-backed queue, which "
        "tests/integration/test_repositories.py and test_job_queue.py exercise without naming "
        "R-11."
    ),
    "R-12": (
        "Stage 6: nothing may write run output into the source tree. var/ is gitignored and no "
        "test asserts it."
    ),
    "R-13": (
        "Stage 6c: one per-origin limiter used by every adapter. True by construction - the "
        "container owns it - and unasserted."
    ),
}
"""Ids with no test yet, each with the reason. Must be empty at Gate 6.

Populated as Stage 6 proceeds and emptied before the gate; an entry here is a
statement in the gate report that the capability is not covered, not a way to
make this file pass.
"""

SKIP_DIRS: Final = frozenset({"__pycache__", "fixtures"})


def _ids(pattern: re.Pattern[str], text: str, prefix: str) -> set[str]:
    return {f"{prefix}-{match}" for match in pattern.findall(text)}


def audit_text() -> str:
    return AUDIT.read_text(encoding="utf-8")


def section(title: str, text: str) -> str:
    """One ``##`` section of the audit, so ids quoted elsewhere do not count."""
    start = text.index(title)
    rest = text[start + len(title) :]
    end = rest.find("\n## ")
    return rest if end == -1 else rest[:end]


def inventory() -> set[str]:
    text = audit_text()
    return _ids(CAPABILITY_ID, section("## 5. Cloudflare Master Agent capability inventory", text), "CF")


def defects() -> set[str]:
    text = audit_text()
    return _ids(DEFECT_ID, section("## 8. Known bugs and risks found", text), "R")


def referenced() -> tuple[set[str], dict[str, set[Path]]]:
    """Every id written anywhere under ``tests/``, and where.

    This file is excluded: it names ids in its own helpers and would otherwise
    certify the whole inventory by reading it.
    """
    found: set[str] = set()
    where: dict[str, set[Path]] = {}
    for path in sorted(TESTS.rglob("*.py")):
        if path == Path(__file__).resolve() or SKIP_DIRS & set(path.parts):
            continue
        text = path.read_text(encoding="utf-8")
        for identifier in _ids(CAPABILITY_ID, text, "CF") | _ids(DEFECT_ID, text, "R"):
            found.add(identifier)
            where.setdefault(identifier, set()).add(path)
    return found, where


# --------------------------------------------------------------------------- #
# The inventory itself is intact
# --------------------------------------------------------------------------- #


def test_the_inventory_still_has_its_forty_six_capabilities() -> None:
    """A guard on the source of truth. If a row is deleted from the audit, the
    coverage test below would start passing for the wrong reason."""
    found = inventory()
    assert len(found) == 46, sorted(found)
    assert found == {f"CF-{number:02d}" for number in range(1, 47)}


def test_the_defect_list_still_has_its_thirteen_entries() -> None:
    found = defects()
    assert found == {f"R-{number:02d}" for number in range(1, 14)}, sorted(found)


def test_nothing_on_the_not_yet_list_is_outside_the_inventory() -> None:
    """A typo on that list would otherwise excuse a real id for ever."""
    known = inventory() | defects()
    assert set(NOT_YET) <= known, sorted(set(NOT_YET) - known)


def test_nothing_on_the_not_yet_list_is_actually_covered() -> None:
    """The list has to shrink as tests land, not linger as stale pessimism."""
    found, _ = referenced()
    stale = sorted(set(NOT_YET) & found)
    assert not stale, f"covered but still listed as not yet: {stale}"


# --------------------------------------------------------------------------- #
# Coverage
# --------------------------------------------------------------------------- #


def test_every_capability_has_a_test_or_a_stated_reason() -> None:
    found, _ = referenced()
    missing = sorted(identifier for identifier in inventory() if identifier not in found | set(NOT_YET))
    assert not missing, (
        f"{len(missing)} capabilities have no test and no entry in NOT_YET: {missing}. "
        "Add a test naming the id, or add it to NOT_YET with the reason."
    )


def test_every_known_defect_has_a_regression_test_or_a_stated_reason() -> None:
    found, _ = referenced()
    missing = sorted(identifier for identifier in defects() if identifier not in found | set(NOT_YET))
    assert not missing, f"{len(missing)} defects have no regression test: {missing}"


@pytest.mark.parametrize("identifier", sorted(f"CF-{n:02d}" for n in range(1, 47)))
def test_each_capability_individually(identifier: str) -> None:
    """One test per capability, so the report lists them by name.

    The aggregate test above fails as one line; this fails as a list of the
    particular capabilities that are uncovered, which is what a reader of the
    gate report needs.
    """
    found, _ = referenced()
    if identifier in NOT_YET:
        pytest.skip(f"{identifier} not covered yet: {NOT_YET[identifier]}")
    assert identifier in found, f"{identifier} has no test naming it"
