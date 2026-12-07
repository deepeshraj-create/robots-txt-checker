"""Process-tree memory and CPU of the platform under test, from the OS's own accounting.

The §8 target is **peak RSS** ("peak RSS under 500 MB without browsers"). This
module reports that figure only where it can be defended, and says NOT MEASURED
everywhere else. It never substitutes another memory measure.

* On Windows, RSS is the process **working set**; the OS keeps each process's
  lifetime maximum as ``PeakWorkingSetSize``. That is continuous, not sampled.
* A tree's peak RSS is defensible only when the tree was **one process for the
  whole run**: then it is that process's ``PeakWorkingSetSize``. For two or more
  processes there is no exact figure (summed working sets double-count shared
  pages; a sampled sum misses peaks between samples; a sum of per-process peaks
  adds maxima that need not coincide), so it is NOT MEASURED.
* "One process" is established without sampling: the platform runs inside a
  Windows **Job Object**, breakaway disallowed, so the OS adds every descendant,
  and ``JOBOBJECT_BASIC_ACCOUNTING_INFORMATION.TotalProcesses`` counts every
  process **ever** in the job, short-lived ones included.

Other figures are reported under their own names and decide nothing:
per-process peaks (never summed), the job's peak committed memory (commit, not
RSS), and a 100 ms timeline of process count and summed working set (an
observation, not a peak and not a bound).

**The interpreter matters.** A venv's ``python.exe`` on Windows is a launcher
that starts the base interpreter as a *child*, so launching it gives a
two-process tree, and a handle to it reads the launcher's few megabytes: the
parent-only trap. ``platform_interpreter`` therefore launches the base
interpreter with ``__PYVENV_LAUNCHER__`` set to the venv's ``python.exe``, the
variable CPython's own venv launcher sets, so the one process *is* the platform
and still uses the venv. The child reports ``sys.prefix`` and the harness checks
it.

Linux is designed (a cgroup v2 group and a kernel count of processes ever in
it, ``VmHWM`` for the peak) but not implemented or verified on this host: there
the tree peak RSS is reported NOT MEASURED, and only the root's last sampled
``VmHWM`` is shown, labelled as such.

Standard library only (``ctypes``); no dependency (approval A8).
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Final, Literal

__all__ = [
    "DEFAULT_INTERVAL_SECONDS",
    "GO_LINE",
    "ProcessPeak",
    "Sample",
    "TreeMemory",
    "TreeRun",
    "platform_interpreter",
    "run_in_tree",
    "wait_for_go",
]

DEFAULT_INTERVAL_SECONDS: Final = 0.1
"""Approved under A8. The timeline only; no decided figure depends on it."""

GO_LINE: Final = b"go\n"
"""Written to the child's stdin once it is in the job. Until then the child
does nothing but wait, so nothing it starts can escape the job."""

type Status = Literal["MEASURED", "NOT MEASURED"]


def wait_for_go() -> None:
    """The first thing a platform child does: wait until the harness has put it in the job."""
    line = sys.stdin.buffer.readline()
    if line != GO_LINE:
        msg = "the harness did not start this process (no go line on stdin)"
        raise SystemExit(msg)


def platform_interpreter() -> tuple[str, dict[str, str]]:
    """The executable and environment that make the platform one process.

    Outside a venv, or off Windows, ``sys.executable`` is the interpreter
    itself. Inside a venv on Windows it is a launcher, so the base interpreter
    is used with ``__PYVENV_LAUNCHER__`` (see the module docstring).
    """
    env = dict(os.environ)
    if sys.platform == "win32" and sys.prefix != sys.base_prefix:
        base = getattr(sys, "_base_executable", None)
        if isinstance(base, str) and Path(base).is_file():
            env["__PYVENV_LAUNCHER__"] = sys.executable
            return base, env
    return sys.executable, env


@dataclass(frozen=True, slots=True)
class ProcessPeak:
    """One process's own OS-tracked peak. Never summed into a tree figure."""

    pid: int
    role: Literal["root", "descendant"]
    peak_working_set_bytes: int | None
    source: str

    def as_dict(self) -> dict[str, object]:
        return {
            "pid": self.pid,
            "role": self.role,
            "peak_working_set_bytes": self.peak_working_set_bytes,
            "source": self.source,
        }


