"""R-02 in ``docs/AUDIT.md``: no global mutable state.

The legacy matcher kept ``patternCache``, a module-level ``Map`` cleared at
20,000 entries — shared across every caller, grown by every call, and reset at
an arbitrary moment. The brief forbids that outside the composition root.

Two checks, because each catches what the other cannot. The source check finds
a container that *could* be mutated; the behavioural check proves twenty
thousand distinct patterns leave every module-level container of the matcher
exactly as it was.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from robots_intel.domain.robots import matcher
from robots_intel.domain.robots.matcher import match_path, select_group
from robots_intel.domain.robots.parser import parse_robots
from robots_intel.domain.status import ParserProfile

SRC = Path(__file__).resolve().parents[2] / "src" / "robots_intel"
PURE_PACKAGES = ("domain/robots", "domain/diagnostics")
MUTATORS = frozenset(
    {
        "append",
        "extend",
        "update",
        "clear",
        "pop",
        "popitem",
        "setdefault",
        "add",
        "discard",
        "remove",
        "insert",
    }
)
CACHES = frozenset({"lru_cache", "cache", "cached_property"})


def _modules() -> list[Path]:
    return sorted(path for package in PURE_PACKAGES for path in (SRC / package).glob("*.py"))


def _module_containers(tree: ast.Module) -> dict[str, bool]:
    """Module-level names bound to a mutable container, and whether each is ``Final``."""
    found: dict[str, bool] = {}
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            if isinstance(
                node.value, ast.Dict | ast.List | ast.Set | ast.DictComp | ast.ListComp | ast.SetComp
            ):
                found[node.target.id] = "Final" in ast.unparse(node.annotation)
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict | ast.List | ast.Set):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id != "__all__":
                    found[target.id] = False
    return found


@pytest.mark.parametrize("path", _modules(), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_r_02_no_pure_module_keeps_mutable_state(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    containers = _module_containers(tree)
    assert [name for name, final in containers.items() if not final] == [], (
        "module-level containers must be Final"
    )

    offences: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Global):
            offences.append(f"global {', '.join(node.names)} at line {node.lineno}")
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.ctx, ast.Store | ast.Del)
            and isinstance(node.value, ast.Name)
            and node.value.id in containers
        ):
            offences.append(f"{node.value.id}[...] written at line {node.lineno}")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            target = node.func.value
            if isinstance(target, ast.Name) and target.id in containers and node.func.attr in MUTATORS:
                offences.append(f"{target.id}.{node.func.attr}() at line {node.lineno}")
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            for decorator in node.decorator_list:
                name = ast.unparse(decorator).split("(")[0].split(".")[-1]
                if name in CACHES:
                    offences.append(f"@{name} on {node.name}")
    assert offences == []


def test_r_02_twenty_thousand_patterns_leave_the_matcher_unchanged() -> None:
    """Past the legacy cache's 20,000-entry clearing point, and nothing grew."""
    before = {
        name: len(value) for name, value in vars(matcher).items() if isinstance(value, dict | list | set)
    }
    lines = "\n".join(f"Disallow: /p{i}/*.x$" for i in range(20_001))
    parsed = parse_robots(f"User-agent: *\n{lines}\n".encode())
    selection = select_group(parsed, "AnyBot", profile=ParserProfile.RFC9309)
    first = [match_path(selection, f"/p{i}/a.x").allowed for i in range(0, 20_001, 997)]
    second = [match_path(selection, f"/p{i}/a.x").allowed for i in range(0, 20_001, 997)]
    after = {
        name: len(value) for name, value in vars(matcher).items() if isinstance(value, dict | list | set)
    }
    assert first == second
    assert not any(first)
    assert after == before
