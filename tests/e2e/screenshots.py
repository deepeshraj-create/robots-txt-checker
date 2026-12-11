"""Screenshot isolation for the dashboard E2E test.

Every test session writes to its own new directory under ``var/screenshots/``. The directory is
created with an exclusive ``mkdir`` and every file with an exclusive ``open(..., "xb")``, so no
capture can replace an earlier one: not a previous run's, not a parallel run's and not one of the
flat files written before 2026-12-11. A capture that cannot be written is recorded and skipped:
screenshots are evidence about the test, and a failure to write one never changes what the test
asserts about the application.
"""

from __future__ import annotations

import os
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

ATTEMPTS = 8
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


def new_run_directory(
    root: Path,
    *,
    now: Callable[[], float] = time.time,
    token: Callable[[], str] = lambda: secrets.token_hex(3),
) -> Path:
    """Create and return a directory that did not exist before this call.

    The name carries the UTC time, the process id and a random token. Creation is exclusive
    (``exist_ok=False``), so two runs that pick the same name cannot share it: the loser picks
    again. After ``ATTEMPTS`` collisions it raises rather than fall back to an existing one.
    """
    root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now()))
    for _ in range(ATTEMPTS):
        candidate = root / f"e2e-{stamp}-{os.getpid()}-{token()}"
        try:
            candidate.mkdir(exist_ok=False)
        except FileExistsError:
            continue
        return candidate
    msg = f"no unused screenshot directory under {root} after {ATTEMPTS} attempts"
    raise FileExistsError(msg)


def write_exclusive(directory: Path, name: str, data: bytes) -> Path:
    """Write ``<name>.png`` into ``directory`` only if no such file exists.

    ``name`` is a bare file stem: a separator, ``..`` or anything outside ``[A-Za-z0-9._-]`` is
    refused, so a capture cannot land outside its run directory.
    """
    if not _NAME.fullmatch(name) or ".." in name:
        msg = f"not a plain screenshot name: {name!r}"
        raise ValueError(msg)
    target = directory / f"{name}.png"
    with target.open("xb") as handle:
        handle.write(data)
    return target


@dataclass
class ScreenshotRun:
    """One session's captures: a lazily created directory, the files written, the failures."""

    root: Path
    directory: Path | None = None
    written: list[Path] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    def save(self, name: str, data: bytes) -> Path | None:
        """Write one capture; record and swallow any failure to do so."""
        try:
            if self.directory is None:
                self.directory = new_run_directory(self.root)
            path = write_exclusive(self.directory, name, data)
        except (OSError, ValueError) as error:
            self.failures.append(f"{name}: {type(error).__name__}: {error}")
            return None
        self.written.append(path)
        return path
