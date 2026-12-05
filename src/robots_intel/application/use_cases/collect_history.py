"""Archived copies of one origin's robots.txt, collected and stored. Stage 7c, ADR 0017.

For one origin, ask each switched-on archive for its captures of the root
robots.txt, keep the changes (``domain.history.snapshots.select_snapshots``),
fetch each kept capture raw, and store the bytes as content-addressed raw
documents beside a snapshot record. Nothing here contacts the origin.

A historical copy never overrides or alters the live result: it is stored
apart from the attempts, under its own date, and the origin's
``historical_status`` is its own axis. Wiring this into a run, the report and
the CLI is Stage 7e; diffs and the policy timeline are Stage 7d.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from robots_intel.application.ports.repositories import UnitOfWork
from robots_intel.application.ports.retrieval import RawBody
from robots_intel.application.ports.sources import HistorySource, SnapshotResult
from robots_intel.domain.history.snapshots import (
    ARCHIVE_COMMON_CRAWL,
    ARCHIVE_WAYBACK,
    StoredSnapshot,
    archive_refusal,
    historical_status,
)
from robots_intel.domain.origins.models import Origin
from robots_intel.domain.status import HistoricalStatus

__all__ = [
    "HISTORY_OFF",
    "ArchiveReport",
    "CollectHistory",
    "HistoryOptions",
    "HistoryOutcome",
    "store_history",
]


@dataclass(frozen=True, slots=True)
class HistoryOptions:
    """Off unless asked for. Wayback is the default archive once history is on."""

    enabled: bool = False
    wayback: bool = True
    common_crawl: bool = False
    max_snapshots: int = 25

    @property
    def archives(self) -> frozenset[str]:
        if not self.enabled:
            return frozenset()
        wanted: set[str] = set()
        if self.wayback:
            wanted.add(ARCHIVE_WAYBACK)
        if self.common_crawl:
            wanted.add(ARCHIVE_COMMON_CRAWL)
        return frozenset(wanted)


@dataclass(frozen=True, slots=True)
class ArchiveReport:
    """What one archive answered, for the report."""

    archive: str
    kept: int
    captures_seen: int = 0
    unavailable_reason: str | None = None
    rate_limited: bool = False
    fetch_errors: int = 0


@dataclass(frozen=True, slots=True)
class HistoryOutcome:
    status: HistoricalStatus
    snapshots: tuple[StoredSnapshot, ...] = ()
    archives: tuple[ArchiveReport, ...] = ()
    bodies: tuple[RawBody, ...] = field(default=(), repr=False)
    """The fetched bytes, once each, for ``store_history`` to put in ``raw_documents``."""


HISTORY_OFF = HistoryOutcome(HistoricalStatus.NOT_REQUESTED)


def _raw(content: bytes, *, truncated: bool) -> RawBody:
    return RawBody(content=content, sha256=hashlib.sha256(content).hexdigest(), truncated=truncated)


@dataclass(slots=True)
class CollectHistory:
    """Ask the configured archives about one origin, then fetch what they hold."""

    sources: tuple[HistorySource, ...] = ()

    async def __call__(self, origin: Origin, options: HistoryOptions) -> HistoryOutcome:
        wanted = options.archives
        asked = [source for source in self.sources if source.archive in wanted]
        if not asked:
            return HISTORY_OFF
        refusal = archive_refusal(origin)
        if refusal is not None:
            return HistoryOutcome(
                HistoricalStatus.NOT_REQUESTED,
                archives=tuple(ArchiveReport(s.archive, 0, unavailable_reason=refusal) for s in asked),
            )
        snapshots: list[StoredSnapshot] = []
        bodies: dict[str, RawBody] = {}
        reports: list[ArchiveReport] = []
        answered = 0
        for source in asked:
            listed = await source.list_snapshots(origin, limit=options.max_snapshots)
            if listed.status is not HistoricalStatus.SOURCE_UNAVAILABLE:
                answered += 1
            errors = 0
            for ref in listed.snapshots:
                body = await source.fetch_snapshot(ref)
                if body.content is None:
                    errors += 1
                    snapshots.append(StoredSnapshot(ref, error=body.error))
                    continue
                raw = _raw(body.content, truncated=body.truncated)
                bodies.setdefault(raw.sha256, raw)
                snapshots.append(StoredSnapshot(ref, raw_sha256=raw.sha256, truncated=body.truncated))
            reports.append(_report(listed, errors))
        snapshots.sort(key=lambda s: (s.ref.timestamp, s.ref.archive))
        status = historical_status(found=len(snapshots), answered=answered, asked=len(asked))
        return HistoryOutcome(status, tuple(snapshots), tuple(reports), tuple(bodies.values()))


def _report(listed: SnapshotResult, errors: int) -> ArchiveReport:
    return ArchiveReport(
        archive=listed.archive,
        kept=len(listed.snapshots),
        captures_seen=listed.captures_seen,
        unavailable_reason=listed.unavailable_reason,
        rate_limited=listed.rate_limited,
        fetch_errors=errors,
    )


async def store_history(uow: UnitOfWork, origin_id: str, outcome: HistoryOutcome) -> None:
    """Raw bytes first (the snapshot rows reference them), then the snapshots and the status."""
    for body in outcome.bodies:
        await uow.raw_documents.put(body)
    await uow.origins.add_snapshots(origin_id, outcome.snapshots)
    await uow.origins.set_statuses(origin_id, historical_status=outcome.status)
