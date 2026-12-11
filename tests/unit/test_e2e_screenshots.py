"""The E2E screenshot isolation (``tests/e2e/screenshots.py``), in temporary directories only.

Twice a browser run replaced the dashboard captures in ``var/screenshots/`` (2026-12-10 and
2026-12-11). These tests prove the replacement cannot happen again without running a browser:
unique directories, exclusive files, collisions and parallel runs, and that a failed capture is
recorded rather than raised.
"""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path

import pytest

from tests.e2e.screenshots import ATTEMPTS, ScreenshotRun, new_run_directory, write_exclusive

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def test_each_run_gets_a_new_directory(tmp_path: Path) -> None:
    first = new_run_directory(tmp_path)
    second = new_run_directory(tmp_path)
    assert first != second
    assert first.is_dir()
    assert second.is_dir()
    assert first.name.startswith("e2e-")
    assert first.parent == tmp_path


def test_a_name_collision_picks_again_and_never_reuses(tmp_path: Path) -> None:
    tokens = iter(["aaaaaa", "aaaaaa", "bbbbbb"])
    first = new_run_directory(tmp_path, now=lambda: 0.0, token=lambda: next(tokens))
    (first / "keep.png").write_bytes(PNG)
    second = new_run_directory(tmp_path, now=lambda: 0.0, token=lambda: next(tokens))
    assert second != first
    assert second.name.endswith("bbbbbb")
    assert (first / "keep.png").read_bytes() == PNG


def test_endless_collisions_raise_instead_of_sharing(tmp_path: Path) -> None:
    new_run_directory(tmp_path, now=lambda: 0.0, token=lambda: "cccccc")
    with pytest.raises(FileExistsError):
        new_run_directory(tmp_path, now=lambda: 0.0, token=lambda: "cccccc")
    assert ATTEMPTS > 1


def test_parallel_runs_never_share_a_directory(tmp_path: Path) -> None:
    lock = threading.Lock()
    racers: list[Path] = []
    errors: list[BaseException] = []

    def racer(index: int) -> None:
        try:
            path = new_run_directory(tmp_path, token=lambda: f"{index:06x}")
            with lock:
                racers.append(path)
        except BaseException as error:  # pragma: no cover - reported below
            errors.append(error)

    pool = [threading.Thread(target=racer, args=(i,)) for i in range(16)]
    for t in pool:
        t.start()
    for t in pool:
        t.join()
    assert errors == []
    assert len(set(racers)) == 16


def test_an_existing_file_is_never_overwritten(tmp_path: Path) -> None:
    (tmp_path / "01-overview.png").write_bytes(PNG)
    before = hashlib.sha256((tmp_path / "01-overview.png").read_bytes()).hexdigest()
    with pytest.raises(FileExistsError):
        write_exclusive(tmp_path, "01-overview", b"new bytes")
    assert hashlib.sha256((tmp_path / "01-overview.png").read_bytes()).hexdigest() == before


@pytest.mark.parametrize("name", ["../escape", "a/b", "a\\b", "", ".hidden", "x" * 200, "ünïcode"])
def test_a_name_that_is_not_a_plain_stem_is_refused(tmp_path: Path, name: str) -> None:
    with pytest.raises(ValueError, match="not a plain screenshot name"):
        write_exclusive(tmp_path, name, PNG)
    assert list(tmp_path.iterdir()) == []


def test_the_run_creates_its_directory_only_on_the_first_capture(tmp_path: Path) -> None:
    run = ScreenshotRun(tmp_path / "shots")
    assert not (tmp_path / "shots").exists()
    path = run.save("01-overview", PNG)
    assert path is not None
    assert path.read_bytes() == PNG
    assert path.parent == run.directory
    assert run.save("02-new-analysis", PNG) is not None
    assert len(run.written) == 2


def test_a_failed_capture_is_recorded_and_not_raised(tmp_path: Path) -> None:
    run = ScreenshotRun(tmp_path)
    assert run.save("01-overview", PNG) is not None
    assert run.save("01-overview", b"again") is None
    assert run.save("../escape", PNG) is None
    assert len(run.failures) == 2
    assert run.directory is not None
    assert (run.directory / "01-overview.png").read_bytes() == PNG


def test_flat_files_beside_the_run_directories_are_untouched(tmp_path: Path) -> None:
    flat = {name: name.encode() * 10 for name in ("01-overview.png", "07-system-health.png")}
    for name, data in flat.items():
        (tmp_path / name).write_bytes(data)
    run = ScreenshotRun(tmp_path)
    for stem in ("01-overview", "07-system-health"):
        assert run.save(stem, PNG) is not None
    for name, data in flat.items():
        assert (tmp_path / name).read_bytes() == data
