"""Stage 7e: history in a run, the JSON report, the API and the CLI output.

The live result comes from a real run against the loopback fixture. The
archives are the labelled fakes from ``test_history_collect.py``: the fixture
origin is ``127.0.0.1``, which is never sent to an archive (ADR 0019), so the
canned collector below answers as if the origin were ``example.com``. The
archive adapters themselves replay recorded cassettes in
``test_history_sources.py``; nothing here touches the network.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any

import httpx

from robots_intel.application.inputs import plan_origins
from robots_intel.application.use_cases.analyse_run import RunResult
from robots_intel.application.use_cases.collect_history import (
    CollectHistory,
    HistoryOptions,
    HistoryOutcome,
)
from robots_intel.domain.history.snapshots import ARCHIVE_COMMON_CRAWL, ARCHIVE_WAYBACK
from robots_intel.domain.origins.models import Origin
from robots_intel.domain.status import BotVerdict, HistoricalStatus
from robots_intel.infrastructure.reporting.json_report import render_json
from robots_intel.interfaces.api.app import create_app
from robots_intel.interfaces.composition import Container
from tests.fixtures.server import FixtureServer
from tests.integration.test_history_collect import FakeArchive, ref

OLD = b"User-agent: *\nDisallow: /admin\n"
GPTBOT = b"User-agent: *\nDisallow: /admin\n\nUser-agent: GPTBot\nDisallow: /\n"
HTML = b"<!DOCTYPE html><html><body>soft 404</body></html>"
STAND_IN = Origin("https", "example.com")


def archive() -> FakeArchive:
    return FakeArchive(
        ARCHIVE_WAYBACK,
        (ref(ARCHIVE_WAYBACK, 1, "A"), ref(ARCHIVE_WAYBACK, 400, "B"), ref(ARCHIVE_WAYBACK, 800, "C")),
        bodies={
            "https://archive.invalid/wayback/1": OLD,
            "https://archive.invalid/wayback/400": HTML,
            "https://archive.invalid/wayback/800": GPTBOT,
        },
    )


@dataclass(slots=True)
class CannedHistory(CollectHistory):
    """Asks the fakes about ``example.com`` whatever origin the run passes, and records which."""

    origins: list[str] | None = None

    async def __call__(self, origin: Origin, options: HistoryOptions) -> HistoryOutcome:
        if self.origins is not None:
            self.origins.append(origin.key)
        return await CollectHistory.__call__(self, STAND_IN, options)


async def run_with_history(
    container: Container, *, enabled: bool = True, asked: list[str] | None = None
) -> tuple[RunResult, list[str]]:
    run = replace(container.analyse_run(), collect_history=CannedHistory((archive(),), asked))
    with FixtureServer() as server:
        result = await run(
            plan_origins([server.origin]),
            container.analysis_options(agents=("*", "GPTBot")),
            history=HistoryOptions(enabled=enabled),
            retain_analyses=True,
        )
        return result, list(server.log.paths)


# --------------------------------------------------------------------------- #
# the run
# --------------------------------------------------------------------------- #


async def test_a_run_with_history_stores_and_explains_it_beside_the_live_result(
    local_container: Container,
) -> None:
    asked: list[str] = []
    result, paths = await run_with_history(local_container, asked=asked)
    assert paths == ["/robots.txt"], "history made a request to the origin"
    ((key, origin_id),) = result.origin_ids.items()
    assert asked == [key]

    outcome = result.history[key]
    assert outcome.status is HistoricalStatus.SNAPSHOTS_FOUND
    assert len(outcome.snapshots) == 3
    changes = result.history_changes[key]
    assert changes.unreadable == 1
    assert [p.verdict for p in changes.timelines["gptbot"]] == [
        BotVerdict.ALLOWED,
        BotVerdict.FULLY_BLOCKED,
        BotVerdict.ALLOWED,
    ]
    # The live analysis is untouched by the archived GPTBot block.
    (analysis,) = result.analyses
    assert {a.token.lower(): a.verdict for a in analysis.agents}["gptbot"] is BotVerdict.ALLOWED

    async with local_container.unit_of_work() as uow:
        record = await uow.origins.get(origin_id)
        assert record is not None
        assert record.historical_status is HistoricalStatus.SNAPSHOTS_FOUND
        assert len(await uow.origins.list_snapshots(origin_id)) == 3


async def test_history_off_asks_no_archive_and_reports_nothing(local_container: Container) -> None:
    asked: list[str] = []
    result, _ = await run_with_history(local_container, enabled=False, asked=asked)
    assert asked == []
    assert result.history == {} == result.history_changes
    (origin,) = json.loads(render_json(result, generated_at="2026-12-05T00:00:00+00:00"))["origins"]
    assert origin["history"] is None


async def test_the_real_collector_never_sends_a_loopback_origin_to_an_archive(
    local_container: Container,
) -> None:
    """The container's own archive sources, unpatched: refused before any request is built."""
    with FixtureServer() as server:
        result = await local_container.analyse_run()(
            plan_origins([server.origin]),
            local_container.analysis_options(),
            history=HistoryOptions(enabled=True, wayback=True, common_crawl=True),
            retain_analyses=True,
        )
        assert list(server.log.paths) == ["/robots.txt"]
    (outcome,) = result.history.values()
    assert outcome.status is HistoricalStatus.NOT_REQUESTED
    assert {r.archive for r in outcome.archives} == {ARCHIVE_WAYBACK, ARCHIVE_COMMON_CRAWL}
    assert all("is an IP address" in (r.unavailable_reason or "") for r in outcome.archives)
    assert outcome.snapshots == ()