@dataclass(frozen=True, slots=True)
class Sample:
    """A timeline point: an observation, not a peak and not a bound."""

    elapsed_seconds: float
    process_count: int
    working_set_sum_bytes: int


@dataclass(frozen=True, slots=True)
class TreeMemory:
    """What the OS says about the platform's process tree for one run."""

    platform: str
    method: str
    sampling_interval_seconds: float
    total_processes: int | None
    """Every process ever in the tree (Windows job accounting). ``None`` if unknown."""
    tree_peak_rss_bytes: int | None
    tree_peak_rss_status: Status
    tree_peak_rss_reason: str
    per_process_peaks: tuple[ProcessPeak, ...] = ()
    job_peak_commit_bytes: int | None = None
    """``PeakJobMemoryUsed``: committed private memory. **Not RSS**; never compared with the RSS target."""
    cpu_user_seconds: float | None = None
    cpu_kernel_seconds: float | None = None
    root_peak_read_after_exit: bool | None = None
    samples: tuple[Sample, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "platform": self.platform,
            "method": self.method,
            "sampling_interval_seconds": self.sampling_interval_seconds,
            "total_processes": self.total_processes,
            "tree_peak_rss_bytes": self.tree_peak_rss_bytes,
            "tree_peak_rss_status": self.tree_peak_rss_status,
            "tree_peak_rss_reason": self.tree_peak_rss_reason,
            "per_process_peaks": [peak.as_dict() for peak in self.per_process_peaks],
            "per_process_peaks_note": "each process's own peak; never summed into a tree figure",
            "job_peak_commit_bytes": self.job_peak_commit_bytes,
            "job_peak_commit_note": (
                "committed private memory (commit, not RSS); never compared with an RSS target"
            ),
            "cpu_user_seconds": self.cpu_user_seconds,
            "cpu_kernel_seconds": self.cpu_kernel_seconds,
            "root_peak_read_after_exit": self.root_peak_read_after_exit,
            "samples_note": "sampled observation every interval: not a peak and not a bound",
            "samples": [
                {
                    "elapsed_seconds": round(s.elapsed_seconds, 4),
                    "process_count": s.process_count,
                    "working_set_sum_bytes": s.working_set_sum_bytes,
                }
                for s in self.samples
            ],
        }


@dataclass(frozen=True, slots=True)
class TreeRun:
    """A finished child process and what the OS recorded about its tree."""

    returncode: int
    wall_seconds: float
    memory: TreeMemory


def run_in_tree(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str] | None = None,
    stdout: IO[bytes] | None = None,
    stderr: IO[bytes] | None = None,
    interval: float = DEFAULT_INTERVAL_SECONDS,
    timeout: float = 600.0,
) -> TreeRun:
    """Start ``argv`` as the root of a measured tree, let it run, and report.

    The child must call ``wait_for_go()`` before anything else.
    """
    if interval <= 0:
        msg = "the sampling interval must be positive"
        raise ValueError(msg)
    if sys.platform == "win32":
        return _WindowsTree(interval).run(
            argv, cwd=cwd, env=env, stdout=stdout, stderr=stderr, timeout=timeout
        )
    else:  # noqa: RET505 - a platform branch, so mypy checks the other side as unreachable code
        return _run_unmeasured(
            argv, cwd=cwd, env=env, stdout=stdout, stderr=stderr, interval=interval, timeout=timeout
        )


# --------------------------------------------------------------------------- #
# Linux and other platforms: designed, not implemented (reported, not guessed)
# --------------------------------------------------------------------------- #


