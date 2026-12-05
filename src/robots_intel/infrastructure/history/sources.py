"""The Wayback Machine and Common Crawl as ``HistorySource``s. Stage 7c, ADR 0017.

Both ask an archive's own servers about one URL — the origin's root
robots.txt — and nothing else. Both go through ``EvidenceClient`` built with
``check_archive_request``, so every request, and every redirect, is held to the
archive allow-list and to ``RobotsOnlyPolicy``. Both turn every failure into an
answer (``unavailable_reason``, ``SnapshotBody.error``), never an exception.

The provider shapes were read from live answers recorded on 2026-12-05
(``tests/cassettes/history/*.json``), not from documentation alone.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Final

from robots_intel.application.ports.sources import SnapshotBody, SnapshotResult
from robots_intel.domain.history.snapshots import (
    ARCHIVE_COMMON_CRAWL,
    ARCHIVE_WAYBACK,
    SnapshotRef,
    capture_matches_origin,
    parse_archive_timestamp,
    select_snapshots,
)
from robots_intel.domain.origins.models import Origin
from robots_intel.domain.robots.models import MAX_STORED_BYTES
from robots_intel.domain.status import HistoricalStatus
from robots_intel.infrastructure.discovery.client import EvidenceClient
from robots_intel.infrastructure.history.requests import (
    CC_HISTORY_FIELDS,
    COLLECTION_LIST,
    WAYBACK_CDX_FIELDS,
    WAYBACK_HOST,
)
from robots_intel.infrastructure.history.warc import WarcError, read_robots_record
from robots_intel.infrastructure.network.policy import CC_DATA_HOST, CC_ROBOTSTXT_WARC

__all__ = ["CommonCrawlHistorySource", "WaybackHistorySource"]

_OK: Final = 200
_NOT_FOUND: Final = 404
_REPLAY_ORIGINAL: Final = re.compile(r"/web/\d{14}id_/(.+)$")


def _status(found: int, failed: bool) -> HistoricalStatus:
    if found:
        return HistoricalStatus.SNAPSHOTS_FOUND
    return HistoricalStatus.SOURCE_UNAVAILABLE if failed else HistoricalStatus.NO_SNAPSHOTS


def _capped(content: bytes) -> SnapshotBody:
    return SnapshotBody(content[:MAX_STORED_BYTES], truncated=len(content) > MAX_STORED_BYTES)


@dataclass(slots=True)
class WaybackHistorySource:
    """The Internet Archive's CDX index, then the raw (``id_``) replay of each kept capture."""

    client: EvidenceClient
    max_rows: int = 5000
    archive: str = field(default=ARCHIVE_WAYBACK, init=False)

    async def list_snapshots(self, origin: Origin, *, limit: int = 25) -> SnapshotResult:
        answer = await self.client.get(
            f"https://{WAYBACK_HOST}/cdx/search/cdx",
            {
                "url": f"{origin.authority}/robots.txt",
                "output": "json",
                "fl": WAYBACK_CDX_FIELDS,
                "filter": "statuscode:200",
                "collapse": "digest",
                "limit": str(self.max_rows),
            },
        )
        if not answer.ok:
            return SnapshotResult(
                self.archive,
                HistoricalStatus.SOURCE_UNAVAILABLE,
                unavailable_reason=f"Wayback CDX: {answer.error}",
                rate_limited=answer.rate_limited,
            )
        try:
            rows: Any = json.loads(answer.text) if answer.text.strip() else []
        except ValueError:
            rows = None
        if not isinstance(rows, list):
            reason = "Wayback CDX: answer is not a JSON list"
            return SnapshotResult(
                self.archive, HistoricalStatus.SOURCE_UNAVAILABLE, unavailable_reason=reason
            )
        captures = [ref for row in rows[1:] if (ref := self._capture(row, origin)) is not None]
        kept = select_snapshots(captures, limit)
        return SnapshotResult(
            self.archive, _status(len(kept), False), kept, captures_seen=max(len(rows) - 1, 0)
        )

    def _capture(self, row: Any, origin: Origin) -> SnapshotRef | None:
        if not isinstance(row, list) or len(row) != len(WAYBACK_CDX_FIELDS.split(",")):
            return None
        stamp, original, status, digest, length = (str(value) for value in row)
        timestamp = parse_archive_timestamp(stamp)
        if timestamp is None or status != str(_OK) or not capture_matches_origin(original, origin):
            return None
        return SnapshotRef(
            archive=self.archive,
            timestamp=timestamp,
            original_url=original,
            status=_OK,
            digest=digest,
            archive_url=f"https://{WAYBACK_HOST}/web/{stamp}id_/{original}",
            length=int(length) if length.isdigit() else None,
        )

    async def fetch_snapshot(self, snapshot: SnapshotRef) -> SnapshotBody:
        answer = await self.client.get(snapshot.archive_url)
        # The archive redirects to the capture it considers nearest, and it folds
        # ``www.`` into the same key: measured on 2026-12-05, a 2004 capture of
        # example.com/robots.txt replays as www.example.com's 404. That is a
        # different URL's capture, and is reported as such rather than as its status.
        landed = _REPLAY_ORIGINAL.search(answer.final_url or answer.url)
        if landed is None or not _same_url(landed.group(1), snapshot.original_url):
            return SnapshotBody(
                None, error=f"Wayback replay landed on another URL's capture: {answer.final_url}"
            )
        if not answer.ok:
            return SnapshotBody(None, error=f"Wayback replay: {answer.error}")
        return _capped(answer.content)


