"""Stage 7c: collecting history for one origin, and storing it.

The archives here are in-memory fakes (constructed, labelled as such): these
tests are about the use case's decisions and the storage, not about the
archives' answers, which ``test_history_sources.py`` replays from recordings.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.sources import SnapshotBody, SnapshotResult
from robots_intel.application.use_cases.collect_history import (
    HISTORY_OFF,
    CollectHistory,
    HistoryOptions,
    store_history,
)
from robots_intel.domain.history.snapshots import ARCHIVE_COMMON_CRAWL, ARCHIVE_WAYBACK, SnapshotRef
from robots_intel.domain.origins.models import Origin
from robots_intel.domain.status import HistoricalStatus
from robots_intel.interfaces.composition import Container
from tests.fixtures.server import FixtureServer

ORIGIN = Origin("https", "example.com")
T0 = datetime(2010, 1, 1, tzinfo=UTC)


def ref(archive: str, day: int, digest: str) -> SnapshotRef:
    return SnapshotRef(
        archive=archive,
        timestamp=T0 + timedelta(days=day),
        original_url="https://example.com/robots.txt",
        status=200,
        digest=digest,
        archive_url=f"https://archive.invalid/{archive}/{day}",
    )


@dataclass
class FakeArchive:
    """Constructed: answers what it is told to, and records what it was asked."""

    archive: str
    refs: tuple[SnapshotRef, ...] = ()
    unavailable: str | None = None
    bodies: dict[str, bytes] = field(default_factory=dict)
    asked: list[str] = field(default_factory=list)

    async def list_snapshots(self, origin: Origin, *, limit: int = 25) -> SnapshotResult:
        self.asked.append(f"list {origin.key} {limit}")
        if self.unavailable:
            return SnapshotResult(
                self.archive, HistoricalStatus.SOURCE_UNAVAILABLE, unavailable_reason=self.unavailable
            )
        status = HistoricalStatus.SNAPSHOTS_FOUND if self.refs else HistoricalStatus.NO_SNAPSHOTS
        return SnapshotResult(self.archive, status, self.refs[:limit], captures_seen=len(self.refs))

    async def fetch_snapshot(self, snapshot: SnapshotRef) -> SnapshotBody:
        self.asked.append(f"fetch {snapshot.archive_url}")
        body = self.bodies.get(snapshot.archive_url)
        return SnapshotBody(body) if body is not None else SnapshotBody(None, error="gone")


async def test_history_off_asks_nothing() -> None:
    wayback = FakeArchive(ARCHIVE_WAYBACK, (ref(ARCHIVE_WAYBACK, 1, "A"),))
    assert await CollectHistory((wayback,))(ORIGIN, HistoryOptions()) == HISTORY_OFF
    assert (
        await CollectHistory((wayback,))(ORIGIN, HistoryOptions(enabled=True, wayback=False)) == HISTORY_OFF
    )
    assert wayback.asked == []


async def test_only_the_switched_on_archives_are_asked_and_bodies_are_stored_once() -> None:
    same = b"User-agent: *\nDisallow:\n"
    wayback = FakeArchive(
        ARCHIVE_WAYBACK,
        (ref(ARCHIVE_WAYBACK, 1, "A"), ref(ARCHIVE_WAYBACK, 5, "B")),
        bodies={"https://archive.invalid/wayback/1": same, "https://archive.invalid/wayback/5": b"other"},
    )
    common_crawl = FakeArchive(
        ARCHIVE_COMMON_CRAWL,
        (ref(ARCHIVE_COMMON_CRAWL, 3, "A"),),
        bodies={"https://archive.invalid/common_crawl/3": same},
    )
    outcome = await CollectHistory((wayback, common_crawl))(
        ORIGIN, HistoryOptions(enabled=True, max_snapshots=7)
    )
    assert common_crawl.asked == []
    assert wayback.asked[0] == "list https://example.com 7"
    assert outcome.status is HistoricalStatus.SNAPSHOTS_FOUND
    assert [s.ref.timestamp.day for s in outcome.snapshots] == [2, 6]

    both = await CollectHistory((wayback, common_crawl))(
        ORIGIN, HistoryOptions(enabled=True, common_crawl=True)
    )
    assert [(s.ref.archive, s.ref.timestamp.day) for s in both.snapshots] == [
        (ARCHIVE_WAYBACK, 2),
        (ARCHIVE_COMMON_CRAWL, 4),
        (ARCHIVE_WAYBACK, 6),
    ]
    assert len(both.bodies) == 2  # the identical bytes are one raw document
    assert both.snapshots[0].raw_sha256 == both.snapshots[1].raw_sha256


async def test_a_capture_that_cannot_be_fetched_is_kept_with_its_reason() -> None:
    wayback = FakeArchive(ARCHIVE_WAYBACK, (ref(ARCHIVE_WAYBACK, 1, "A"),))
    outcome = await CollectHistory((wayback,))(ORIGIN, HistoryOptions(enabled=True))
    (snapshot,) = outcome.snapshots
    assert snapshot.raw_sha256 is None
    assert snapshot.error == "gone"
    assert outcome.archives[0].fetch_errors == 1
    assert outcome.status is HistoricalStatus.SNAPSHOTS_FOUND


async def test_nothing_found_while_an_archive_was_down_is_not_no_snapshots() -> None:
    down = FakeArchive(ARCHIVE_WAYBACK, unavailable="Wayback CDX: HTTP 503")
    empty = FakeArchive(ARCHIVE_COMMON_CRAWL)
    options = HistoryOptions(enabled=True, common_crawl=True)
    outcome = await CollectHistory((down, empty))(ORIGIN, options)
    assert outcome.status is HistoricalStatus.SOURCE_UNAVAILABLE
    assert [r.unavailable_reason for r in outcome.archives] == ["Wayback CDX: HTTP 503", None]
    only_empty = await CollectHistory((empty,))(ORIGIN, options)
    assert only_empty.status is HistoricalStatus.NO_SNAPSHOTS


async def test_history_is_stored_beside_the_origin_and_never_touches_its_attempts(
    local_container: Container,
) -> None:
    with FixtureServer() as server:
        result = await local_container.analyse_run()(
            plan_origins([server.origin]), local_container.analysis_options()
        )
    (origin_id,) = result.origin_ids.values()
    wayback = FakeArchive(
        ARCHIVE_WAYBACK,
        (ref(ARCHIVE_WAYBACK, 1, "A"), ref(ARCHIVE_WAYBACK, 9, "B")),
        bodies={"https://archive.invalid/wayback/1": b"User-agent: *\nDisallow: /old\n"},
    )
    outcome = await CollectHistory((wayback,))(ORIGIN, HistoryOptions(enabled=True))

    async with local_container.unit_of_work() as uow:
        attempts_before = await uow.attempts.list_for_origin(origin_id)
        await store_history(uow, origin_id, outcome)
        await uow.commit()

    async with local_container.unit_of_work() as uow:
        record = await uow.origins.get(origin_id)
        assert record is not None
        assert record.historical_status is HistoricalStatus.SNAPSHOTS_FOUND
        stored = await uow.origins.list_snapshots(origin_id)
        assert stored == outcome.snapshots
        assert stored[0].raw_sha256 is not None
        raw = await uow.raw_documents.get(stored[0].raw_sha256)
        assert raw is not None
        assert raw.content == b"User-agent: *\nDisallow: /old\n"
        assert stored[1].error == "gone"
        # A historical copy never alters the live result.
        assert await uow.attempts.list_for_origin(origin_id) == attempts_before
        assert record.retrieval_status is not None