def _read_vmhwm(pid: int) -> int | None:
    try:
        text = Path(f"/proc/{pid}/status").read_text(encoding="ascii")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("VmHWM:"):
            return int(line.split()[1]) * 1024
    return None


def _run_unmeasured(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str] | None,
    stdout: IO[bytes] | None,
    stderr: IO[bytes] | None,
    interval: float,
    timeout: float,
) -> TreeRun:
    started = time.perf_counter()
    process = subprocess.Popen(  # noqa: S603 - argv is built by the harness, never from input
        list(argv),
        cwd=cwd,
        env=dict(env) if env is not None else None,
        stdin=subprocess.PIPE,
        stdout=stdout,
        stderr=stderr,
    )
    if process.stdin is None:  # pragma: no cover - stdin=PIPE always gives one
        raise RuntimeError("no stdin pipe to the child")
    process.stdin.write(GO_LINE)
    process.stdin.flush()
    last_hwm: int | None = None
    deadline = started + timeout
    while process.poll() is None:
        last_hwm = _read_vmhwm(process.pid) or last_hwm
        if time.perf_counter() > deadline:
            process.kill()
            break
        time.sleep(interval)
    returncode = process.wait()
    process.stdin.close()
    wall = time.perf_counter() - started
    memory = TreeMemory(
        platform=sys.platform,
        method=(
            "none: process-tree accounting is designed for Linux (cgroup v2) but not implemented or verified"
        ),
        sampling_interval_seconds=interval,
        total_processes=None,
        tree_peak_rss_bytes=None,
        tree_peak_rss_status="NOT MEASURED",
        tree_peak_rss_reason="no kernel count of every process in the tree is available here, so a "
        "one-process tree cannot be established",
        per_process_peaks=(ProcessPeak(process.pid, "root", last_hwm, "last sampled /proc VmHWM"),),
    )
    return TreeRun(returncode=returncode, wall_seconds=wall, memory=memory)


