"""The dashboard's read-model pages: Results, Bot policies, Diagnostics, Reports, Settings (ADR 0028).

Every figure these pages show is counted from storage by ``SqlStatistics``. The tests run
real analyses against local fixture servers, one that serves a robots.txt and one that
answers with a challenge, then check that the numbers on each page match what was stored,
that every filter refuses a value it does not know, and that the pages send nothing to
any website.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import httpx
import pytest

from robots_intel.config import DatabaseSettings
from robots_intel.interfaces.api.app import create_app
from robots_intel.interfaces.composition import Container
from tests.fixtures.server import FixtureServer
from tests.integration.test_dashboard import assert_secured, drain, review, start, token

pytestmark = pytest.mark.anyio

PAGES = (
    "/dashboard",
    "/dashboard/new",
    "/dashboard/runs",
    "/dashboard/results",
    "/dashboard/bots",
    "/dashboard/diagnostics",
    "/dashboard/reports",
    "/dashboard/system",
    "/dashboard/settings",
)


@pytest.fixture
async def dash(local_container: Container, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    analysis = local_container.settings.analysis.model_copy(update={"export_dir": str(tmp_path / "exports")})
    local_container.settings = local_container.settings.model_copy(update={"analysis": analysis})
    app = create_app(container=local_container)
    app.state.container = local_container
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


@pytest.fixture
def challenge_server() -> Iterator[FixtureServer]:
    with FixtureServer(root_mode="challenge") as server:
        yield server


@pytest.fixture
def second_challenge_server() -> Iterator[FixtureServer]:
    with FixtureServer(root_mode="challenge") as server:
        yield server


async def analyse(dash: httpx.AsyncClient, container: Container, urls: str) -> str:
    """Run one analysis through the dashboard and return the run id."""
    reviewed = await review(dash, await token(dash), urls)
    assert reviewed.status_code == 200, reviewed.text
    started = await start(dash, reviewed.text)
    assert started.status_code == 303, started.text
    await drain(container)
    return str(started.headers["location"]).rsplit("/", 1)[-1]


async def test_every_page_answers_on_an_empty_database(dash: httpx.AsyncClient) -> None:
    for path in PAGES:
        page = await dash.get(path)
        assert page.status_code == 200, (path, page.text[:300])
        assert_secured(page)
        assert 'nav aria-label="Main"' in page.text
    assert "No origin matches." in (await dash.get("/dashboard/results")).text
    assert "Nothing needs you" in (await dash.get("/dashboard")).text


async def test_the_pages_count_what_was_stored(
    dash: httpx.AsyncClient,
    local_container: Container,
    fixture_server: FixtureServer,
    challenge_server: FixtureServer,
) -> None:
    run_id = await analyse(dash, local_container, f"{fixture_server.origin}\n{challenge_server.origin}")
    assert set(fixture_server.log.paths) == {"/robots.txt"}
    assert set(challenge_server.log.paths) == {"/robots.txt"}, "a challenge is not retried around"

    stats = local_container.statistics()
    summary = await stats.summary()
    assert (summary.origins_total, summary.origins_finished) == (2, 2)
    assert summary.retrieval_ok == 1
    assert summary.retrieval_failed == 1
    assert summary.challenges_total == 1
    assert summary.runs_total == 1
    needs = await stats.needs_attention()
    assert [(g.status, g.count) for g in needs] == [("challenge_detected", 1)]
    per_run = await stats.breakdown(run_id=run_id)
    assert dict(per_run.retrieval) == {"success": 1, "challenge_detected": 1}
    assert dict((await stats.breakdown(run_id="no-such-run")).retrieval) == {}

    overview = (await dash.get("/dashboard")).text
    assert "challenge_detected" in overview
    assert "Needs you" in overview
    assert "it was not bypassed" in overview, "each cause is explained in plain words"
    assert "127.0.0.1" in overview

    run_page = await dash.get(f"/dashboard/runs/{run_id}")
    assert run_page.status_code == 200
    assert '<section id="progress"' in run_page.text
    assert f"/dashboard/results?run={run_id}" in run_page.text

    for path in PAGES:
        page = await dash.get(path)
        assert page.status_code == 200, (path, page.text[:300])

    diagnostics = (await dash.get("/dashboard/diagnostics")).text
    assert 'id="failures"' in diagnostics
    assert "challenge_detected" in diagnostics

    bots = (await dash.get("/dashboard/bots")).text
    assert 'id="bot-policies"' in bots
    assert "GPTBot" in bots
    assert "not analysed yet" not in bots, "every catalogued bot was evaluated for the readable origin"
    assert set(fixture_server.log.paths) == {"/robots.txt"}, "reading the pages sends nothing"


async def test_results_filters_and_the_panel(
    dash: httpx.AsyncClient,
    local_container: Container,
    fixture_server: FixtureServer,
    challenge_server: FixtureServer,
) -> None:
    run_id = await analyse(dash, local_container, f"{fixture_server.origin}\n{challenge_server.origin}")
    everything = await dash.get("/dashboard/results")
    assert everything.status_code == 200
    assert "2 of 2" in everything.text
    assert len(re.findall(r'<a class="host"', everything.text)) == 2

    ok = await dash.get("/dashboard/results", params={"retrieval_status": "success"})
    assert "1 of 1" in ok.text
    assert str(fixture_server.port) in ok.text
    assert f"127.0.0.1:{challenge_server.port}" not in ok.text

    for params in (
        {"q": str(challenge_server.port)},
        {"run": run_id, "provider": "cloudflare"},
        {"policy_status": "unknown"},
    ):
        found = await dash.get("/dashboard/results", params=params)
        assert found.status_code == 200, params
        assert "1 of 1" in found.text, params

    by_bot = await dash.get("/dashboard/results", params={"bot": "GPTBot", "bot_verdict": "allowed"})
    assert by_bot.status_code == 200
    assert "GPTBot verdict" in by_bot.text

    none = await dash.get("/dashboard/results", params={"q": "no-such-host.invalid"})
    assert "No origin matches." in none.text

    for bad in (
        {"retrieval_status": "bypassed"},
        {"policy_status": "maybe"},
        {"provider": "nobody"},
        {"bot": "NotARealBot"},
        {"bot_verdict": "allowed"},
        {"bot": "GPTBot", "bot_verdict": "sort_of"},
    ):
        refused = await dash.get("/dashboard/results", params=bad)
        assert refused.status_code == 422, bad
        assert 'class="problem"' in refused.text, bad

    origin_id = re.search(r'href="/dashboard/origins/([^"?/]+)"', ok.text)
    assert origin_id is not None
    panel = await dash.get(f"/dashboard/origins/{origin_id.group(1)}/panel")
    assert panel.status_code == 200
    assert_secured(panel)
    assert panel.text.lstrip().startswith('<div id="drawer"')
    for part in ("Retrieval", "Rules", "Bots", "Raw robots.txt", "Provenance", "Disallow: /admin"):
        assert part in panel.text, part
    assert f"/dashboard/origins/{origin_id.group(1)}" in panel.text, "the panel links the 15-tab page"
    closed = await dash.get("/dashboard/panel/close")
    assert closed.text == '<div id="drawer" class="drawer-slot"></div>'
    missing = await dash.get("/dashboard/origins/nope/panel")
    assert missing.status_code == 404


async def test_the_challenge_panel_shows_headers_without_cookie_values(
    dash: httpx.AsyncClient, local_container: Container, challenge_server: FixtureServer
) -> None:
    await analyse(dash, local_container, challenge_server.origin)
    listing = (await dash.get("/dashboard/results")).text
    origin_id = re.search(r'href="/dashboard/origins/([^"?/]+)"', listing)
    assert origin_id is not None
    panel = (await dash.get(f"/dashboard/origins/{origin_id.group(1)}/panel")).text
    assert "cf-mitigated" in panel
    assert "fixture-value" not in panel, "cookie values are redacted"
    assert "never permission to crawl" in panel
    retrieval = (await dash.get(f"/dashboard/origins/{origin_id.group(1)}?tab=retrieval")).text
    assert "Response details" in retrieval
    assert "fixture-value" not in retrieval


async def test_reports_lists_and_downloads_every_format(
    dash: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    run_id = await analyse(dash, local_container, fixture_server.origin)
    exports_url = f"/dashboard/runs/{run_id}/exports"
    for report_format in ("json", "csv", "xlsx", "txt"):
        created = await dash.post(
            exports_url, data={"csrf": await token(dash, exports_url), "report_format": report_format}
        )
        assert created.status_code == 303, report_format
    reports = await dash.get("/dashboard/reports")
    assert reports.status_code == 200
    links = re.findall(r'href="(/dashboard/runs/[^"]+/download)"', reports.text)
    assert len(links) == 4
    for link in links:
        got = await dash.get(link)
        assert got.status_code == 200, link
        assert got.headers["content-disposition"].startswith("attachment")
    assert f'href="{exports_url}"' in reports.text, "each run offers Create export"
    assert set(fixture_server.log.paths) == {"/robots.txt"}, "exporting sends nothing"


async def test_settings_masks_the_database_password(local_container: Container, tmp_path: Path) -> None:
    secret = "s3cret-db-pass"  # pragma: allowlist secret
    database = DatabaseSettings(url=f"postgresql+asyncpg://robots:{secret}@db.invalid:5432/robots")
    local_container.settings = local_container.settings.model_copy(update={"database": database})
    app = create_app(container=local_container)
    app.state.container = local_container
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        page = await c.get("/dashboard/settings")
    assert page.status_code == 200
    assert secret not in page.text
    assert "robots:***@db.invalid" in page.text
    assert "authentication is off" in page.text


async def test_the_status_lights(dash: httpx.AsyncClient) -> None:
    lights = await dash.get("/dashboard/status")
    assert lights.status_code == 200
    assert lights.text.lstrip().startswith('<ul class="lights">')
    assert "Database" in lights.text
    assert "Runs in flight" in lights.text
    page = (await dash.get("/dashboard")).text
    assert 'hx-get="/dashboard/status"' in page or "/dashboard/system" in page


async def test_needs_you_names_only_a_few_hosts_per_cause(
    dash: httpx.AsyncClient,
    local_container: Container,
    challenge_server: FixtureServer,
    second_challenge_server: FixtureServer,
) -> None:
    await analyse(dash, local_container, f"{challenge_server.origin}\n{second_challenge_server.origin}")
    stats = local_container.statistics()
    (group,) = await stats.needs_attention(hosts_per_group=1)
    assert (group.status, group.count, len(group.examples)) == ("challenge_detected", 2, 1)
    (both,) = await stats.needs_attention()
    assert len(both.examples) == 2
    newest_first = [origin_id for origin_id, _ in both.examples]
    assert newest_first == sorted(newest_first, reverse=True)
    run_page = (await dash.get("/dashboard/runs")).text
    run_id = re.search(r'href="/dashboard/runs/(run_[^"/]+)"', run_page)
    assert run_id is not None
    progress = (await dash.get(f"/dashboard/runs/{run_id.group(1)}")).text
    assert "including one that answered 404" in progress, "the failed tally is explained"
