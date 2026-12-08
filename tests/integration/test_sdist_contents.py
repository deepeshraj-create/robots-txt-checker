"""The built sdist and wheel carry what a release needs and nothing a developer left behind.

Issue 41: Grimp (import-linter's engine) writes ``.import_linter_cache/`` with its own nested
``.gitignore``. Git honours that file, so the directory never shows in ``git status``, but
hatchling reads only the root ``.gitignore``, so the directory went into the sdist.
``[tool.hatch.build.targets.sdist] exclude`` in ``pyproject.toml`` now keeps it out.

This builds both artefacts with the project's own tool, ``uv build``, offline, into a
temporary directory, and reads them back. It never touches the network. It skips, with the
reason, only when ``uv`` is not on PATH, or when uv's own error says that resolving
``build-system.requires`` failed because a named package was not in its cache while the
network was disabled (``classify_build_failure``). Any other failed build fails the test.

What it cannot see: the build reads the working tree, so a file that is untracked and not
ignored goes into this sdist as it would into any local build. Release artefacts are built
from a clean clone for that reason.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import pytest

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src" / "robots_intel"

# Directories a developer's tools leave in the tree. None may appear anywhere in the sdist.
DEVELOPMENT_DIRECTORIES = frozenset(
    {
        ".import_linter_cache",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".hypothesis",
        ".venv",
        "venv",
        "__pycache__",
        "var",
        "htmlcov",
    }
)
# Files that may carry secrets or local state. ``.env.example`` is the documented template
# and is meant to ship.
FORBIDDEN_FILE_NAMES = frozenset({".env", ".coverage"})

# What uv (0.10.6) prints when the build backend is not in its cache and the build is offline,
# reproduced with an empty UV_CACHE_DIR (the project path is replaced by a placeholder):
UV_BACKEND_NOT_CACHED = """\
Building source distribution...
  \u00d7 Failed to build `<project>`
  ├─▶ Failed to resolve requirements from `build-system.requires`
  ├─▶ No solution found when resolving: `hatchling`
  ╰─▶ Because hatchling was not found in the cache and you require hatchling,
      we can conclude that your requirements are unsatisfiable.

      hint: Packages were unavailable because the network was disabled. When
      the network is disabled, registry packages may only be read from the
      cache.
