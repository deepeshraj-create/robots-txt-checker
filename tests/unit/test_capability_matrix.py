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
    "R-10": (
        "Stage 10: the adapter benchmark must not assume a browser is better. LIMITATIONS 2.3 "
        "carries the honest Camoufox entry already."
    ),
}
"""Ids with no test yet, each with the reason.

Emptied at Gate 6 except R-10, which is a property of the Stage 10 adapter
benchmark and cannot be tested before that benchmark exists; the Gate 6 report
names it. An entry here is a statement that the capability is not covered, not
a way to make this file pass.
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
