"""The four export formats (Stage 9c, brief §7.7, ADR 0023).

Every writer takes origins one at a time and writes as it goes; none builds
the whole report in memory.

* **JSON** — the same document ``build_report`` produces for the CLI, per
  origin through the same function (:func:`json_report.origin_document`),
  streamed. The ``run`` block is written *last*, because its counts are taken
  while the origins stream past. The structure is described by the committed
  ``docs/api/report.schema.json``, and a test validates exports against it.
* **CSV** — a ZIP of one CSV per table (:mod:`.tables`): ``origins.csv`` (one
  row per origin), ``rules.csv``, ``bot_policies.csv``, ``warnings.csv``,
  ``findings.csv``, ``directives.csv`` and, when asked, ``history.csv``. Each
  table goes to its own temporary file as origins arrive, then into the ZIP.
* **XLSX** — openpyxl's write-only workbook, sheets Summary, Origins, Bot
  Matrix, Rules, Warnings, Diagnostics, History; frozen header row and an
  autofilter on every sheet.
* **TXT** — a human summary.

robots.txt is untrusted, so every cell is defused: a text value that a
spreadsheet would run as a formula (``= + - @``, tab, CR) is prefixed with
``'`` in CSV, and stored as a string, never a formula, in XLSX. Characters XML
cannot hold are replaced with U+FFFD. Nothing is fetched to build an export.
"""

from __future__ import annotations

import contextlib
import csv
import json
import re
import tempfile
import zipfile
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Final

from robots_intel.application.use_cases.collect_history import HistoryOutcome
from robots_intel.application.use_cases.discover_hosts import DiscoveryOutcome
from robots_intel.application.use_cases.export_run import ExportContext, ExportItem, ReportWriter
from robots_intel.domain.status import HistoricalStatus, RetrievalStatus
from robots_intel.infrastructure.reporting.json_report import (
    LIMITS_NOTE,
    REPORT_VERSION,
    SCHEMA_VERSION,
    catalogue_document,
    origin_document,
)
from robots_intel.infrastructure.reporting.tables import (
    FINDINGS,
    HISTORY,
    ORIGINS,
    RULES,
    TABLES,
    WARNINGS,
    Cell,
    Row,
    Table,
    rows_for,
)

__all__ = ["CsvZipWriter", "ExportDirectory", "JsonWriter", "TxtWriter", "XlsxWriter", "writers"]

_FORMULA_START: Final = ("=", "+", "-", "@", "\t", "\r")
_ILLEGAL_XML: Final = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
XLSX_CELL_LIMIT: Final = 32_767
_SUCCEEDED: Final = (RetrievalStatus.SUCCESS, RetrievalStatus.REDIRECTED_SUCCESS)


def defuse(value: Cell) -> Cell:
    """A text cell a spreadsheet would execute is prefixed with ``'`` (CSV)."""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


@dataclass(frozen=True, slots=True)
class ExportDirectory:
    """Where files go: ``<root>/<run_id>/<export_id>.<ext>``. Ids are generated, never caller text."""

    root: Path

    def path_for(self, context: ExportContext, extension: str) -> Path:
        folder = self.root / _safe(context.run.run_id)
        folder.mkdir(parents=True, exist_ok=True)
        return folder / f"{_safe(context.export_id)}.{extension}"


def _safe(ident: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "_", ident)
    return cleaned or "_"


@contextlib.contextmanager
def _atomic(target: Path, mode: str = "wb") -> Iterator[IO[Any]]:
    """Write to a temporary file beside ``target`` and rename on success; delete on failure."""
    text = "b" not in mode
    handle = tempfile.NamedTemporaryFile(  # noqa: SIM115 - closed below in every path
        mode,
        dir=target.parent,
        prefix=".partial-",
        delete=False,
        encoding="utf-8" if text else None,
        newline="" if text else None,
    )
    try:
        yield handle
        handle.close()
        Path(handle.name).replace(target)
    except BaseException:
        handle.close()
        Path(handle.name).unlink(missing_ok=True)
        raise


def _size(path: Path) -> int:
    return path.stat().st_size


class _Counts:
    """The run block's counts, taken while origins stream past."""

    def __init__(self) -> None:
        self.origins = 0
        self.completed = 0
        self.readable = 0

    def add(self, item: ExportItem) -> None:
        analysis = item.stored.analysis
        self.origins += 1
        self.completed += analysis.execution.status in _SUCCEEDED
        self.readable += analysis.readable

    @property
    def failed(self) -> int:
        return self.origins - self.completed


# --------------------------------------------------------------------------- #
# JSON
# --------------------------------------------------------------------------- #