"""
# All three must be present together: the failure is in resolving the build backend, uv names
# the package it could not find in its cache, and uv says the network was disabled. Wording
# about the network or being offline alone is never enough.
_BUILD_REQUIRES_FAILED = "Failed to resolve requirements from `build-system.requires`"
_NETWORK_DISABLED = "Packages were unavailable because the network was disabled"
_NOT_IN_CACHE = re.compile(r"Because (?P<package>[A-Za-z0-9][A-Za-z0-9._-]*) was not found in the cache\b")


def classify_build_failure(output: str) -> str | None:
    """A skip reason if a failed offline build only lacked a cached build-backend package.

    ``None`` means the failure is the project's and the test must fail. uv wraps its error
    across lines with box-drawing characters, so whitespace and those characters are collapsed
    before matching.
    """
    text = re.sub(r"[\s│├╰─▶\u00d7]+", " ", output)
    missing = _NOT_IN_CACHE.search(text)
    if _BUILD_REQUIRES_FAILED not in text or _NETWORK_DISABLED not in text or missing is None:
        return None
    return (
        f"the build backend dependency {missing.group('package')!r} is not in uv's cache "
        "and the build runs offline"
    )


@dataclass(frozen=True)
class Built:
    sdist_members: frozenset[PurePosixPath]
    wheel_members: frozenset[PurePosixPath]


def _package_files() -> set[PurePosixPath]:
    """Every file of ``src/robots_intel`` a build should carry, relative to ``src``."""
    return {
        PurePosixPath(path.relative_to(ROOT / "src").as_posix())
        for path in PACKAGE.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
    }


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Built:
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("`uv` is not on PATH; the sdist cannot be built with the project's own tool")
    out = tmp_path_factory.mktemp("dist")
    completed = subprocess.run(  # noqa: S603 - fixed argv: uv, build, constant flags, a temp path
        [uv, "build", "--offline", "--out-dir", str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    output = completed.stdout + completed.stderr
    if completed.returncode != 0:
        reason = classify_build_failure(output)
        if reason is not None:
            pytest.skip(reason)
        pytest.fail(f"uv build failed with exit code {completed.returncode}:\n{output}")

    sdists = sorted(out.glob("*.tar.gz"))
    wheels = sorted(out.glob("*.whl"))
    assert len(sdists) == 1, f"expected one sdist, found {sdists}"
    assert len(wheels) == 1, f"expected one wheel, found {wheels}"

    with tarfile.open(sdists[0]) as archive:
        # Every member sits under ``<name>-<version>/``; drop that first component.
        sdist_members = frozenset(
            PurePosixPath(*PurePosixPath(member.name).parts[1:])
            for member in archive.getmembers()
            if member.isfile() and len(PurePosixPath(member.name).parts) > 1
        )
    with zipfile.ZipFile(wheels[0]) as archive:
        wheel_members = frozenset(
            PurePosixPath(name) for name in archive.namelist() if not name.endswith("/")
        )
    return Built(sdist_members=sdist_members, wheel_members=wheel_members)


@pytest.mark.slow
def test_the_sdist_leaves_out_development_caches(built: Built) -> None:
    leaked = sorted(
        str(member) for member in built.sdist_members if DEVELOPMENT_DIRECTORIES.intersection(member.parts)
    )
    assert leaked == []


@pytest.mark.slow
def test_the_import_linter_cache_in_particular_is_left_out(built: Built) -> None:
    """The exact defect of issue 41, named on its own so a regression reads plainly."""
    assert not any(".import_linter_cache" in member.parts for member in built.sdist_members)


@pytest.mark.slow
def test_the_sdist_leaves_out_env_files_but_keeps_the_template(built: Built) -> None:
    names = {member.name for member in built.sdist_members}
    assert names.isdisjoint(FORBIDDEN_FILE_NAMES)
    assert PurePosixPath(".env.example") in built.sdist_members


@pytest.mark.slow
def test_the_sdist_carries_the_whole_package_and_its_data(built: Built) -> None:
    expected = {PurePosixPath("src") / path for path in _package_files()}
    missing = sorted(str(path) for path in expected - built.sdist_members)
    assert missing == []
    for data in (
        "src/robots_intel/domain/bots/bots.yaml",
        "src/robots_intel/interfaces/dashboard/templates/base.html",
        "src/robots_intel/interfaces/dashboard/static/htmx.min.js",
        "src/robots_intel/py.typed",
    ):
        assert PurePosixPath(data) in built.sdist_members, data


@pytest.mark.slow
def test_the_sdist_carries_the_migrations_and_build_inputs(built: Built) -> None:
    migrations = {
        PurePosixPath(path.relative_to(ROOT).as_posix())
        for path in (ROOT / "migrations").rglob("*.py")
        if "__pycache__" not in path.parts
    }
    assert any(path.parent.name == "versions" for path in migrations), "no migration revisions found"
    missing = sorted(str(path) for path in migrations - built.sdist_members)
    assert missing == []
    for required in ("alembic.ini", "pyproject.toml", "uv.lock", "README.md"):
        assert PurePosixPath(required) in built.sdist_members, required


@pytest.mark.slow
def test_the_wheel_carries_exactly_the_package(built: Built) -> None:
    """Wheel packaging was not changed by issue 41: it still holds the package and its metadata only."""
    package = {member for member in built.wheel_members if member.parts[0] == "robots_intel"}
    others = sorted(
        str(member) for member in built.wheel_members - package if not member.parts[0].endswith(".dist-info")
    )
    assert others == []
    assert package == _package_files()


# --- the skip classification -------------------------------------------------------------


def test_a_backend_missing_from_the_cache_while_offline_is_a_skip_naming_it() -> None:
    reason = classify_build_failure(UV_BACKEND_NOT_CACHED)
    assert reason is not None
    assert "'hatchling'" in reason


def test_a_backend_dependency_missing_from_the_cache_is_a_skip_naming_that_dependency() -> None:
    output = UV_BACKEND_NOT_CACHED.replace(
        "Because hatchling was not found in the cache and you require hatchling,",
        "Because pathspec was not found in the cache and hatchling==1.33.0 depends on pathspec,",
    )
    reason = classify_build_failure(output)
    assert reason is not None
    assert "'pathspec'" in reason


def test_the_classification_survives_uv_wrapping_its_lines() -> None:
    output = UV_BACKEND_NOT_CACHED.replace(
        "Because hatchling was not found in the cache",
        "Because hatchling was not\n      │ found in the cache",
    )
    assert classify_build_failure(output) is not None


@pytest.mark.parametrize(
    "output",
    [
        pytest.param("error: the network was disabled\n", id="network-wording-alone"),
        pytest.param(
            "error: Failed to fetch: `https://pypi.org/simple/hatchling/`\n", id="fetch-wording-alone"
        ),
        pytest.param("warning: running offline\nerror: something else broke\n", id="offline-wording-alone"),
        pytest.param(
            UV_BACKEND_NOT_CACHED.replace(
                "Failed to resolve requirements from `build-system.requires`",
                "Failed to build the source distribution",
            ),
            id="not-a-build-requires-failure",
        ),
        pytest.param(
            UV_BACKEND_NOT_CACHED.replace(
                "Because hatchling was not found in the cache and you require hatchling,",
                "Because only hatchling<=1.33.0 is available and you require hatchling>=99,",
            ),
            id="unsatisfiable-backend-version",
        ),
        pytest.param(
            UV_BACKEND_NOT_CACHED.replace(
                "hint: Packages were unavailable because the network was disabled.", "hint: none."
            ),
            id="no-network-disabled-hint",
        ),
        pytest.param(
            "Building source distribution...\n"
            "  \u00d7 Failed to build `<project>`\n"
            "  ├─▶ The build backend returned an error\n"
            "  ╰─▶ Call to `hatchling.build.build_sdist` failed (exit code: 1)\n"
            "      ValueError: Field `tool.hatch.build.targets.sdist.exclude` must be an array of strings\n"
            "      hint: Packages were unavailable because the network was disabled.\n",
            id="packaging-configuration-error",
        ),
        pytest.param("", id="no-output"),
    ],
)
def test_any_other_failed_build_is_not_skipped(output: str) -> None:
    assert classify_build_failure(output) is None
