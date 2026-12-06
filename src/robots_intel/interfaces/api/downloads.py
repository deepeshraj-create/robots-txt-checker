"""Finding an export's file on disk, shared by the API and the dashboard (Stage 9c/9d, ADR 0023).

One lookup, so the two download routes cannot drift: the record is found by id,
must belong to the run in the URL, and its stored path must resolve inside
``analysis.export_dir``. A caller never names a path.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from robots_intel.application.ports.repositories import ExportRecord
from robots_intel.interfaces.composition import Container

__all__ = ["EXPORT_MEDIA", "ExportFile", "find_export_file"]

EXPORT_MEDIA = {
    "json": "application/json",
    "csv": "application/zip",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "txt": "text/plain; charset=utf-8",
}


@dataclass(frozen=True, slots=True)
class ExportFile:
    record: ExportRecord
    path: Path

    @property
    def media_type(self) -> str:
        return EXPORT_MEDIA.get(self.record.report_format, "application/octet-stream")

    @property
    def filename(self) -> str:
        return f"robots-intel-{self.record.run_id}-{self.record.export_id}{self.path.suffix}"


def _inside(export_dir: str, stored: str) -> Path | None:
    """The stored path, only if it is a file inside the export directory (a tampered row cannot escape it)."""
    root = Path(export_dir).resolve()
    path = Path(stored).resolve()
    return path if path.is_relative_to(root) and path.is_file() else None


async def find_export_file(container: Container, run_id: str, export_id: str) -> ExportFile | str:
    """The file, or the problem code: ``export_not_found`` or ``export_file_missing``."""
    async with container.unit_of_work() as uow:
        record = await uow.exports.get(export_id)
    if record is None or record.run_id != run_id:
        return "export_not_found"
    path = await asyncio.to_thread(_inside, container.settings.analysis.export_dir, record.path)
    if path is None:
        return "export_file_missing"
    return ExportFile(record=record, path=path)