def _origin_json(item: ExportItem, context: ExportContext) -> dict[str, Any]:
    stored = item.stored
    record = stored.record
    history = None
    if context.options.include_history and record.historical_status is not HistoricalStatus.NOT_REQUESTED:
        history = HistoryOutcome(record.historical_status, snapshots=stored.snapshots)
    analysis = stored.analysis
    if not context.options.include_diagnostics:
        import dataclasses  # noqa: PLC0415

        analysis = dataclasses.replace(analysis, diagnosis=None)
    document = origin_document(
        analysis,
        record.origin_id,
        DiscoveryOutcome(record.discovery_status, hosts=stored.discovered),
        history,
        item.changes,
    )
    if stored.catalogue_note:
        document["notes"] = [*document["notes"], stored.catalogue_note]
    return document


def _dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


@dataclass(slots=True)
class JsonWriter:
    directory: ExportDirectory
    report_format: str = "json"
    media_type: str = "application/json"
    extension: str = "json"

    async def write(self, context: ExportContext, items: AsyncIterator[ExportItem]) -> tuple[str, int]:
        target = self.directory.path_for(context, self.extension)
        counts = _Counts()
        with _atomic(target, "w") as raw:
            out: IO[str] = raw
            head = {
                "schema_version": SCHEMA_VERSION,
                "report_version": REPORT_VERSION,
                "generated_at": context.generated_at.isoformat(),
                "export": {"export_id": context.export_id, "options": context.options.as_dict()},
                "inputs": {
                    "rejected": [
                        {
                            "source": r.provenance.source,
                            "row": r.provenance.row,
                            "original": r.provenance.original,
                            "code": r.code,
                            "reason": r.reason,
                        }
                        for r in context.rejected
                    ],
                    "duplicates": [],
                    "duplicates_note": "Duplicate input rows are collapsed before a run is stored; "
                    "a stored run does not keep them.",
                },
                "bot_catalogue": catalogue_document(context.catalogue),
            }
            out.write(_dump(head)[:-1])
            out.write(', "origins": [')
            first = True
            async for item in items:
                counts.add(item)
                out.write(("" if first else ", ") + _dump(_origin_json(item, context)))
                first = False
            run = context.run
            out.write(
                '], "run": '
                + _dump(
                    {
                        "run_id": run.run_id,
                        "state": str(run.state),
                        "origin_count": counts.origins,
                        "completed_count": counts.completed,
                        "failed_count": counts.failed,
                        "readable_count": counts.readable,
                        "note": run.note,
                    }
                )
                + "}"
            )
        return str(target), _size(target)


# --------------------------------------------------------------------------- #
# CSV (a ZIP of tables)
# --------------------------------------------------------------------------- #


def _tables(context: ExportContext) -> tuple[Table, ...]:
    chosen = [t for t in TABLES if t is not HISTORY or context.options.include_history]
    if not context.options.include_diagnostics:
        chosen = [t for t in chosen if t is not FINDINGS]
    return tuple(chosen)


def _origin_cells(row: Row, include_diagnostics: bool) -> Row:
    if include_diagnostics:
        return row
    hidden = {
        "provider_indicated",
        "provider_confidence",
        "challenge_class",
        "root_cause",
        "root_cause_score",
    }
    return tuple(None if name in hidden else value for name, value in zip(ORIGINS.columns, row, strict=True))


@dataclass(slots=True)
class CsvZipWriter:
    directory: ExportDirectory
    report_format: str = "csv"
    media_type: str = "application/zip"
    extension: str = "zip"

    async def write(self, context: ExportContext, items: AsyncIterator[ExportItem]) -> tuple[str, int]:
        target = self.directory.path_for(context, self.extension)
        tables = _tables(context)
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".tables-") as scratch:
            files: dict[str, IO[str]] = {}
            writers: dict[str, Any] = {}
            try:
                for table in tables:
                    # Local scratch files written in small rows; the whole export runs in one
                    # request, and its blocking writes are bounded by the row size (ADR 0023).
                    opened = (Path(scratch) / f"{table.name}.csv").open("w", encoding="utf-8", newline="")
                    files[table.name] = opened
                    writers[table.name] = csv.writer(opened)
                    writers[table.name].writerow(table.columns)
                async for item in items:
                    for table in tables:
                        for row in rows_for(table, item.stored):
                            cells = (
                                _origin_cells(row, context.options.include_diagnostics)
                                if table is ORIGINS
                                else row
                            )
                            writers[table.name].writerow(["" if c is None else defuse(c) for c in cells])
            finally:
                for handle in files.values():
                    handle.close()
            with (
                _atomic(target) as out,
                zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive,
            ):
                for table in tables:
                    archive.write(Path(scratch) / f"{table.name}.csv", arcname=f"{table.name}.csv")
                archive.writestr("README.txt", _csv_readme(context))
        return str(target), _size(target)


