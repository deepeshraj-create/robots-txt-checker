"""What an installation with nothing configured does (ADR 0036).

All four methods are on, in the fixed order, for every way a run can start: the
command line, the API, the dashboard and the job worker. The first answer ends
the sequence, a technical failure moves it on, a refusal stops it, and a method
that is missing or will not start is passed over with its reason.

Everything is loopback. The browsers are stubs in the default run, so what is
checked here is which method is asked and when; the last section walks the same
default ladder with the real ones, under ``-m browser`` and ``-m camoufox``.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from robots_intel.application.ports.retrieval import AdapterAvailability
from robots_intel.application.use_cases.retrieve_robots import AdapterLadder, LadderOutcome, StopReason
from robots_intel.application.use_cases.run_control import RunRequest
from robots_intel.config import DatabaseSettings, RetrievalSettings, Settings
from robots_intel.domain.errors import SsrfBlockedError
from robots_intel.domain.status import AdapterName, RetrievalStatus, may_escalate
from robots_intel.infrastructure.network.policy import RobotsOnlyPolicy
from robots_intel.infrastructure.network.ssrf import SsrfGuard
from robots_intel.infrastructure.persistence.tables import Base
from robots_intel.infrastructure.retrieval.browser import BrowserRetrievalAdapter
from robots_intel.infrastructure.retrieval.camoufox import camoufox_availability
from robots_intel.infrastructure.system import SystemClock
from robots_intel.interfaces import composition
from robots_intel.interfaces.api.app import create_app
from robots_intel.interfaces.cli.main import EXIT_INCOMPLETE, main
from robots_intel.interfaces.composition import Container, build_container
from tests.conftest import configured_camoufox_executable
from tests.fixtures.broken import HEALTHY, BrokenServer, Reply, head
from tests.integration.rungs import TEST_UA, request_for
from tests.integration.test_browser_error_isolation import (
    StubAnswer,
    StubBrowser,
    StubContext,
    StubRoute,
)
from tests.integration.test_browser_policy import StubEngine
from tests.integration.test_dashboard import review, start, token
from tests.integration.test_queued_run import drain
from tests.unit.test_env_template import PREFIX, template_keys

HTTP, CURL, CHROMIUM, CAMOUFOX = (
    AdapterName.HTTP,
    AdapterName.CURL_CFFI,
    AdapterName.PLAYWRIGHT,
    AdapterName.CAMOUFOX,
)
ALL_FOUR = (HTTP, CURL, CHROMIUM, CAMOUFOX)
NO_ANSWER = Reply()
SILENT = Reply(hold=True)


class Unlaunchable(StubEngine):
    """Installed, and will not start: what a browser rung often is on a new machine."""

    async def launch(self) -> Any:
        self.launches += 1
        message = f"{self.adapter.value} spawn UNKNOWN"
        raise RuntimeError(message)


class Missing(StubEngine):
    async def availability(self) -> AdapterAvailability:
        return AdapterAvailability(
            adapter=self.adapter,
            installed=False,
            reason=f"{self.adapter.value} is not importable",
            install_hint="install it",
        )


def default_settings(tmp_path: Path, **retrieval: object) -> Settings:
    """The defaults, plus only what a loopback test needs."""
    return Settings(
        environment="ci",
        database=DatabaseSettings(url=f"sqlite+aiosqlite:///{(tmp_path / 'run.db').as_posix()}"),
        retrieval=RetrievalSettings.model_validate(
            {
                "allow_private_addresses": True,
                "requests_per_second_per_host": 10.0,
                "timeout_seconds": 1.0,
                "user_agent": TEST_UA,
                **retrieval,
            }
        ),
    )


@pytest.fixture
def engines(monkeypatch: pytest.MonkeyPatch) -> dict[AdapterName, StubEngine]:
    """Installed browsers that will not start, built by the container in place of the real ones."""
    built: dict[AdapterName, StubEngine] = {
        CHROMIUM: Unlaunchable(adapter=CHROMIUM),
        CAMOUFOX: Unlaunchable(adapter=CAMOUFOX),
    }
    monkeypatch.setattr(composition, "ChromiumEngine", lambda **_: built[CHROMIUM])
    monkeypatch.setattr(composition, "CamoufoxEngine", lambda **_: built[CAMOUFOX])
    return built


@asynccontextmanager
async def container_for(settings: Settings) -> AsyncIterator[Container]:
    container = build_container(settings)
    async with container.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield container
    finally:
        await container.aclose()


# --------------------------------------------------------------------------- #
# The configuration
# --------------------------------------------------------------------------- #


def test_a_fresh_installation_has_all_four_methods_on_in_the_fixed_order() -> None:
    retrieval = Settings().retrieval
    assert retrieval.enable_curl_cffi is True
    assert retrieval.enable_playwright is True
    assert retrieval.enable_camoufox is True
    assert retrieval.browser_allowed_hosts == ()
    assert retrieval.camoufox_public_hosts is True
    assert build_container().configured_adapters() == ALL_FOUR
    assert tuple(rung.name for rung in build_container().retrieval_ladder().adapters) == ALL_FOUR


def test_a_fresh_installation_warns_about_no_browser() -> None:
    assert not any("camoufox" in warning for warning in Settings().startup_warnings())


def test_the_protections_keep_their_defaults() -> None:
    retrieval = Settings().retrieval
    assert retrieval.allow_private_addresses is False
    assert retrieval.requests_per_second_per_host == 1.0


@pytest.mark.parametrize(
    "key",
    [
        "ENABLE_CURL_CFFI",
        "ENABLE_PLAYWRIGHT",
        "ENABLE_CAMOUFOX",
        "BROWSER_ALLOWED_HOSTS",
        "CAMOUFOX_PUBLIC_HOSTS",
        "ALLOW_PRIVATE_ADDRESSES",
    ],
)
def test_the_env_template_states_the_defaults(key: str) -> None:
    """Somebody who copies the file must get what somebody who does not gets."""
    written = template_keys()[f"{PREFIX}RETRIEVAL__{key}"]
    assert written is not None
    default = getattr(Settings().retrieval, key.lower())
    assert json.loads(written) == (list(default) if isinstance(default, tuple) else default)


@pytest.mark.parametrize(
    ("switch", "left"),
    [
        ("enable_curl_cffi", (HTTP, CHROMIUM, CAMOUFOX)),
        ("enable_playwright", (HTTP, CURL, CAMOUFOX)),
        ("enable_camoufox", (HTTP, CURL, CHROMIUM)),
    ],
)
def test_one_method_can_be_turned_off_and_the_rest_keep_their_order(
    tmp_path: Path, switch: str, left: tuple[AdapterName, ...]
) -> None:
    assert build_container(default_settings(tmp_path, **{switch: False})).configured_adapters() == left


# --------------------------------------------------------------------------- #
# The same sequence, however a run starts
# --------------------------------------------------------------------------- #


async def _stored(container: Container) -> tuple[list[str], list[str]]:
    """What the newest run tried, and what it passed over."""
    async with container.unit_of_work() as uow:
        run = (await uow.runs.list(cursor=None, limit=1)).items[0]
        origin = (await uow.origins.list_for_run(run.run_id, cursor=None, limit=1)).items[0]
        attempts = await uow.attempts.list_for_origin(origin.origin_id)
    return [str(a.execution.adapter) for a in attempts], [str(n) for n, _ in origin.skipped_adapters]


@pytest.mark.parametrize("entry", ["queue", "api", "dashboard"])
@pytest.mark.parametrize("answers", [True, False], ids=["first answer", "no answer"])
async def test_every_way_to_start_a_run_walks_the_same_ladder(
    tmp_path: Path, engines: dict[AdapterName, StubEngine], entry: str, answers: bool
) -> None:
    """No method is named anywhere here. The worker that runs them is the same for all three."""
    with BrokenServer((HEALTHY if answers else NO_ANSWER,)) as server:
        async with container_for(default_settings(tmp_path)) as container:
            app = create_app(container=container)
            app.state.container = container
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                if entry == "queue":
                    await container.start_run()(RunRequest(rows=((1, server.origin),), source="test"))
                elif entry == "api":
                    posted = await client.post("/api/v1/runs", json={"urls": [server.origin]})
                    assert posted.status_code == 202, posted.text
                else:
                    reviewed = await review(client, await token(client), server.origin)
                    assert (await start(client, reviewed.text)).status_code == 303
            await drain(container)
            tried, skipped = await _stored(container)

        if answers:
            assert (tried, skipped) == (["http"], [])
            assert server.paths == ["/robots.txt"]
            assert [engine.launches for engine in engines.values()] == [0, 0]
        else:
            assert (tried, skipped) == (["http", "curl_cffi"], ["playwright", "camoufox"])
            assert [engine.launches for engine in engines.values()] == [1, 1]
        assert set(server.paths) == {"/robots.txt"}


def test_the_command_line_walks_the_same_ladder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, engines: dict[AdapterName, StubEngine]
) -> None:
    database = f"sqlite+aiosqlite:///{(tmp_path / 'cli.db').as_posix()}"
    for name, value in (
        ("ENVIRONMENT", "ci"),
        ("DATABASE__URL", database),
        ("RETRIEVAL__ALLOW_PRIVATE_ADDRESSES", "true"),
        ("RETRIEVAL__REQUESTS_PER_SECOND_PER_HOST", "10"),
        ("RETRIEVAL__TIMEOUT_SECONDS", "1"),
    ):
        monkeypatch.setenv(f"{PREFIX}{name}", value)

    async def create() -> None:
        engine = create_async_engine(database)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        await engine.dispose()

    asyncio.run(create())
    report = tmp_path / "report.json"
    with BrokenServer((NO_ANSWER,)) as server:
        assert main(["analyse", server.origin, "--output", str(report)]) == EXIT_INCOMPLETE
    ladder = json.loads(report.read_text(encoding="utf-8"))["origins"][0]["ladder"]
    assert [attempt["adapter"] for attempt in ladder["attempts"]] == ["http", "curl_cffi"]
    assert [skip["adapter"] for skip in ladder["skipped"]] == ["playwright", "camoufox"]
    assert [engine.launches for engine in engines.values()] == [1, 1]


# --------------------------------------------------------------------------- #
# When it moves on, and when it stops
# --------------------------------------------------------------------------- #


async def _walk(tmp_path: Path, *replies: Reply) -> tuple[LadderOutcome, BrokenServer]:
    with BrokenServer(replies) as server:
        async with container_for(default_settings(tmp_path)) as container:
            outcome = await container.retrieval_ladder().retrieve(
                request_for(server.origin, timeout_seconds=1.0)
            )
    assert set(server.paths) == {"/robots.txt"}
    return outcome, server


@pytest.mark.usefixtures("engines")
@pytest.mark.parametrize("failure", [NO_ANSWER, SILENT], ids=["dropped", "silent"])
async def test_the_second_method_is_tried_after_a_technical_failure_and_its_success_ends_it(
    tmp_path: Path, failure: Reply
) -> None:
    outcome, server = await _walk(tmp_path, failure, HEALTHY)
    assert [a.adapter for a in outcome.attempts] == [HTTP, CURL]
    assert outcome.status is RetrievalStatus.SUCCESS
    assert outcome.stop_reason == StopReason.CONCLUSIVE
    assert outcome.skipped == (), "a method the walk never reached was not passed over"
    assert server.paths == ["/robots.txt"] * 2


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (Reply(head("403 Forbidden", length=0)), RetrievalStatus.ACCESS_DENIED),
        (Reply(head("429 Too Many Requests", length=0)), RetrievalStatus.RATE_LIMITED),
        (
            Reply(head("403 Forbidden", "cf-mitigated: challenge", length=0)),
            RetrievalStatus.CHALLENGE_DETECTED,
        ),
        (Reply(head("403 Forbidden") + b"cut"), RetrievalStatus.ACCESS_DENIED),
        (Reply(head("429 Too Many Requests"), hold=True), RetrievalStatus.RATE_LIMITED),
    ],
    ids=["403", "429", "challenge", "403 cut off", "429 stalled"],
)
async def test_a_refusal_ends_the_sequence_and_no_browser_is_started(
    tmp_path: Path, engines: dict[AdapterName, StubEngine], reply: Reply, expected: RetrievalStatus
) -> None:
    outcome, server = await _walk(tmp_path, reply)
    assert [a.adapter for a in outcome.attempts] == [HTTP]
    assert outcome.status is expected
    assert outcome.stop_reason == StopReason.REFUSED
    assert server.paths == ["/robots.txt"]
    assert [engine.launches for engine in engines.values()] == [0, 0]


@pytest.mark.usefixtures("engines")
async def test_every_method_sends_the_same_honest_user_agent(tmp_path: Path) -> None:
    _, server = await _walk(tmp_path, NO_ANSWER)
    assert server.user_agents == [TEST_UA] * 2


# --------------------------------------------------------------------------- #
# A method that is missing, or will not start
# --------------------------------------------------------------------------- #


@pytest.mark.usefixtures("engines")
async def test_a_browser_that_will_not_start_is_passed_over_with_its_reason(tmp_path: Path) -> None:
    outcome, _ = await _walk(tmp_path, NO_ANSWER)
    assert [a.adapter for a in outcome.attempts] == [HTTP, CURL]
    assert [s.adapter for s in outcome.skipped] == [CHROMIUM, CAMOUFOX]
    assert all("spawn UNKNOWN" in s.reason for s in outcome.skipped)
    assert outcome.status is RetrievalStatus.CONNECTION_FAILURE, "the last real attempt is the result"


async def test_a_browser_that_is_not_installed_is_passed_over_with_its_reason(
    tmp_path: Path, engines: dict[AdapterName, StubEngine]
) -> None:
    engines[CHROMIUM] = Missing(adapter=CHROMIUM)
    outcome, _ = await _walk(tmp_path, NO_ANSWER)
    assert [s.adapter for s in outcome.skipped] == [CHROMIUM, CAMOUFOX], "the next one is still asked"
    assert outcome.skipped[0].reason == "playwright is not importable"
    assert outcome.skipped[0].install_hint == "install it"
    assert engines[CHROMIUM].launches == 0


@pytest.mark.parametrize(("retry_seconds", "launches"), [(0, 2), (300, 1)])
async def test_a_failed_launch_is_retried_when_the_configured_time_is_over(
    tmp_path: Path, retry_seconds: int, launches: int
) -> None:
    """The ladder used to remember it for the life of the process, whatever the setting said."""
    engine = Unlaunchable(adapter=CAMOUFOX)
    rung = BrowserRetrievalAdapter(
        policy_factory=RobotsOnlyPolicy,
        ssrf_factory=lambda: SsrfGuard(allow_private=True),
        clock=SystemClock(),
        engine=engine,
        any_public_host=True,
        launch_retry_seconds=retry_seconds,
    )
    ladder = AdapterLadder(adapters=[rung])
    for _ in range(2):
        outcome = await ladder.retrieve(request_for("http://127.0.0.1:50123"))
        assert [s.adapter for s in outcome.skipped] == [CAMOUFOX]
        assert "spawn UNKNOWN" in outcome.skipped[0].reason
    assert engine.launches == launches


# --------------------------------------------------------------------------- #
# Which hosts Camoufox may serve
# --------------------------------------------------------------------------- #

UNLISTED = "https://unlisted.example"


def _camoufox(
    tmp_path: Path, address: str, **retrieval: object
) -> tuple[BrowserRetrievalAdapter, StubEngine]:
    """The Camoufox rung exactly as the container configures it, with DNS and the browser stubbed."""
    settings = default_settings(tmp_path, allow_private_addresses=False, **retrieval)
    container = build_container(settings)
    rung = container._camoufox_adapter()
    engine = StubEngine(
        adapter=CAMOUFOX, browser=StubBrowser([StubContext(StubRoute(answer=StubAnswer(peer=address)))])
    )
    rung.engine = engine
    rung.ssrf_factory = lambda: SsrfGuard(resolver=lambda _host, _port: (address,))
    return rung, engine


async def test_by_default_camoufox_may_try_an_unlisted_public_host(tmp_path: Path) -> None:
    rung, engine = _camoufox(tmp_path, "93.184.215.14")
    execution = await rung.fetch(request_for(UNLISTED))
    assert execution.status is RetrievalStatus.SUCCESS
    assert execution.requested_url == f"{UNLISTED}/robots.txt"
    assert engine.launches == 1


@pytest.mark.parametrize("address", ["10.0.0.5", "127.0.0.1", "192.168.1.1", "169.254.169.254", "fd00::1"])
async def test_an_unlisted_host_on_a_private_network_is_still_refused(tmp_path: Path, address: str) -> None:
    """Lifting the restriction by name lifts nothing else: the address decides."""
    rung, _ = _camoufox(tmp_path, address)
    try:
        execution = await rung.fetch(request_for(UNLISTED))
    except SsrfBlockedError:
        return
    assert execution.status is RetrievalStatus.BLOCKED_BY_POLICY
    assert execution.http_status is None


@pytest.mark.parametrize(
    "retrieval",
    [{"camoufox_public_hosts": False}, {"browser_allowed_hosts": ["listed.example"]}],
    ids=["public hosts off", "a list"],
)
async def test_an_unlisted_host_is_skipped_with_the_setting_named(
    tmp_path: Path, retrieval: dict[str, object]
) -> None:
    rung, engine = _camoufox(tmp_path, "93.184.215.14", **retrieval)
    outcome = await AdapterLadder(adapters=[rung]).retrieve(request_for(UNLISTED))
    assert outcome.attempts == ()
    assert "retrieval.browser_allowed_hosts" in outcome.skipped[0].reason
    assert "nothing was requested" in outcome.skipped[0].reason
    assert engine.launches == 0


async def test_a_listed_host_is_served_and_the_list_binds_both_browsers(tmp_path: Path) -> None:
    rung, _ = _camoufox(tmp_path, "93.184.215.14", browser_allowed_hosts=["unlisted.example"])
    assert (await rung.fetch(request_for(UNLISTED))).status is RetrievalStatus.SUCCESS
    chromium, camoufox = build_container(
        default_settings(tmp_path, browser_allowed_hosts=["a.example"])
    ).browser_adapters()
    assert chromium.allowed_hosts == camoufox.allowed_hosts == frozenset({"a.example"})
    assert camoufox.any_public_host is False


@pytest.mark.usefixtures("engines")
@pytest.mark.parametrize(
    ("retrieval", "form_says", "settings_say"),
    [
        ({}, "the browser methods may try any public site", "any public host"),
        ({"camoufox_public_hosts": False}, "Camoufox is confined to this machine", "this machine only"),
        ({"browser_allowed_hosts": ["a.example"]}, "serve only the hosts listed", "<code>a.example</code>"),
    ],
    ids=["default", "public hosts off", "a list"],
)
async def test_the_dashboard_says_what_this_server_will_do(
    tmp_path: Path, retrieval: dict[str, object], form_says: str, settings_say: str
) -> None:
    async with container_for(default_settings(tmp_path, **retrieval)) as container:
        app = create_app(container=container)
        app.state.container = container
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            form = (await client.get("/dashboard/new")).text
            settings = (await client.get("/dashboard/settings")).text
    assert form_says in form.split('id="browser-hosts"', 1)[1].split("</p>", 1)[0]
    assert settings_say in settings.split('id="browser-hosts"', 1)[1].split("</dd>", 1)[0]


# --------------------------------------------------------------------------- #
# The default ladder with the real browsers
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("failures", "winner"),
    [
        pytest.param(2, CHROMIUM, marks=pytest.mark.browser, id="playwright answers"),
        pytest.param(3, CAMOUFOX, marks=pytest.mark.camoufox, id="camoufox answers"),
    ],
)
async def test_a_real_browser_gets_its_turn_when_the_earlier_methods_got_no_answer(
    tmp_path: Path, failures: int, winner: AdapterName
) -> None:
    """Each earlier method is dropped without an answer; the next one is asked for the same file.

    Skipped when the browser is not installed, or when nobody has said where it is and the
    package's own location will not start. A Camoufox this machine is configured to use, and that
    is on disk, has to launch: passing that over would hide exactly what this test is for.
    """
    executable = configured_camoufox_executable()
    settings = default_settings(tmp_path, timeout_seconds=5.0, camoufox_executable=executable)
    with BrokenServer((*[NO_ANSWER] * failures, HEALTHY)) as server:
        async with container_for(settings) as container:
            outcome = await container.retrieval_ladder().retrieve(
                request_for(server.origin, timeout_seconds=5.0)
            )
    reasons = {skip.adapter: skip.reason for skip in outcome.skipped}
    if winner in reasons:
        if winner is CAMOUFOX and executable and camoufox_availability(executable=executable).usable:
            pytest.fail(f"the configured Camoufox did not launch: {reasons[winner]}")
        pytest.skip(f"{winner.value} will not launch on this host: {reasons[winner]}")
    assert outcome.skipped == ()
    assert [a.adapter for a in outcome.attempts] == list(ALL_FOUR[: failures + 1])
    assert all(may_escalate(a.status) for a in outcome.attempts[:-1])
    assert outcome.chosen is outcome.attempts[-1]
    assert outcome.chosen.adapter is winner
    assert winner.value in outcome.chosen.profile, "the real browser's profile, not a stand-in's"
    assert outcome.status is RetrievalStatus.SUCCESS
    assert server.paths == ["/robots.txt"] * (failures + 1)
    assert set(server.user_agents) == {TEST_UA}