def _same_url(left: str, right: str) -> bool:
    def strip(url: str) -> str:
        url = url.lower().split("://", 1)[-1]
        host, _, path = url.partition("/")
        return f"{host.removesuffix(':80').removesuffix(':443')}/{path}"

    return strip(left) == strip(right)


@dataclass(slots=True)
class CommonCrawlHistorySource:
    """The newest ``collections`` Common Crawl indexes, then one WARC record per kept capture.

    Common Crawl keeps its robots.txt fetches in a ``robotstxt`` subset of each
    crawl, so a capture is read from a file that holds robots.txt responses
    only, one record at a time.
    """

    client: EvidenceClient
    collections: int = 3
    max_rows: int = 1000
    archive: str = field(default=ARCHIVE_COMMON_CRAWL, init=False)

    async def _collection_endpoints(self) -> tuple[list[tuple[str, str]], str | None]:
        answer = await self.client.get(COLLECTION_LIST)
        if not answer.ok:
            return [], f"Common Crawl collection list: {answer.error}"
        try:
            listing: Any = json.loads(answer.text)
            return [(str(c["id"]), str(c["cdx-api"])) for c in listing[: self.collections]], None
        except (ValueError, LookupError, TypeError):
            return [], "Common Crawl collection list: not the expected shape"

    async def list_snapshots(self, origin: Origin, *, limit: int = 25) -> SnapshotResult:
        endpoints, failure = await self._collection_endpoints()
        if failure is not None:
            return SnapshotResult(
                self.archive, HistoricalStatus.SOURCE_UNAVAILABLE, unavailable_reason=failure
            )
        captures: list[SnapshotRef] = []
        failures: list[str] = []
        rate_limited = False
        seen = 0
        for collection, endpoint in endpoints:
            answer = await self.client.get(
                endpoint,
                {
                    "url": f"{origin.authority}/robots.txt",
                    "output": "json",
                    "fl": CC_HISTORY_FIELDS,
                    "limit": str(self.max_rows),
                },
            )
            if answer.status == _NOT_FOUND:
                continue  # "No Captures found": an answer, not a failure.
            if not answer.ok:
                failures.append(f"{collection}: {answer.error}")
                rate_limited = rate_limited or answer.rate_limited
                continue
            for line in answer.text.splitlines():
                seen += 1
                ref = self._capture(line, origin)
                if ref is not None:
                    captures.append(ref)
        kept = select_snapshots(captures, limit)
        reason = None
        if failures:
            reason = (
                f"{len(failures)} of {len(endpoints)} Common Crawl collections did not answer: "
                + "; ".join(failures)
            )
        return SnapshotResult(
            self.archive,
            _status(len(kept), bool(failures)),
            kept,
            unavailable_reason=reason,
            rate_limited=rate_limited,
            captures_seen=seen,
        )

    def _capture(self, line: str, origin: Origin) -> SnapshotRef | None:
        try:
            row: Any = json.loads(line)
        except ValueError:
            return None
        if not isinstance(row, dict):
            return None
        try:
            stamp, url, status = str(row["timestamp"]), str(row["url"]), str(row["status"])
            digest, filename = str(row["digest"]), str(row["filename"])
            offset, length = int(row["offset"]), int(row["length"])
        except (KeyError, ValueError, TypeError):
            return None
        timestamp = parse_archive_timestamp(stamp)
        if (
            timestamp is None
            or status != str(_OK)
            or not capture_matches_origin(url, origin)
            or not CC_ROBOTSTXT_WARC.match(f"/{filename}")
            or length <= 0
        ):
            return None
        return SnapshotRef(
            archive=self.archive,
            timestamp=timestamp,
            original_url=url,
            status=_OK,
            digest=digest,
            archive_url=f"https://{CC_DATA_HOST}/{filename}",
            length=length,
            byte_range=(offset, offset + length - 1),
        )

    async def fetch_snapshot(self, snapshot: SnapshotRef) -> SnapshotBody:
        answer = await self.client.get(snapshot.archive_url, byte_range=snapshot.byte_range)
        if not answer.ok:
            return SnapshotBody(None, error=f"Common Crawl WARC: {answer.error}")
        try:
            record = read_robots_record(answer.content, max_body=MAX_STORED_BYTES)
        except WarcError as error:
            return SnapshotBody(None, error=f"Common Crawl WARC: {error}")
        if record.target_uri != snapshot.original_url:
            return SnapshotBody(None, error=f"Common Crawl WARC record is for {record.target_uri}")
        if record.http_status != _OK:
            return SnapshotBody(None, error=f"Common Crawl WARC record has HTTP {record.http_status}")
        return SnapshotBody(record.body, truncated=record.truncated)
