"""orjson stays out, and the library that answers for it does not have its four bugs.

Camoufox and fpgen ``import orjson``. Every orjson release up to 3.13.0 has unfixed
memory-safety and key-confusion bugs (PYSEC-2026-4403 to 4406), so ``uv.lock`` excludes it and
``meteorjson[orjson]``, the patched fork, answers the import (ADR 0037).

Each bug runs in a child process, because the unpatched library corrupts memory or crashes the
interpreter. ``PYTHONMALLOC=debug`` puts guard bytes round every allocation, so an overflow that
happens not to crash is still caught. All four checks fail against orjson 3.13.0.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from importlib import metadata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

needs_the_camoufox_extra = pytest.mark.skipif(
    not any(name == "camoufox" for name in metadata.packages_distributions()),
    reason="the camoufox extra, the only thing that needs this library, is not installed",
)

COLLIDING_KEYS = """
import json, orjson
first, second = (
    bytes.fromhex(start + "481ad9c6162636465666768696a6b6c6d6e6f70").decode()
    for start in ("e8beac3920044b3e2d41412cf", "e9beac3920044b3e2c41412cf")
)
expected = {first: 1, second: 2}
assert orjson.loads(json.dumps(expected, ensure_ascii=False)) == expected
# The cache outlives a document: the second key must not come back as the first.
assert orjson.loads(json.dumps({second: 2}, ensure_ascii=False)) == {second: 2}
"""

RELEASED_VIEW = """
import mmap, orjson
memory = mmap.mmap(-1, mmap.PAGESIZE)
memory[:3] = b"[1]"
view = memoryview(memory)[:3]
view.release()
memory.close()
try:
    orjson.loads(view)
except orjson.JSONDecodeError:
    pass
else:
    raise AssertionError("a released memoryview was read")
"""

FILL_THE_BUFFER = """
import json, orjson

def strings_up_to(left, size):
    '''Strings that leave `left` bytes of an output buffer of `size` without growing it.'''
    used, strings = 1, []
    while (length := min((size - used - 33) // 8, size - left - used - 3)) > 0:
        strings.append("x" * length)
        used += length + 3
    return strings

def check(value):
    assert orjson.dumps(value) == json.dumps(value, separators=(",", ":")).encode()
"""

NUMBERS_AFTER_STRINGS = (
    FILL_THE_BUFFER
    + """
for left in (50, 100, 500, 1000):
    strings = strings_up_to(left, (4096 - 40) * 16)
    check(strings + [-1.2345678901234567e-300] * (300 - len(strings)))
"""
)

CLOSING_BRACKETS = (
    FILL_THE_BUFFER
    + """
nested = "\\x01" * 22
for _ in range(250):
    nested = [nested]
for left in range(440, 520):
    check([*strings_up_to(left, 4096 - 40), nested])
"""
)


def in_a_child(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own interpreter and the constants above
        [sys.executable, "-c", code],
        env={**os.environ, "PYTHONMALLOC": "debug"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_the_lockfile_cannot_install_orjson() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    assert "orjson" in lock["manifest"]["excludes"]
    names = {package["name"] for package in lock["package"]}
    assert "orjson" not in names
    assert {"meteorjson", "meteorjson-orjson"} <= names


@needs_the_camoufox_extra
def test_orjson_is_not_installed_and_the_fork_answers_for_it() -> None:
    with pytest.raises(metadata.PackageNotFoundError):
        metadata.version("orjson")
    done = in_a_child(
        "import camoufox.utils, fpgen.utils, meteorjson\n"
        "assert camoufox.utils.orjson is meteorjson\n"
        "assert fpgen.utils.orjson is meteorjson\n"
    )
    assert done.returncode == 0, done.stderr


@needs_the_camoufox_extra
@pytest.mark.parametrize(
    "code",
    [
        pytest.param(COLLIDING_KEYS, id="PYSEC-2026-4403-colliding-keys"),
        pytest.param(NUMBERS_AFTER_STRINGS, id="PYSEC-2026-4404-numbers-after-strings"),
        pytest.param(RELEASED_VIEW, id="PYSEC-2026-4405-released-memoryview"),
        pytest.param(CLOSING_BRACKETS, id="PYSEC-2026-4406-closing-brackets"),
    ],
)
def test_the_known_orjson_bug_is_absent(code: str) -> None:
    done = in_a_child(code)
    assert done.returncode == 0, done.stderr[-2000:]
