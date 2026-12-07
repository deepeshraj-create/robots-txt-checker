"""Where a benchmark's evidence goes, and what every result carries.

§11 asks for reports "generated from actual runs" with "exact commands and raw
numbers"; §0.1 forbids fabricated figures and requires mock results to be
labelled. So every summary records the command line, the commit, the date, the
host and the result class, and the raw rows sit beside it as JSON Lines.

The class is ``fixture`` for everything this harness produces. Nothing here can
write ``live``: live results need approvals A1a-A1c, which have not been given.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import platform
import subprocess
import sys
from collections.abc import Iterable, Mapping, Sequence
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Final, Literal

__all__ = [
    "RESULT_CLASS",
    "host_metadata",
    "new_run_dir",
    "write_jsonl",
    "write_summary",
]

RESULT_CLASS: Final[Literal["fixture"]] = "fixture"
PACKAGES: Final = ("robots-intel", "httpx", "sqlalchemy", "fastapi", "uvicorn")
REPOSITORY: Final = Path(__file__).resolve().parents[1]


def new_run_dir(base: Path, name: str, *, now: dt.datetime | None = None) -> Path:
    """A fresh directory for one run's evidence, named by UTC time."""
    stamp = (now or dt.datetime.now(dt.UTC)).strftime("%Y%m%dT%H%M%SZ")
    path = base / f"{stamp}-{name}"
    suffix = 1
    while path.exists():
        suffix += 1
        path = base / f"{stamp}-{name}-{suffix}"
    path.mkdir(parents=True)
    return path


def _git(*args: str) -> str | None:
    try:
        completed = subprocess.run(  # noqa: S603 - fixed arguments, the local repository only
            ["git", *args],  # noqa: S607 - git on PATH, as every other project command assumes
            cwd=REPOSITORY,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError:
        return None
    return completed.stdout.strip() if completed.returncode == 0 else None


def _total_memory_bytes() -> int | None:
    if sys.platform == "win32":
        import ctypes  # noqa: PLC0415 - Windows only
        from ctypes import wintypes  # noqa: PLC0415

        class _Status(ctypes.Structure):
            _fields_ = (
                ("dwLength", wintypes.DWORD),
                ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_uint64),
                ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64),
                ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64),
                ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64),
            )

        status = _Status()
        status.dwLength = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return int(status.ullTotalPhys)
        return None
    else:  # noqa: RET505 - a platform branch, so mypy checks the other side as unreachable code
        try:
            return int(os.sysconf("SC_PAGE_SIZE")) * int(os.sysconf("SC_PHYS_PAGES"))
        except (ValueError, OSError, AttributeError):
            return None


def host_metadata(command: Sequence[str]) -> dict[str, object]:
    """Everything a reader needs to know about where and how a run happened."""
    versions: dict[str, str | None] = {}
    for package in PACKAGES:
        try:
            versions[package] = version(package)
        except PackageNotFoundError:
            versions[package] = None
    status = _git("status", "--porcelain")
    return {
        "result_class": RESULT_CLASS,
        "date_utc": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "command": list(command),
        "commit": _git("rev-parse", "HEAD"),
        "working_tree_clean": None if status is None else status == "",
        "host": {
            "os": platform.platform(),
            "machine": platform.machine(),
            "processor": platform.processor(),
            "cpu_count": os.cpu_count(),
            "memory_total_bytes": _total_memory_bytes(),
        },
        "python": {"version": sys.version.split()[0], "implementation": platform.python_implementation()},
        "packages": versions,
    }


def write_jsonl(path: Path, rows: Iterable[Mapping[str, object]]) -> int:
    count = 0
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
            count += 1
    return count


def write_summary(path: Path, summary: Mapping[str, object]) -> None:
    if summary.get("result_class", RESULT_CLASS) != RESULT_CLASS:
        msg = "this harness writes fixture results only"
        raise ValueError(msg)
    path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