# --------------------------------------------------------------------------- #
# Windows: a Job Object
# --------------------------------------------------------------------------- #

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _PROCESS_TERMINATE: Final = 0x0001
    _PROCESS_SET_QUOTA: Final = 0x0100
    _PROCESS_VM_READ: Final = 0x0010
    _PROCESS_QUERY_LIMITED_INFORMATION: Final = 0x1000
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: Final = 0x2000
    _JobObjectBasicAccountingInformation: Final = 1
    _JobObjectBasicProcessIdList: Final = 3
    _JobObjectExtendedLimitInformation: Final = 9
    _MAX_PIDS: Final = 1024
    _HUNDRED_NS: Final = 1e-7

    class _BasicAccounting(ctypes.Structure):
        _fields_ = (
            ("TotalUserTime", ctypes.c_int64),
            ("TotalKernelTime", ctypes.c_int64),
            ("ThisPeriodTotalUserTime", ctypes.c_int64),
            ("ThisPeriodTotalKernelTime", ctypes.c_int64),
            ("TotalPageFaultCount", wintypes.DWORD),
            ("TotalProcesses", wintypes.DWORD),
            ("ActiveProcesses", wintypes.DWORD),
            ("TotalTerminatedProcesses", wintypes.DWORD),
        )

    class _BasicLimit(ctypes.Structure):
        _fields_ = (
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        )

    class _IoCounters(ctypes.Structure):
        _fields_ = (
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        )

    class _ExtendedLimit(ctypes.Structure):
        _fields_ = (
            ("BasicLimitInformation", _BasicLimit),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        )

    class _PidList(ctypes.Structure):
        _fields_ = (
            ("NumberOfAssignedProcesses", wintypes.DWORD),
            ("NumberOfProcessIdsInList", wintypes.DWORD),
            ("ProcessIdList", ctypes.c_size_t * _MAX_PIDS),
        )

    class _MemoryCounters(ctypes.Structure):
        _fields_ = (
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        )

    _k32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    _k32.SetInformationJobObject.restype = wintypes.BOOL
    _k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _k32.AssignProcessToJobObject.restype = wintypes.BOOL
    _k32.QueryInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
    )
    _k32.QueryInformationJobObject.restype = wintypes.BOOL
    _k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _k32.CloseHandle.restype = wintypes.BOOL
    _k32.K32GetProcessMemoryInfo.argtypes = (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD)
    _k32.K32GetProcessMemoryInfo.restype = wintypes.BOOL

    def _check(ok: object, what: str) -> None:
        if not ok:
            error = ctypes.get_last_error()
            msg = f"{what} failed (Windows error {error})"
            raise OSError(msg)

    def _memory(handle: int) -> _MemoryCounters | None:
        counters = _MemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        if not _k32.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return None
        return counters

    @dataclass
    class _WindowsTree:
        interval: float
        _job: int = 0
        _handles: dict[int, int] = field(default_factory=dict)
        _samples: list[Sample] = field(default_factory=list)

        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: Path,
            env: Mapping[str, str] | None,
            stdout: IO[bytes] | None,
            stderr: IO[bytes] | None,
            timeout: float,
        ) -> TreeRun:
            self._job = int(_k32.CreateJobObjectW(None, None) or 0)
            _check(self._job, "CreateJobObjectW")
            try:
                limits = _ExtendedLimit()
                # Kill whatever is left when the harness closes the job, so an
                # aborted benchmark never leaves a browser behind. Breakaway is
                # not allowed (no JOB_OBJECT_LIMIT_BREAKAWAY_OK), so every
                # descendant stays in the job.
                limits.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                _check(
                    _k32.SetInformationJobObject(
                        self._job,
                        _JobObjectExtendedLimitInformation,
                        ctypes.byref(limits),
                        ctypes.sizeof(limits),
                    ),
                    "SetInformationJobObject",
                )
                return self._launch_and_watch(
                    argv, cwd=cwd, env=env, stdout=stdout, stderr=stderr, timeout=timeout
                )
            finally:
                for handle in self._handles.values():
                    _k32.CloseHandle(handle)
                self._handles.clear()
                _k32.CloseHandle(self._job)

        def _launch_and_watch(
            self,
            argv: Sequence[str],
            *,
            cwd: Path,
            env: Mapping[str, str] | None,
            stdout: IO[bytes] | None,
            stderr: IO[bytes] | None,
            timeout: float,
        ) -> TreeRun:
            started = time.perf_counter()
            process = subprocess.Popen(  # noqa: S603 - argv is built by the harness, never from input
                list(argv),
                cwd=cwd,
                env=dict(env) if env is not None else None,
                stdin=subprocess.PIPE,
                stdout=stdout,
                stderr=stderr,
            )
            if process.stdin is None:  # pragma: no cover - stdin=PIPE always gives one
                raise RuntimeError("no stdin pipe to the child")
            root = int(
                _k32.OpenProcess(
                    _PROCESS_SET_QUOTA
                    | _PROCESS_TERMINATE
                    | _PROCESS_QUERY_LIMITED_INFORMATION
                    | _PROCESS_VM_READ,
                    False,
                    process.pid,
                )
                or 0
            )
            if not root:
                process.kill()
                process.wait()
                _check(root, "OpenProcess(root)")
            self._handles[process.pid] = root
            if not _k32.AssignProcessToJobObject(self._job, root):
                process.kill()
                process.wait()
                _check(False, "AssignProcessToJobObject")
            process.stdin.write(GO_LINE)
            process.stdin.flush()

            stop = threading.Event()
            sampler = threading.Thread(target=self._sample_until, args=(stop, started), daemon=True)
            sampler.start()
            try:
                returncode = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                returncode = process.wait()
            finally:
                stop.set()
                sampler.join(timeout=10)
                process.stdin.close()
            wall = time.perf_counter() - started
            return TreeRun(returncode=returncode, wall_seconds=wall, memory=self._report(process.pid))

        def _pids(self) -> list[int]:
            pids = _PidList()
            ok = _k32.QueryInformationJobObject(
                self._job, _JobObjectBasicProcessIdList, ctypes.byref(pids), ctypes.sizeof(pids), None
            )
            if not ok:
                return []
            return [int(pids.ProcessIdList[i]) for i in range(pids.NumberOfProcessIdsInList)]

        def _sample_until(self, stop: threading.Event, started: float) -> None:
            while not stop.is_set():
                self._sample(started)
                stop.wait(self.interval)
            self._sample(started)

        def _sample(self, started: float) -> None:
            pids = self._pids()
            total = 0
            for pid in pids:
                handle = self._handles.get(pid)
                if handle is None:
                    handle = int(
                        _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION | _PROCESS_VM_READ, False, pid)
                        or 0
                    )
                    if not handle:
                        continue
                    # Kept open until the end, so the process's own peak can
                    # still be read after it exits.
                    self._handles[pid] = handle
                counters = _memory(handle)
                if counters is not None:
                    total += int(counters.WorkingSetSize)
            self._samples.append(Sample(time.perf_counter() - started, len(pids), total))

        def _report(self, root_pid: int) -> TreeMemory:
            accounting = _BasicAccounting()
            _check(
                _k32.QueryInformationJobObject(
                    self._job,
                    _JobObjectBasicAccountingInformation,
                    ctypes.byref(accounting),
                    ctypes.sizeof(accounting),
                    None,
                ),
                "QueryInformationJobObject(accounting)",
            )
            limits = _ExtendedLimit()
            commit_peak: int | None = None
            if _k32.QueryInformationJobObject(
                self._job,
                _JobObjectExtendedLimitInformation,
                ctypes.byref(limits),
                ctypes.sizeof(limits),
                None,
            ):
                commit_peak = int(limits.PeakJobMemoryUsed)

            peaks: list[ProcessPeak] = []
            root_peak: int | None = None
            for pid, handle in self._handles.items():
                counters = _memory(handle)
                value = None if counters is None else int(counters.PeakWorkingSetSize)
                role: Literal["root", "descendant"] = "root" if pid == root_pid else "descendant"
                if role == "root":
                    root_peak = value
                peaks.append(ProcessPeak(pid, role, value, "PeakWorkingSetSize, read after the run"))

            total = int(accounting.TotalProcesses)
            status: Status
            if total == 1 and root_peak is not None:
                status, figure = "MEASURED", root_peak
                reason = (
                    "TotalProcesses == 1 (job accounting): the tree was one process; its PeakWorkingSetSize"
                )
            elif total != 1:
                status, figure = "NOT MEASURED", None
                reason = (
                    f"{total} processes were in the tree; Windows has no exact peak RSS for a "
                    "multi-process tree, and no other measure is substituted"
                )
            else:
                status, figure = "NOT MEASURED", None
                reason = "the root process's PeakWorkingSetSize could not be read after the run"

            return TreeMemory(
                platform="win32",
                method="Windows Job Object (breakaway disallowed); TotalProcesses from job accounting; "
                "PeakWorkingSetSize per process (the working set is Windows' counterpart of RSS)",
                sampling_interval_seconds=self.interval,
                total_processes=total,
                tree_peak_rss_bytes=figure,
                tree_peak_rss_status=status,
                tree_peak_rss_reason=reason,
                per_process_peaks=tuple(peaks),
                job_peak_commit_bytes=commit_peak,
                cpu_user_seconds=accounting.TotalUserTime * _HUNDRED_NS,
                cpu_kernel_seconds=accounting.TotalKernelTime * _HUNDRED_NS,
                root_peak_read_after_exit=root_peak is not None,
                samples=tuple(self._samples),
            )
