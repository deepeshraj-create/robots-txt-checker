"""Which archived captures of a robots.txt to keep. Pure. Stage 7c, ADR 0017.

An archive index answers with every capture it holds of a URL — for a busy site,
thousands, almost all identical. This module decides, without any request:

* whether a capture is of *this* origin's robots.txt at all. Both archives fold
  ``www.`` and the scheme into one key (``com,example)/robots.txt``), so an
  index query for ``example.com/robots.txt`` also returns ``www.example.com``'s
  captures. The host and port must match exactly; the scheme may differ, and
  every snapshot keeps its original URL so a report can say which it was
  (``docs/LIMITATIONS.md``).
* which captures are *changes*: a run of identical digests is one version, and
  only its first capture is kept;
* which changes to keep when there are more than the limit: an even sample
  across time that always keeps the oldest and the newest.

Both archives' ``digest`` is the base32 SHA-1 of the HTTP payload, so digests
compare across Wayback and Common Crawl.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from robots_intel.domain.errors import InputRejectedError
from robots_intel.domain.origins.models import Origin
from robots_intel.domain.status import HistoricalStatus
from robots_intel.domain.urls.normalization import normalize_url

__all__ = [
    "ARCHIVE_COMMON_CRAWL",
    "ARCHIVE_WAYBACK",
    "MAX_SNAPSHOT_RANGE_BYTES",
    "SnapshotRef",
    "StoredSnapshot",
    "archive_refusal",
    "capture_matches_origin",
    "historical_status",
    "parse_archive_timestamp",
    "select_snapshots",
]


def archive_refusal(origin: Origin) -> str | None:
    """Why the archives are not asked about this origin, or ``None`` when they may be.

    An IP address or a single-label name (``localhost``, an intranet host) is
    never sent to a third party: a public archive holds nothing useful for it,
    and the question itself would disclose an internal address. The same line
    discovery's third-party sources draw (ADR 0016); ADR 0019.
    """
    host = origin.host.strip("[]").rstrip(".")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return f"not asked: {origin.host} is an IP address, which is never sent to an archive"
    if "." not in host:
        return f"not asked: {origin.host} is a single-label name, which is never sent to an archive"
    return None


ARCHIVE_WAYBACK: Final = "wayback"
ARCHIVE_COMMON_CRAWL: Final = "common_crawl"

MAX_SNAPSHOT_RANGE_BYTES: Final = 1024 * 1024
"""The largest byte range asked of a Common Crawl WARC file: one compressed record.

A robots.txt is capped at 512 KiB when stored; its gzip-compressed WARC record,
headers included, is far smaller. A range above this is not one record."""

_TIMESTAMP_LENGTH: Final = 14
_ROBOTS_PATH: Final = "/robots.txt"


@dataclass(frozen=True, slots=True)
class SnapshotRef:
    """One archived capture of a robots.txt URL, as the archive's index describes it.

    ``archive_url`` is where the raw capture is fetched from: a Wayback ``id_``
    replay URL, or a Common Crawl WARC file, in which case ``byte_range`` is
    the record's inclusive ``(first, last)`` byte offsets.
    """

    archive: str
    timestamp: datetime
    original_url: str
    status: int
    digest: str
    archive_url: str
    length: int | None = None
    byte_range: tuple[int, int] | None = None


@dataclass(frozen=True, slots=True)
class StoredSnapshot:
    """A kept capture and what fetching it produced: stored bytes, or why there are none.

    ``raw_sha256`` points at the content-addressed raw document, so a parser fix
    re-applies to history without asking the archive again.
    """

    ref: SnapshotRef
    raw_sha256: str | None = None
    error: str | None = None
    truncated: bool = False


def parse_archive_timestamp(value: str) -> datetime | None:
    """``YYYYMMDDhhmmss`` as both archives write it, in UTC; ``None`` if it is not one."""
    if len(value) != _TIMESTAMP_LENGTH or not value.isdigit():
        return None
    try:
        return datetime.strptime(value, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None


def capture_matches_origin(original_url: str, origin: Origin) -> bool:
    """Is this capture of ``origin``'s root robots.txt? Host and port exact; scheme may differ."""
    try:
        captured = normalize_url(original_url, default_scheme=origin.scheme)
    except InputRejectedError:
        return False
    if captured.path.lower() != _ROBOTS_PATH or captured.query:
        return False
    # Normalisation drops a default port, so ``http://example.com:80`` and
    # ``https://example.com`` both have none and are the same host and port.
    return captured.host == origin.host and captured.port == origin.port


def select_snapshots(captures: Iterable[SnapshotRef], limit: int) -> tuple[SnapshotRef, ...]:
    """The changes, oldest first, evenly sampled down to ``limit``.

    A capture is kept when its digest differs from the capture before it (by
    time, across archives). With more changes than ``limit``, the sample keeps
    the oldest and the newest and spaces the rest evenly by position.
    """
    if limit < 1:
        return ()
    ordered = sorted(captures, key=lambda c: (c.timestamp, c.archive, c.archive_url))
    changes: list[SnapshotRef] = []
    for capture in ordered:
        if not changes or changes[-1].digest != capture.digest:
            changes.append(capture)
    return _evenly(changes, limit)


def _evenly(items: Sequence[SnapshotRef], limit: int) -> tuple[SnapshotRef, ...]:
    count = len(items)
    if count <= limit:
        return tuple(items)
    if limit == 1:
        return (items[-1],)
    indices = sorted({round(i * (count - 1) / (limit - 1)) for i in range(limit)})
    return tuple(items[i] for i in indices)


def historical_status(*, found: int, answered: int, asked: int) -> HistoricalStatus:
    """What the history of one origin amounts to.

    ``no_snapshots`` is claimed only when every archive asked answered: an
    archive that was down cannot be said to hold nothing.
    """
    if asked == 0:
        return HistoricalStatus.NOT_REQUESTED
    if found:
        return HistoricalStatus.SNAPSHOTS_FOUND
    if answered < asked:
        return HistoricalStatus.SOURCE_UNAVAILABLE
    return HistoricalStatus.NO_SNAPSHOTS