def _csv_readme(context: ExportContext) -> str:
    return (
        f"robots-intel export {context.export_id} of run {context.run.run_id}\n"
        f"generated {context.generated_at.isoformat()}; options {context.options.as_dict()}\n\n"
        "origins.csv has one row per origin; the other files have one row per rule, bot, warning,\n"
        "finding, directive line or archived snapshot, keyed by `origin`.\n"
        "An empty cell means the value is not known (for example, no robots.txt was read).\n"
        "provider_indicated is never a confirmation. bot_verified=False means the catalogue\n"
        "entry's operator details were not checked against the operator's own page.\n"
        "Sitemap URLs are as declared in robots.txt; they were never fetched.\n"
        "A cell starting with ' had that character added so a spreadsheet will not run it.\n\n"
        f"{LIMITS_NOTE}\n"
    )


# --------------------------------------------------------------------------- #
# XLSX
# --------------------------------------------------------------------------- #

_SHEETS: Final = (
    ("Origins", ORIGINS),
    ("Rules", RULES),
    ("Warnings", WARNINGS),
    ("Diagnostics", FINDINGS),
    ("History", HISTORY),
)


def _xlsx_text(value: str) -> str:
    cleaned = _ILLEGAL_XML.sub("�", value)
    if len(cleaned) > XLSX_CELL_LIMIT:
        marker = " [truncated: longer than an Excel cell holds]"
        cleaned = cleaned[: XLSX_CELL_LIMIT - len(marker)] + marker
    return cleaned


def _column_letter(index: int) -> str:
    from openpyxl.utils import get_column_letter  # noqa: PLC0415

    return str(get_column_letter(index))


@dataclass(slots=True)
class _Sheet:
    sheet: Any
    width: int
    rows: int = 1

    def append(self, cells: Row) -> None:
        from openpyxl.cell import WriteOnlyCell  # noqa: PLC0415

        out = []
        for value in cells:
            if isinstance(value, str):
                cell = WriteOnlyCell(self.sheet, value=_xlsx_text(value))
                cell.data_type = "s"  # never a formula, whatever the text starts with
                out.append(cell)
            else:
                out.append(value)
        self.sheet.append(out)
        self.rows += 1

    def finish(self) -> None:
        self.sheet.auto_filter.ref = f"A1:{_column_letter(max(self.width, 1))}{self.rows}"


@dataclass(slots=True)
class XlsxWriter:
    directory: ExportDirectory
    report_format: str = "xlsx"
    media_type: str = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    extension: str = "xlsx"

    async def write(self, context: ExportContext, items: AsyncIterator[ExportItem]) -> tuple[str, int]:
        import openpyxl  # noqa: PLC0415

        target = self.directory.path_for(context, self.extension)
        workbook = openpyxl.Workbook(write_only=True)
        tokens = tuple(entry.token for entry in context.catalogue.entries) if context.catalogue else ()

        def sheet(title: str, columns: tuple[str, ...]) -> _Sheet:
            ws = workbook.create_sheet(title)
            ws.freeze_panes = "A2"
            made = _Sheet(ws, len(columns), rows=0)
            made.append(columns)
            return made

        summary = sheet("Summary", ("field", "value"))
        # The brief's order: Summary, Origins, Bot Matrix, Rules, Warnings, Diagnostics, History.
        sheets = {"origins": sheet("Origins", ORIGINS.columns)}
        matrix = sheet("Bot Matrix", ("origin", "policy_status", *tokens))
        sheets.update({table.name: sheet(title, table.columns) for title, table in _SHEETS[1:]})
        counts = _Counts()
        async for item in items:
            counts.add(item)
            stored = item.stored
            for _, table in _SHEETS:
                if table is HISTORY and not context.options.include_history:
                    continue
                if table is FINDINGS and not context.options.include_diagnostics:
                    continue
                for row in rows_for(table, stored):
                    sheets[table.name].append(
                        _origin_cells(row, context.options.include_diagnostics) if table is ORIGINS else row
                    )
            verdicts = {p.bot.token: str(p.verdict) for p in stored.analysis.bots}
            matrix.append(
                (
                    stored.record.origin.key,
                    str(stored.analysis.policy_status),
                    *(verdicts.get(t) for t in tokens),
                )
            )
        if not context.options.include_history:
            sheets["history"].append(("History was not requested for this export.",))
        if not context.options.include_diagnostics:
            sheets["findings"].append(("Diagnostics were excluded from this export.",))
        run = context.run
        for key, value in (
            ("run_id", run.run_id),
            ("state", str(run.state)),
            ("note", run.note),
            ("origins", counts.origins),
            ("completed (robots.txt answered)", counts.completed),
            ("failed", counts.failed),
            ("rules were read", counts.readable),
            ("rejected inputs", len(context.rejected)),
            ("export_id", context.export_id),
            ("generated_at", context.generated_at.isoformat()),
            ("include_history", context.options.include_history),
            ("include_diagnostics", context.options.include_diagnostics),
            ("schema_version", SCHEMA_VERSION),
            ("report_version", REPORT_VERSION),
            ("limits", LIMITS_NOTE),
            ("provider column", "indicated by evidence, never confirmed"),
            ("bot catalogue", "unverified entries are marked bot_verified = False"),
        ):
            summary.append((key, value))
        for made in (summary, *sheets.values(), matrix):
            made.finish()
        with _atomic(target) as out:
            workbook.save(out)
        return str(target), _size(target)


