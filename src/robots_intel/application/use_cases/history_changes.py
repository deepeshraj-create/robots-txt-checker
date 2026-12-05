"""Diffs and the policy timeline for one origin, from what is stored. Stage 7d, ADR 0018.

Passive, like ``ReportDiagnosis``: it reads stored snapshots, their raw bytes
and the origin's latest successful live attempt, and never makes a request.
Each archived version is parsed once per parser version and the parse is
stored (``AnalysisRepository``), so a parser fix re-applies to history by
reparsing, never by asking an archive again.

The live result, when there is one, is the last point of the timeline and the
newest side of the last diff, labelled ``live``. It is never altered: the
timeline is computed beside it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import pairwise

from robots_intel.application.ports.repositories import UnitOfWork
from robots_intel.domain.history.changes import (
    PolicyPeriod,
    SnapshotDiff,
    TimelinePoint,
    diff_versions,
    parse_snapshot,
    policy_timeline,
)
from robots_intel.domain.history.snapshots import StoredSnapshot
from robots_intel.domain.robots.models import ParseResult
from robots_intel.domain.robots.parser import PARSER_VERSION
from robots_intel.domain.status import HistoricalStatus, ParserProfile

__all__ = ["LIVE", "ExplainHistory", "HistoryChanges"]

LIVE = "live"


@dataclass(frozen=True, slots=True)
class HistoryChanges:
    origin_id: str
    status: HistoricalStatus
    snapshots: tuple[StoredSnapshot, ...]
    points: tuple[TimelinePoint, ...]
    """Every dated version considered, oldest first; ``parse`` is ``None`` where unreadable."""
    diffs: tuple[SnapshotDiff, ...]
    """Between consecutive *readable* versions that differ; identical neighbours give no diff."""
    timelines: dict[str, tuple[PolicyPeriod, ...]]
    unreadable: int
    """Versions with no bytes, or bytes that were not a robots.txt."""


@dataclass(slots=True)
class ExplainHistory:
    unit_of_work: Callable[[], UnitOfWork]
    tokens: tuple[str, ...] = ("*",)
    probe_paths: tuple[str, ...] = ("/",)
    profile: ParserProfile = ParserProfile.RFC9309
    include_live: bool = True

    async def __call__(self, origin_id: str) -> HistoryChanges | None:
        async with self.unit_of_work() as uow:
            record = await uow.origins.get(origin_id)
            if record is None:
                return None
            snapshots = await uow.origins.list_snapshots(origin_id)
            points = [await self._point(uow, snapshot, record.origin.host) for snapshot in snapshots]
            if self.include_live:
                live = await self._live(uow, origin_id, record.origin.host)
                if live is not None:
                    points.append(live)
            await uow.commit()
        points.sort(key=lambda p: p.timestamp)
        return HistoryChanges(
            origin_id=origin_id,
            status=record.historical_status,
            snapshots=snapshots,
            points=tuple(points),
            diffs=self._diffs(points),
            timelines={
                token: policy_timeline(points, token, probe_paths=self.probe_paths, profile=self.profile)
                for token in dict.fromkeys(t.strip().lower() for t in self.tokens)
            },
            unreadable=sum(1 for p in points if p.parse is None),
        )

    async def _parse(self, uow: UnitOfWork, sha256: str, host: str) -> ParseResult | None:
        cached = await uow.analyses.get_parse_result(sha256, PARSER_VERSION)
        if cached is not None:
            return cached
        raw = await uow.raw_documents.get(sha256)
        if raw is None:
            return None
        parse = parse_snapshot(raw.content, truncated=raw.truncated, origin_host=host)
        if parse is not None:
            await uow.analyses.put_parse_result(sha256, parse)
        return parse

    async def _point(self, uow: UnitOfWork, snapshot: StoredSnapshot, host: str) -> TimelinePoint:
        parse = None if snapshot.raw_sha256 is None else await self._parse(uow, snapshot.raw_sha256, host)
        return TimelinePoint(snapshot.ref.timestamp, parse, snapshot.ref.archive)

    async def _live(self, uow: UnitOfWork, origin_id: str, host: str) -> TimelinePoint | None:
        attempt = await uow.attempts.latest_successful(origin_id)
        if attempt is None or attempt.execution.body is None:
            return None
        parse = await self._parse(uow, attempt.execution.body.sha256, host)
        return TimelinePoint(attempt.execution.finished_at, parse, LIVE)

    def _diffs(self, points: Sequence[TimelinePoint]) -> tuple[SnapshotDiff, ...]:
        readable = [p for p in points if p.parse is not None]
        diffs = []
        for before, after in pairwise(readable):
            diff = diff_versions(
                before.parse,
                after.parse,
                from_time=before.timestamp,
                to_time=after.timestamp,
                tokens=self.tokens,
                probe_paths=self.probe_paths,
                profile=self.profile,
            )
            if not diff.identical:
                diffs.append(diff)
        return tuple(diffs)
