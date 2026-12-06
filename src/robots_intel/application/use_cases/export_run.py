"""Build a run's report as a file and record it (Stage 9c, brief §7.7).

The use case owns the order of things; a :class:`ReportWriter` (one per format,
in ``infrastructure/reporting/exports.py``) owns the bytes. Origins are handed
to the writer one at a time from :meth:`StoredResults.iter_origins`, so memory
holds one origin's analysis, not the run's — the brief's "large reports stream
instead of loading into memory".

Nothing here makes a request: every origin is rebuilt from stored bytes.
Nothing is added that the stored run does not hold. What an export leaves out
by request (``include_diagnostics=False``, ``include_history=False``) is
recorded in the file's own ``options`` so a reader can tell "excluded" from
"none found".
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from robots_intel.application.ports.repositories import ExportRecord, RunRecord, UnitOfWork
from robots_intel.application.ports.system import Clock, IdGenerator
from robots_intel.application.use_cases.history_changes import HistoryChanges
from robots_intel.application.use_cases.stored_results import StoredOrigin, StoredResults
from robots_intel.domain.bots.models import BotCatalogue
from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.urls.models import RejectedInput

__all__ = [
    "REPORT_FORMATS",
    "ExportContext",
    "ExportItem",
    "ExportOptions",
    "ExportRun",
    "ReportWriter",
]

REPORT_FORMATS = ("json", "csv", "xlsx", "txt")


@dataclass(frozen=True, slots=True)
class ExportOptions:
    include_history: bool = False
    include_diagnostics: bool = True

    def as_dict(self) -> dict[str, object]:
        return {"include_history": self.include_history, "include_diagnostics": self.include_diagnostics}


@dataclass(frozen=True, slots=True)
class ExportContext:
    """What a writer needs besides the origins."""

    export_id: str
    run: RunRecord
    rejected: tuple[RejectedInput, ...]
    catalogue: BotCatalogue | None
    options: ExportOptions
    generated_at: datetime


@dataclass(frozen=True, slots=True)
class ExportItem:
    """One origin, plus its history explanation when history was asked for and exists."""

    stored: StoredOrigin
    changes: HistoryChanges | None = None


class ReportWriter(Protocol):
    report_format: str
    media_type: str
    extension: str

    async def write(self, context: ExportContext, items: AsyncIterator[ExportItem]) -> tuple[str, int]:
        """Write the file; return ``(path, size_bytes)``. Remove any partial file on failure."""
        ...


@dataclass(slots=True)
class ExportRun:
    stored: StoredResults
    unit_of_work: Callable[[], UnitOfWork]
    writers: Mapping[str, ReportWriter]
    clock: Clock
    ids: IdGenerator

    async def __call__(
        self, run_id: str, report_format: str, options: ExportOptions | None = None
    ) -> ExportRecord | None:
        """The export's record, or ``None`` if there is no such run."""
        chosen = options or ExportOptions()
        writer = self.writers.get(report_format)
        if writer is None:
            msg = f"no writer for report format {report_format!r}"
            raise ConfigurationError(msg)
        async with self.unit_of_work() as uow:
            run = await uow.runs.get(run_id)
            if run is None:
                return None
            rejected = await uow.runs.list_rejected_inputs(run_id)
        context = ExportContext(
            export_id=self.ids.new_id("exp"),
            run=run,
            rejected=rejected,
            catalogue=self.stored.catalogue,
            options=chosen,
            generated_at=self.clock.now(),
        )
        path, size = await writer.write(context, self._items(run_id, chosen))
        record = ExportRecord(
            export_id=context.export_id,
            run_id=run_id,
            report_format=report_format,
            created_at=context.generated_at,
            size_bytes=size,
            path=path,
            options=chosen.as_dict(),
        )
        async with self.unit_of_work() as uow:
            await uow.exports.add(record)
            await uow.commit()
        return record

    async def _items(self, run_id: str, options: ExportOptions) -> AsyncIterator[ExportItem]:
        explain = self.stored.history_changes
        async for stored in self.stored.iter_origins(run_id):
            changes = None
            if options.include_history and stored.snapshots and explain is not None:
                changes = await explain(stored.record.origin_id)
            yield ExportItem(stored=stored, changes=changes)