# --------------------------------------------------------------------------- #
# TXT
# --------------------------------------------------------------------------- #


def _txt_origin(item: ExportItem, context: ExportContext) -> str:
    stored = item.stored
    analysis = stored.analysis
    execution = analysis.execution
    lines = [
        f"== {stored.record.origin.key}",
        f"   robots.txt: {stored.record.origin.robots_url}",
        f"   retrieval: {analysis.retrieval_status}"
        f" (HTTP {execution.http_status if execution.http_status is not None else 'none'},"
        f" {len(stored.attempts)} attempt(s), last adapter {execution.adapter})",
        f"   policy: {analysis.policy_status}",
    ]
    parse = analysis.parse
    if parse is None:
        lines.append("   rules: not read — every bot's verdict is unknown, which is not permission")
    else:
        rules = sum(len(g.rules) for g in parse.groups)
        lines.append(
            f"   rules: {len(parse.groups)} group(s), {rules} rule(s), parser {parse.parser_version}"
        )
        if parse.sitemaps:
            lines.append(f"   sitemaps declared (never fetched): {len(parse.sitemaps)}")
    blocked = [p.bot.token for p in analysis.bots if str(p.verdict) == "fully_blocked"]
    partial = [p.bot.token for p in analysis.bots if str(p.verdict) == "partially_blocked"]
    if blocked:
        lines.append(f"   fully blocked bots: {', '.join(blocked)}")
    if partial:
        lines.append(f"   partially blocked bots: {', '.join(partial)}")
    if analysis.warnings:
        lines.append(f"   warnings: {len(analysis.warnings)}")
        lines.extend(f"     - [{w.code}] {w.message}" for w in analysis.warnings[:10])
    diagnosis = analysis.diagnosis
    if context.options.include_diagnostics and diagnosis is not None:
        d = diagnosis.diagnosis
        lines.append(
            f"   provider: {d.provider.provider} ({d.provider.confidence}; a provider is never confirmed)"
        )
        if d.root_cause is not None:
            lines.append(
                f"   root cause: {d.root_cause.cause} ({d.root_cause.score:.2f}) — {d.root_cause.explanation}"
            )
    if context.options.include_history and stored.snapshots:
        lines.append(f"   archived snapshots: {len(stored.snapshots)}")
    if stored.catalogue_note:
        lines.append(f"   note: {stored.catalogue_note}")
    return "\n".join(_ILLEGAL_XML.sub("�", line) for line in lines) + "\n\n"


@dataclass(slots=True)
class TxtWriter:
    directory: ExportDirectory
    report_format: str = "txt"
    media_type: str = "text/plain; charset=utf-8"
    extension: str = "txt"

    async def write(self, context: ExportContext, items: AsyncIterator[ExportItem]) -> tuple[str, int]:
        target = self.directory.path_for(context, self.extension)
        counts = _Counts()
        with _atomic(target, "w") as out:
            run = context.run
            out.write(f"robots.txt intelligence report — run {run.run_id} ({run.state})\n")
            out.write(f"generated {context.generated_at.isoformat()}, export {context.export_id}\n")
            if run.note:
                out.write(f"note: {run.note}\n")
            out.write(f"{LIMITS_NOTE}\n\n")
            async for item in items:
                counts.add(item)
                out.write(_txt_origin(item, context))
            out.write(
                f"-- {counts.origins} origin(s): {counts.completed} answered, {counts.failed} failed, "
                f"{counts.readable} with rules read; {len(context.rejected)} input(s) rejected\n"
            )
            for rejected in context.rejected:
                out.write(f"   rejected {rejected.provenance.describe()}: {rejected.reason}\n")
        return str(target), _size(target)


def writers(root: Path) -> dict[str, ReportWriter]:
    directory = ExportDirectory(root)
    return {
        "json": JsonWriter(directory),
        "csv": CsvZipWriter(directory),
        "xlsx": XlsxWriter(directory),
        "txt": TxtWriter(directory),
    }
