"""Read an uploaded input file into numbered rows (Stage 9b, brief §7.1).

What comes out is ``(row, text)`` pairs and nothing else; normalising each row
into an origin is :func:`robots_intel.application.inputs.plan_numbered`'s job,
so an upload and a pasted list are judged by the same rules. Reading a file
never starts a run.

Every format is untrusted, so every reader is bounded before it is clever:

* **size** — the body is capped by the API middleware and again here;
* **rows** — more than ``max_rows`` non-empty rows is refused, not truncated,
  because a silently shortened list is a wrong answer;
* **extension and MIME** — the extension decides the reader; a declared MIME
  type that contradicts it is refused. ``.xlsm`` and anything carrying a
  ``vbaProject.bin`` is refused outright;
* **XLSX** — opened read-only; a formula is never evaluated: its text
  (``=...``) is passed on as the row, which the planner rejects as not a URL.
  The archive is checked first: member count, total uncompressed size and
  compression ratio, so a zip bomb is refused before openpyxl inflates it;
* **YAML** — ``yaml.safe_load`` only (no object construction), with a nesting
  depth cap;
* **JSON** — the standard parser, with the same depth cap;
* **text** — UTF-8 (a BOM is accepted); anything else is refused rather than
  guessed.
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Final

import yaml

from robots_intel.domain.errors import UnreadableUploadError, UnsafeUploadError, UnsupportedUploadError

__all__ = ["SUPPORTED_EXTENSIONS", "UploadLimits", "read_upload"]

SUPPORTED_EXTENSIONS: Final = (".txt", ".csv", ".xlsx", ".yaml", ".yml", ".json")

_URL_HEADERS: Final = ("url", "urls", "origin", "origins", "domain", "domains", "host", "hosts", "website")

_MIME_FOR: Final[dict[str, frozenset[str]]] = {
    ".txt": frozenset({"text/plain"}),
    ".csv": frozenset({"text/csv", "text/plain", "application/csv", "application/vnd.ms-excel"}),
    ".xlsx": frozenset(
        {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "application/zip"}
    ),
    ".yaml": frozenset({"application/yaml", "application/x-yaml", "text/yaml", "text/x-yaml", "text/plain"}),
    ".yml": frozenset({"application/yaml", "application/x-yaml", "text/yaml", "text/x-yaml", "text/plain"}),
    ".json": frozenset({"application/json", "text/json", "text/plain"}),
}
_GENERIC_MIME: Final = frozenset({"", "application/octet-stream"})
"""Browsers send these when they do not know; the extension then decides alone."""

MAX_DEPTH: Final = 8
MAX_ZIP_MEMBERS: Final = 200
MAX_ZIP_RATIO: Final = 100


@dataclass(frozen=True, slots=True)
class UploadLimits:
    max_bytes: int
    max_rows: int

    @property
    def max_inflated_bytes(self) -> int:
        """An XLSX may inflate to this much and no more (cells are verbose XML)."""
        return self.max_bytes * 20


def _refuse(message: str) -> UnsafeUploadError:
    """A limit, or content refused on sight (macros, a zip bomb): 413."""
    return UnsafeUploadError(message)


def _unsupported(message: str) -> UnsupportedUploadError:
    return UnsupportedUploadError(message)


def _unreadable(message: str) -> UnreadableUploadError:
    return UnreadableUploadError(message)


def _extension(filename: str) -> str:
    name = PurePosixPath(filename.replace("\\", "/")).name
    suffix = PurePosixPath(name).suffix.lower()
    if suffix == ".xlsm":
        raise _refuse("Macro-enabled workbooks (.xlsm) are refused.")
    if suffix not in SUPPORTED_EXTENSIONS:
        allowed = ", ".join(SUPPORTED_EXTENSIONS)
        raise _unsupported(f"Unsupported file type {suffix or '(none)'!r}; use one of {allowed}.")
    return suffix


def _check_mime(extension: str, content_type: str | None) -> None:
    declared = (content_type or "").split(";")[0].strip().lower()
    if declared in _GENERIC_MIME:
        return
    if declared not in _MIME_FOR[extension]:
        raise _unsupported(f"The declared type {declared!r} does not match a {extension} file.")


def _text(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise _unreadable("The file is not UTF-8 text.") from error


def _cap(rows: Iterator[tuple[int, str]], limits: UploadLimits) -> tuple[tuple[int, str], ...]:
    kept: list[tuple[int, str]] = []
    for row, value in rows:
        text = value.strip()
        if not text or text.startswith("#"):
            continue
        kept.append((row, text))
        if len(kept) > limits.max_rows:
            msg = f"More than {limits.max_rows} input rows; the file is refused rather than truncated."
            raise _refuse(msg)
    return tuple(kept)


def _lines(data: bytes) -> Iterator[tuple[int, str]]:
    yield from enumerate(_text(data).splitlines(), start=1)


def _url_column(header: list[str]) -> int | None:
    lowered = [cell.strip().lower() for cell in header]
    for name in _URL_HEADERS:
        if name in lowered:
            return lowered.index(name)
    return None


def _table(rows: Iterator[list[str]]) -> Iterator[tuple[int, str]]:
    """A header naming a URL column picks it; otherwise the first column, header row included."""
    first = next(rows, None)
    if first is None:
        return
    column = _url_column(first)
    if column is None:
        column = 0
        if first:
            yield 1, first[0]
    for number, row in enumerate(rows, start=2):
        if column < len(row):
            yield number, row[column]


def _csv(data: bytes) -> Iterator[tuple[int, str]]:
    reader = csv.reader(io.StringIO(_text(data), newline=""))
    try:
        yield from _table(iter(reader))
    except csv.Error as error:
        raise _unreadable(f"The CSV could not be read: {error}") from error


def _check_zip(data: bytes, limits: UploadLimits) -> None:
    if not data.startswith(b"PK"):
        raise _unreadable("The .xlsx file is not a workbook (no ZIP signature).")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as error:
        raise _unreadable("The .xlsx file is not a valid workbook.") from error
    with archive:
        members = archive.infolist()
        if len(members) > MAX_ZIP_MEMBERS:
            raise _refuse("The workbook has too many parts.")
        inflated = 0
        for member in members:
            if member.filename.lower().endswith("vbaproject.bin"):
                raise _refuse("The workbook carries macros (vbaProject.bin) and is refused.")
            inflated += member.file_size
            if member.compress_size and member.file_size / member.compress_size > MAX_ZIP_RATIO:
                raise _refuse("The workbook's compression ratio is unsafe (possible zip bomb).")
        if inflated > limits.max_inflated_bytes:
            raise _refuse("The workbook inflates beyond the allowed size.")


def _cell(value: Any) -> str:
    return "" if value is None else str(value)


def _xlsx(data: bytes, limits: UploadLimits) -> Iterator[tuple[int, str]]:
    _check_zip(data, limits)
    import openpyxl  # noqa: PLC0415 - only an XLSX upload needs it

    try:
        # read_only streams the sheet; data_only=False returns a formula's text, never its value.
        workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False)
    except Exception as error:  # openpyxl raises many types for a malformed file
        raise _unreadable("The .xlsx file could not be read as a workbook.") from error
    try:
        sheet = workbook.worksheets[0] if workbook.worksheets else None
        if sheet is None:
            return
        rows = ([_cell(value) for value in row] for row in sheet.iter_rows(values_only=True))
        yield from _table(rows)
    finally:
        workbook.close()


def _depth(value: Any, level: int = 0) -> int:
    if level > MAX_DEPTH:
        return level
    if isinstance(value, dict):
        return max((_depth(v, level + 1) for v in value.values()), default=level + 1)
    if isinstance(value, list):
        return max((_depth(v, level + 1) for v in value), default=level + 1)
    return level


def _structured(document: Any) -> Iterator[tuple[int, str]]:
    """A list of strings, or a mapping with one ``urls`` (or similar) list. Rows are 1-based positions."""
    if _depth(document) > MAX_DEPTH:
        raise _refuse(f"The document nests deeper than {MAX_DEPTH} levels.")
    items: Any = document
    if isinstance(document, dict):
        key = next((k for k in document if isinstance(k, str) and k.lower() in _URL_HEADERS), None)
        if key is None:
            raise _unreadable("Expected a list of URLs, or a mapping with a 'urls' list.")
        items = document[key]
    if not isinstance(items, list):
        raise _unreadable("Expected a list of URLs.")
    for number, entry in enumerate(items, start=1):
        item = entry
        if isinstance(entry, dict):
            key = next((k for k in entry if isinstance(k, str) and k.lower() in _URL_HEADERS), None)
            item = entry.get(key) if key is not None else None
        # A non-string is passed on as text, so the planner rejects it by row rather than dropping it.
        yield number, item if isinstance(item, str) else json.dumps(item, default=str)


def _yaml(data: bytes) -> Iterator[tuple[int, str]]:
    try:
        document = yaml.safe_load(_text(data))
    except yaml.YAMLError as error:
        raise _unreadable("The YAML could not be parsed.") from error
    yield from _structured(document)


def _json(data: bytes) -> Iterator[tuple[int, str]]:
    try:
        document = json.loads(_text(data))
    except (json.JSONDecodeError, RecursionError) as error:
        raise _unreadable("The JSON could not be parsed.") from error
    yield from _structured(document)


def read_upload(
    filename: str, content_type: str | None, data: bytes, limits: UploadLimits
) -> tuple[tuple[int, str], ...]:
    """The file's non-empty rows, numbered as a person would count them in the file."""
    extension = _extension(filename)
    _check_mime(extension, content_type)
    if len(data) > limits.max_bytes:
        raise _refuse(f"The file exceeds {limits.max_bytes} bytes.")
    if not data:
        raise _unreadable("The file is empty.")
    readers = {
        ".txt": lambda: _lines(data),
        ".csv": lambda: _csv(data),
        ".xlsx": lambda: _xlsx(data, limits),
        ".yaml": lambda: _yaml(data),
        ".yml": lambda: _yaml(data),
        ".json": lambda: _json(data),
    }
    return _cap(readers[extension](), limits)
