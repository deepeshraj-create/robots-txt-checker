"""``docs/api/GUIDE.md`` is the human guide to the API, and guides drift.

The committed ``docs/api/openapi.json`` is the contract (kept current by
``scripts/export_openapi.py --check``). These tests tie the guide to it in both
directions: every operation in the contract is listed in the guide's route
table, and the table names no operation the contract does not have. They also
keep the guide free of anything that looks like a real credential, because its
examples are meant to be copied.
"""

from __future__ import annotations

import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs" / "api" / "GUIDE.md"
OPENAPI = ROOT / "docs" / "api" / "openapi.json"

HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "head", "options"})
ROUTE_ROW = re.compile(r"^\|\s*(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s*\|\s*`([^`]+)`\s*\|", re.MULTILINE)


def contract_operations() -> set[tuple[str, str]]:
    """``(METHOD, path)`` for every operation in the committed OpenAPI document."""
    document = json.loads(OPENAPI.read_text(encoding="utf-8"))
    return {
        (method.upper(), path)
        for path, operations in document["paths"].items()
        for method in operations
        if method in HTTP_METHODS
    }


def guide_operations() -> set[tuple[str, str]]:
    """``(METHOD, path)`` for every row of the guide's route tables."""
    return {(method, path) for method, path in ROUTE_ROW.findall(GUIDE.read_text(encoding="utf-8"))}


def test_the_guide_and_the_contract_exist() -> None:
    assert GUIDE.is_file()
    assert contract_operations(), "no operations parsed from openapi.json"
    assert guide_operations(), "no route rows parsed from GUIDE.md: the table format changed"


def test_every_contract_operation_is_in_the_guide() -> None:
    missing = sorted(contract_operations() - guide_operations())
    assert missing == [], f"operations missing from docs/api/GUIDE.md: {missing}"


def test_the_guide_names_no_operation_the_contract_lacks() -> None:
    unknown = sorted(guide_operations() - contract_operations())
    assert unknown == [], f"docs/api/GUIDE.md lists operations that do not exist: {unknown}"


def test_every_example_targets_loopback_only() -> None:
    """Examples are copied and run; none may point at a real host by default."""
    text = GUIDE.read_text(encoding="utf-8")
    bases = set(re.findall(r"https?://[A-Za-z0-9.-]+(?::\d+)?(?=/|\s|$)", text))
    servers = {base for base in bases if re.search(r":\d+$", base)}
    assert servers, "no example server address found"
    assert servers <= {"http://127.0.0.1:8000"}, sorted(servers)


def test_no_example_carries_a_credential() -> None:
    """A bearer value in the guide must be a variable, never a literal key."""
    text = GUIDE.read_text(encoding="utf-8")
    literals = [
        match for match in re.findall(r"Bearer\s+([^\s\"'`)]+)", text) if not match.startswith(("$", "<"))
    ]
    assert literals == [], f"literal bearer values in docs/api/GUIDE.md: {literals}"
