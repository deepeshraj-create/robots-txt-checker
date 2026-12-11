"""The section 12 commands exist in both task runners and run the same thing.

§12: "Provide a ``Makefile`` and a ``tasks.ps1`` (PowerShell) exposing the same
commands: setup, lint, typecheck, test, test-nocrawl, e2e, bench, run, migrate,
package." Approval A11 chose option (c): all ten in both files.

``make`` is not installed on the Windows host this was written on, so this
static check is the only verification the Makefile gets here; running it stays
UNVERIFIED until a host with make does.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SECTION_12 = (
    "setup",
    "lint",
    "typecheck",
    "test",
    "test-nocrawl",
    "e2e",
    "bench",
    "run",
    "migrate",
    "package",
)
KEPT_NAMES = ("install", "types", "nocrawl", "browser", "serve")


def _normalise(command: str) -> str:
    command = command.replace("@Rest", "").replace("$(ARGS)", "")
    return " ".join(command.split())


def _makefile_targets() -> dict[str, list[str]]:
    targets: dict[str, list[str]] = {}
    current: str | None = None
    for line in (ROOT / "Makefile").read_text(encoding="utf-8").splitlines():
        header = re.match(r"^([a-z][a-z0-9-]*):\s*$", line)
        if header:
            current = header.group(1)
            targets[current] = []
        elif line.startswith("\t") and current is not None:
            targets[current].append(_normalise(line.strip()))
        elif not line.strip():
            current = None
    return targets


def _tasks_blocks() -> dict[str, str]:
    text = (ROOT / "tasks.ps1").read_text(encoding="utf-8").replace("\r\n", "\n")
    switch = text[text.index("switch ($Task.ToLowerInvariant())") :]
    starts = list(re.finditer(r"^    '([a-z][a-z0-9-]*)' \{", switch, flags=re.MULTILINE))
    blocks: dict[str, str] = {}
    for index, match in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(switch)
        body = switch[match.start() : end].replace("`\n", " ")  # join backtick continuations
        blocks[match.group(1)] = _normalise(body)
    return blocks


def test_every_section_12_name_is_a_target_in_both_files() -> None:
    targets = _makefile_targets()
    blocks = _tasks_blocks()
    assert set(SECTION_12) <= set(targets)
    assert set(SECTION_12) <= set(blocks)
    phony = next(
        line
        for line in (ROOT / "Makefile").read_text(encoding="utf-8").splitlines()
        if line.startswith(".PHONY")
    )
    assert set(SECTION_12) <= set(phony.split()[1:])


@pytest.mark.parametrize("name", SECTION_12)
def test_each_makefile_recipe_runs_the_same_command_as_tasks_ps1(name: str) -> None:
    recipe = _makefile_targets()[name]
    assert recipe, f"the Makefile target {name} has no recipe"
    block = _tasks_blocks()[name]
    for command in recipe:
        assert command in block, f"{name}: {command!r} is not what tasks.ps1 runs"


def test_the_existing_task_names_are_kept() -> None:
    assert set(KEPT_NAMES) <= set(_tasks_blocks())


def test_run_never_reloads_and_binds_only_the_validated_setting() -> None:
    """Issue 46: ``run`` starts ``robots-intel serve``, which binds the validated
    ``server.host`` (loopback by default) and has no ``--host`` flag to override it."""
    for text in (_tasks_blocks()["run"], " ".join(_makefile_targets()["run"])):
        assert "uv run robots-intel serve" in text
        assert "uvicorn" not in text
        assert "--host" not in text
        assert "--reload" not in text


def test_serve_reloads_through_the_same_validated_command() -> None:
    text = _tasks_blocks()["serve"]
    assert "uv run robots-intel serve --reload" in text
    assert "uvicorn" not in text
    assert "--host" not in text


def test_bench_runs_the_harness_and_nothing_live() -> None:
    for text in (_tasks_blocks()["bench"], " ".join(_makefile_targets()["bench"])):
        assert "python -m benchmarks" in text
        assert "-m live" not in text
