"""Stage 7d end to end: stored snapshots plus the live result, explained.

A real run against the loopback fixture gives the live attempt; the history is
stored through ``store_history`` from constructed archive answers (labelled
fakes, as in ``test_history_collect.py``). ``ExplainHistory`` then reads only
the database: the fixture server's log proves it makes no request.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.use_cases.collect_history import CollectHistory, HistoryOptions, store_history
from robots_intel.application.use_cases.history_changes import LIVE, ExplainHistory, UnknownVersionError
from robots_intel.domain.history.changes import RuleLine
from robots_intel.domain.history.snapshots import ARCHIVE_WAYBACK
from robots_intel.domain.origins.models import Origin
from robots_intel.domain.robots.parser import PARSER_VERSION
from robots_intel.domain.status import BotVerdict, HistoricalStatus
from robots_intel.interfaces.composition import Container
from tests.fixtures.server import FixtureServer
from tests.integration.test_history_collect import FakeArchive, ref

OLD = b"User-agent: *\nDisallow: /admin\n"
GPTBOT = b"User-agent: *\nDisallow: /admin\n\nUser-agent: GPTBot\nDisallow: /\n"
HTML = b"<!DOCTYPE html><html><body>soft 404</body></html>"


async def _origin_with_history(container: Container) -> tuple[str, list[str]]:
    with FixtureServer() as server:
        result = await container.analyse_run()(plan_origins([server.origin]), container.analysis_options())
        explain = ExplainHistory(container.unit_of_work, tokens=("*", "GPTBot"))
        (origin_id,) = result.origin_ids.values()
        archive = FakeArchive(
            ARCHIVE_WAYBACK,
            (ref(ARCHIVE_WAYBACK, 1, "A"), ref(ARCHIVE_WAYBACK, 400, "B"), ref(ARCHIVE_WAYBACK, 800, "C")),
            bodies={
                "https://archive.invalid/wayback/1": OLD,
                "https://archive.invalid/wayback/400": HTML,
                "https://archive.invalid/wayback/800": GPTBOT,
            },
        )
        outcome = await CollectHistory((archive,))(
            Origin("https", "example.com"), HistoryOptions(enabled=True)
        )
        async with container.unit_of_work() as uow:
            await store_history(uow, origin_id, outcome)
            await uow.commit()
        before = list(server.log.paths)
        await explain(origin_id)
        after = list(server.log.paths)
    assert after == before, "explaining history made a request"
    return origin_id, before


async def test_history_is_explained_from_storage_with_the_live_result_last(
    local_container: Container,
) -> None:
    origin_id, _ = await _origin_with_history(local_container)
    changes = await ExplainHistory(local_container.unit_of_work, tokens=("*", "GPTBot"))(origin_id)
    assert changes is not None
    assert changes.status is HistoricalStatus.SNAPSHOTS_FOUND
    assert [p.label for p in changes.points] == [ARCHIVE_WAYBACK] * 3 + [LIVE]
    assert changes.unreadable == 1  # the archived HTML page is not a robots.txt

    # 2010 OLD -> 2012 GPTBOT -> live fixture (which has no GPTBot group): two diffs.
    first, second = changes.diffs
    assert first.added_rules == (RuleLine("gptbot", "disallow", "/"),)
    assert first.changed_bots == ("gptbot",)
    assert second.to_time > datetime(2026, 1, 1, tzinfo=UTC)
    assert RuleLine("gptbot", "disallow", "/") in second.removed_rules

    gptbot = changes.timelines["gptbot"]
    assert [p.verdict for p in gptbot] == [BotVerdict.ALLOWED, BotVerdict.FULLY_BLOCKED, BotVerdict.ALLOWED]
    assert gptbot[1].changed_after == changes.points[0].timestamp  # the HTML point is skipped
    star = changes.timelines["*"]
    assert [p.verdict for p in star] == [BotVerdict.ALLOWED]
    assert star[0].snapshots == 3


async def test_each_version_is_parsed_once_and_stored_by_parser_version(local_container: Container) -> None:
    origin_id, _ = await _origin_with_history(local_container)
    async with local_container.unit_of_work() as uow:
        stored = await uow.origins.list_snapshots(origin_id)
        for snapshot in stored:
            assert snapshot.raw_sha256 is not None
            parse = await uow.analyses.get_parse_result(snapshot.raw_sha256, PARSER_VERSION)
            # The HTML capture is stored as bytes but has no parse: it is not a robots.txt.
            raw = await uow.raw_documents.get(snapshot.raw_sha256)
            assert raw is not None
            assert (parse is None) == raw.content.startswith(b"<!DOCTYPE")


async def test_an_unknown_origin_has_no_history(local_container: Container) -> None:
    assert await ExplainHistory(local_container.unit_of_work)("no-such-origin") is None


async def test_without_the_live_result_only_archives_are_compared(local_container: Container) -> None:
    origin_id, _ = await _origin_with_history(local_container)
    changes = await ExplainHistory(local_container.unit_of_work, tokens=("GPTBot",), include_live=False)(
        origin_id
    )
    assert changes is not None
    assert LIVE not in {p.label for p in changes.points}
    assert len(changes.diffs) == 1


async def test_between_diffs_two_of_the_origins_own_versions_by_sha256(local_container: Container) -> None:
    """Stage 7e: the use case behind ``/history/diff``, called directly."""
    origin_id, _ = await _origin_with_history(local_container)
    async with local_container.unit_of_work() as uow:
        old, html, gptbot = (s.raw_sha256 for s in await uow.origins.list_snapshots(origin_id))
    assert old is not None
    assert html is not None
    assert gptbot is not None
    explain = ExplainHistory(local_container.unit_of_work, tokens=("GPTBot",))

    diff = await explain.between(origin_id, old, gptbot)
    assert diff is not None
    assert diff.added_rules == (RuleLine("gptbot", "disallow", "/"),)

    unreadable = await explain.between(origin_id, old, html)
    assert unreadable is not None
    assert unreadable.readable == (True, False)
    assert unreadable.added_rules == unreadable.removed_rules == ()


async def test_between_refuses_a_hash_that_is_not_the_origins_and_an_unknown_origin(
    local_container: Container,
) -> None:
    origin_id, _ = await _origin_with_history(local_container)
    explain = ExplainHistory(local_container.unit_of_work, include_live=False)
    assert await explain.between("no-such-origin", "a" * 64, "b" * 64) is None
    with pytest.raises(UnknownVersionError, match=r"f{64}"):
        await explain.between(origin_id, "f" * 64, "f" * 64)