# --------------------------------------------------------------------------- #
# the JSON report
# --------------------------------------------------------------------------- #


async def test_the_report_carries_the_history_block(local_container: Container) -> None:
    result, _ = await run_with_history(local_container)
    (origin,) = json.loads(render_json(result, generated_at="2026-12-05T00:00:00+00:00"))["origins"]
    history: dict[str, Any] = origin["history"]
    assert history["status"] == "snapshots_found"
    assert "never alter the live result" in history["note"]
    assert [a["archive"] for a in history["archives"]] == [ARCHIVE_WAYBACK]
    assert len(history["snapshots"]) == 3
    assert history["unreadable"] == 1
    gptbot = history["timeline"]["gptbot"]
    assert [p["verdict"] for p in gptbot] == ["allowed", "fully_blocked", "allowed"]
    assert gptbot[1]["changed_after"] is not None
    assert "changed between" in gptbot[1]["summary"]
    assert "gptbot: Disallow: /" in history["diffs"][0]["added_rules"]


# --------------------------------------------------------------------------- #
# the API
# --------------------------------------------------------------------------- #


def client_for(container: Container) -> httpx.AsyncClient:
    app = create_app(container=container)
    app.state.container = container  # ASGITransport runs no lifespan
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def test_the_api_lists_snapshots_and_diffs_two_versions(local_container: Container) -> None:
    result, _ = await run_with_history(local_container)
    (origin_id,) = result.origin_ids.values()
    async with client_for(local_container) as client:
        listed = await client.get(f"/api/v1/origins/{origin_id}/history")
        assert listed.status_code == 200
        snapshots = listed.json()
        assert [s["archive"] for s in snapshots] == [ARCHIVE_WAYBACK] * 3
        old, _html, gptbot = (s["raw_sha256"] for s in snapshots)

        diffed = await client.get(
            f"/api/v1/origins/{origin_id}/history/diff",
            params={"from_sha256": old, "to_sha256": gptbot, "agent": ["*", "GPTBot"]},
        )
        assert diffed.status_code == 200
        body = diffed.json()
        assert body["added_rules"] == ["gptbot: Disallow: /"]
        assert body["changed_bots"] == ["gptbot"]
        assert body["bots"][0].startswith("gptbot: allowed -> fully_blocked")
        assert body["readable"] == [True, True]

        # The live body is a version too.
        (analysis,) = result.analyses
        live = analysis.attempts[-1].body
        assert live is not None
        against_live = await client.get(
            f"/api/v1/origins/{origin_id}/history/diff",
            params={"from_sha256": gptbot, "to_sha256": live.sha256, "agent": "GPTBot"},
        )
        assert against_live.status_code == 200
        assert "gptbot: Disallow: /" in against_live.json()["removed_rules"]


async def test_an_unknown_origin_or_version_is_a_404(local_container: Container) -> None:
    result, _ = await run_with_history(local_container, enabled=False)
    (origin_id,) = result.origin_ids.values()
    async with client_for(local_container) as client:
        assert (await client.get("/api/v1/origins/no-such-origin/history")).status_code == 404
        assert (await client.get(f"/api/v1/origins/{origin_id}/history")).json() == []
        missing = await client.get(
            f"/api/v1/origins/{origin_id}/history/diff",
            params={"from_sha256": "0" * 64, "to_sha256": "1" * 64},
        )
        assert missing.status_code == 404
        assert "Not a stored version" in missing.text
        unknown = await client.get(
            "/api/v1/origins/no-such-origin/history/diff",
            params={"from_sha256": "0" * 64, "to_sha256": "1" * 64},
        )
        assert unknown.status_code == 404
