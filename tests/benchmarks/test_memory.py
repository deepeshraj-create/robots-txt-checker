"""Process-tree memory measurement (Stage 10 P1; benchmark plan §M; ADR 0026).

The §8 target is peak RSS. These tests pin down when the harness may state a
tree peak RSS (a one-process tree, counted by the OS) and that it says NOT
MEASURED otherwise, with no other measure substituted.

They start real processes inside a real Windows Job Object; nothing is mocked.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest

from benchmarks.memory import (
    DEFAULT_INTERVAL_SECONDS,
    GO_LINE,
    TreeMemory,
    TreeRun,
    platform_interpreter,
    run_in_tree,
    wait_for_go,
)

windows_only = pytest.mark.skipif(
    sys.platform != "win32", reason="the Job Object method is Windows-only (§M)"
)

REPOSITORY = Path(__file__).resolve().parents[2]
WAIT = "import sys; assert sys.stdin.buffer.readline() == b'go\\n'\n"
ALLOCATION = 80_000_000


def _run(tmp_path: Path, code: str, *, executable: str | None = None) -> tuple[TreeRun, str]:
    interpreter, env = platform_interpreter()
    out = tmp_path / "stdout.txt"
    with out.open("wb") as stdout:
        run = run_in_tree(
            [executable or interpreter, "-c", WAIT + code],
            cwd=REPOSITORY,
            env=None if executable else env,
            stdout=stdout,
            interval=0.05,
            timeout=120,
        )
    return run, out.read_text(encoding="utf-8").strip()


@windows_only
def test_a_one_process_tree_has_a_measured_peak_rss_that_survives_a_free(tmp_path: Path) -> None:
    run, output = _run(
        tmp_path,
        f"import time\nblock = bytearray({ALLOCATION})\ndel block\ntime.sleep(0.4)\nprint(sys.prefix)\n",
    )
    memory = run.memory
    assert run.returncode == 0
    assert memory.total_processes == 1
    assert memory.tree_peak_rss_status == "MEASURED"
    assert memory.tree_peak_rss_bytes is not None
    # The allocation was freed before exit; the OS-tracked peak still holds it.
    assert memory.tree_peak_rss_bytes >= ALLOCATION
    assert memory.root_peak_read_after_exit is True
    assert [p.role for p in memory.per_process_peaks] == ["root"]
    assert memory.per_process_peaks[0].peak_working_set_bytes == memory.tree_peak_rss_bytes
    assert memory.job_peak_commit_bytes is not None
    assert memory.cpu_user_seconds is not None
    assert memory.samples, "the 0.05 s sampler took no sample in 0.4 s"
    # The platform interpreter is one process and still the venv.
    assert output == sys.prefix


@windows_only
def test_a_descendant_is_counted_even_after_its_parent_exits_and_the_tree_is_not_measured(
    tmp_path: Path,
) -> None:
    code = (
        "import subprocess\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(1.5)'])\n"
        "print('parent exiting')\n"
    )
    run, output = _run(tmp_path, code)
    memory = run.memory
    assert output == "parent exiting"
    assert memory.total_processes is not None
    assert memory.total_processes >= 2
    assert memory.tree_peak_rss_status == "NOT MEASURED"
    assert memory.tree_peak_rss_bytes is None
    assert "processes were in the tree" in memory.tree_peak_rss_reason


@windows_only
def test_a_child_cannot_break_away_from_the_job(tmp_path: Path) -> None:
    code = (
        "import subprocess\n"
        "try:\n"
        "    subprocess.Popen([sys.executable, '-c', 'pass'], creationflags=0x01000000).wait()\n"
        "    print('escaped')\n"
        "except OSError:\n"
        "    print('refused')\n"
    )
    run, output = _run(tmp_path, code)
    assert output == "refused"
    assert run.memory.total_processes == 1


@windows_only
@pytest.mark.skipif(sys.prefix == sys.base_prefix, reason="only a venv has the launcher")
def test_the_venv_launcher_would_make_a_two_process_tree(tmp_path: Path) -> None:
    """Why ``platform_interpreter`` exists: the venv's python.exe is a launcher.

    Launched directly, the tree is the launcher plus the real interpreter, and
    a handle to the launcher reads only its own few megabytes, the parent-only
    figure §M forbids. The harness reports such a tree as NOT MEASURED.
    """
    run, _ = _run(tmp_path, f"block = bytearray({ALLOCATION})\n", executable=sys.executable)
    assert run.memory.total_processes == 2
    assert run.memory.tree_peak_rss_status == "NOT MEASURED"
    launcher = next(p for p in run.memory.per_process_peaks if p.role == "root")
    assert launcher.peak_working_set_bytes is not None
    assert launcher.peak_working_set_bytes < ALLOCATION


@pytest.mark.skipif(sys.platform == "win32", reason="the non-Windows report; Windows uses the Job Object")
def test_off_windows_the_tree_is_reported_not_measured(tmp_path: Path) -> None:
    run, _ = _run(tmp_path, "pass\n")
    assert run.memory.tree_peak_rss_status == "NOT MEASURED"
    assert run.memory.tree_peak_rss_bytes is None


def test_the_sampling_interval_must_be_positive(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="positive"):
        run_in_tree([sys.executable, "-c", "pass"], cwd=tmp_path, interval=0)


def test_the_default_interval_is_the_approved_100_ms() -> None:
    assert pytest.approx(0.1) == DEFAULT_INTERVAL_SECONDS


def test_a_child_refuses_to_start_without_the_go_line(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"later\n")))
    with pytest.raises(SystemExit):
        wait_for_go()
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(GO_LINE)))
    wait_for_go()


def test_the_report_labels_every_figure_for_what_it_is() -> None:
    memory = TreeMemory(
        platform="win32",
        method="test",
        sampling_interval_seconds=0.1,
        total_processes=3,
        tree_peak_rss_bytes=None,
        tree_peak_rss_status="NOT MEASURED",
        tree_peak_rss_reason="3 processes were in the tree",
        job_peak_commit_bytes=123,
    )
    report = memory.as_dict()
    assert report["tree_peak_rss_status"] == "NOT MEASURED"
    assert report["tree_peak_rss_bytes"] is None
    assert "not RSS" in str(report["job_peak_commit_note"])
    assert "never summed" in str(report["per_process_peaks_note"])
    assert "not a peak and not a bound" in str(report["samples_note"])
