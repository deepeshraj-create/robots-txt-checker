"""Browser-rung capabilities (ADR 0034): binary reuse, launch reliability, configuration,
lifecycle and opt-in diagnostics. Loopback fixtures and stubs only.

Nothing here changes who the browsers say they are or when they run: the fingerprint stays pinned,
the User-Agent stays ours, Camoufox stays the fourth rung, and a challenge still stops the ladder.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.retrieval import AdapterAvailability, RobotsFetchRequest
from robots_intel.config import Settings
from robots_intel.domain.errors import AdapterUnavailableError
from robots_intel.domain.status import AdapterName, RetrievalStatus
from robots_intel.infrastructure.retrieval import camoufox as camoufox_module
from robots_intel.infrastructure.retrieval.browser import BrowserRetrievalAdapter, ChromiumEngine
from robots_intel.infrastructure.retrieval.camoufox import (
    CamoufoxEngine,
    camoufox_availability,
    camoufox_launch_hint,
    msix_real_path,
)
from robots_intel.interfaces.composition import Container
from tests.conftest import configured_camoufox_executable
from tests.fixtures.server import FixtureServer

UA = "RobotsIntelTest/1.0 (+https://example.invalid/robots-intelligence-bot)"


def fetch_request(origin: str) -> RobotsFetchRequest:
    return RobotsFetchRequest(
        resource=plan_origins([origin]).resources[0],
        user_agent=UA,
        timeout_seconds=10.0,
        max_bytes=512 * 1024,
        max_redirects=5,
        correlation_id="corr_caps",
    )


# --------------------------------------------------------------------------- #
# 9. Reuse existing binaries: nothing is ever downloaded or deleted
# --------------------------------------------------------------------------- #


@pytest.fixture
def no_camoufox_installed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """No active build, and every download or cleanup entry point booby-trapped."""
    pytest.importorskip("camoufox")
    from camoufox import multiversion, pkgman  # noqa: PLC0415 - optional dependency

    calls: list[str] = []

    def trap(name: str) -> Any:
        def called(*_: Any, **__: Any) -> Any:
            calls.append(name)
            msg = f"{name} must never be called by this platform"
            raise AssertionError(msg)

        return called

    monkeypatch.setattr(multiversion, "get_active_path", lambda: None)
    monkeypatch.setattr(pkgman.CamoufoxFetcher, "install", trap("CamoufoxFetcher.install"))
    monkeypatch.setattr(multiversion, "remove_incompatible_data", trap("remove_incompatible_data"))
    monkeypatch.setattr(pkgman, "camoufox_path", trap("camoufox_path"))
    return calls


@pytest.mark.usefixtures("no_camoufox_installed")
def test_availability_never_downloads_or_cleans_when_no_build_is_installed(
    no_camoufox_installed: list[str],
) -> None:
    availability = camoufox_availability()
    assert availability.installed
    assert not availability.browser_present
    assert availability.reason is not None
    assert "nothing is downloaded automatically" in availability.reason
    assert no_camoufox_installed == []


async def test_a_launch_with_no_build_fails_without_downloading(no_camoufox_installed: list[str]) -> None:
    engine = CamoufoxEngine()
    with pytest.raises(RuntimeError, match="nothing is downloaded automatically"):
        await engine.launch()
    assert no_camoufox_installed == []
    assert engine._driver is None, "no Playwright driver is left running after a refused launch"


def test_the_installed_build_is_found_read_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, no_camoufox_installed: list[str]
) -> None:
    from camoufox import multiversion  # noqa: PLC0415 - optional dependency

    build = tmp_path / "browsers" / "official" / "158.0.1-beta.41-x"
    build.mkdir(parents=True)
    (build / "camoufox.exe").write_bytes(b"MZ")
    (build / "version.json").write_text(json.dumps({"version": "158.0.1", "build": "beta.41"}))
    monkeypatch.setattr(multiversion, "get_active_path", lambda: build)

    availability = camoufox_availability()
    assert availability.browser_present
    assert availability.browser_path == str(build / "camoufox.exe")
    assert availability.version == "158.0.1-beta.41"
    assert no_camoufox_installed == []


# --------------------------------------------------------------------------- #
# 8. Launch reliability: the MSIX hint, and no relaunch storm
# --------------------------------------------------------------------------- #


def test_the_real_path_of_an_msix_redirected_build_is_found(tmp_path: Path) -> None:
    local = tmp_path / "AppData" / "Local"
    virtual = local / "camoufox" / "Cache" / "camoufox.exe"
    real = local / "Packages" / "Claude_abc" / "LocalCache" / "Local" / "camoufox" / "Cache" / "camoufox.exe"
    real.parent.mkdir(parents=True)
    real.write_bytes(b"MZ")
    assert msix_real_path(virtual) == (real,)
    assert msix_real_path(tmp_path / "elsewhere" / "camoufox.exe") == ()


def test_spawn_unknown_gets_the_configuration_hint(tmp_path: Path) -> None:
    local = tmp_path / "AppData" / "Local"
    virtual = local / "camoufox" / "camoufox.exe"
    real = local / "Packages" / "App_1" / "LocalCache" / "Local" / "camoufox" / "camoufox.exe"
    real.parent.mkdir(parents=True)
    real.write_bytes(b"MZ")
    hint = camoufox_launch_hint("Error: BrowserType.launch: spawn UNKNOWN", str(virtual))
    assert hint is not None
    assert "ROBOTS_INTEL__RETRIEVAL__CAMOUFOX_EXECUTABLE" in hint
    assert str(real) in hint
    assert camoufox_launch_hint("Error: timeout", str(virtual)) is None


@dataclass(slots=True)
class UnlaunchableEngine:
    adapter: AdapterName = AdapterName.CAMOUFOX
    launches: int = 0

    @property
    def profile(self) -> str:
        return "camoufox-stub"

    async def availability(self) -> AdapterAvailability:
        return AdapterAvailability(adapter=self.adapter, installed=True, browser_present=True)

    async def launch(self) -> Any:
        self.launches += 1
        message = "Error: BrowserType.launch: spawn UNKNOWN"
        raise RuntimeError(message)

    def launch_hint(self, detail: str) -> str | None:
        return "set the real path" if "spawn UNKNOWN" in detail else None

    async def aclose(self) -> None:
        return


@dataclass(slots=True)
class Monotonic:
    now: float = 1000.0

    def __call__(self) -> float:
        return self.now


def unlaunchable_adapter(
    container: Container, engine: UnlaunchableEngine, clock: Monotonic, retry: float = 300.0
) -> BrowserRetrievalAdapter:
    return BrowserRetrievalAdapter(
        policy_factory=container.retrieval_policy,
        ssrf_factory=container.ssrf_guard,
        clock=container.clock,
        engine=engine,
        allowed_hosts=frozenset(),
        launch_retry_seconds=retry,
        monotonic=clock,
    )


async def test_a_failed_launch_is_not_retried_for_every_origin(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    engine, clock = UnlaunchableEngine(), Monotonic()
    adapter = unlaunchable_adapter(local_container, engine, clock)

    with pytest.raises(AdapterUnavailableError) as first:
        await adapter.fetch(fetch_request(fixture_server.origin))
    assert "spawn UNKNOWN" in first.value.reason
    assert "set the real path" in first.value.reason

    clock.now += 60
    with pytest.raises(AdapterUnavailableError) as second:
        await adapter.fetch(fetch_request(fixture_server.origin))
    assert engine.launches == 1, "a broken browser is not relaunched per origin"
    assert "not retried until" in second.value.reason
    assert "spawn UNKNOWN" in second.value.reason

    clock.now += 300
    with pytest.raises(AdapterUnavailableError):
        await adapter.fetch(fetch_request(fixture_server.origin))
    assert engine.launches == 2, "after the wait the launch is tried once more"
    assert fixture_server.log.paths == (), "the origin was never contacted"


async def test_a_zero_wait_retries_every_launch(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    engine, clock = UnlaunchableEngine(), Monotonic()
    adapter = unlaunchable_adapter(local_container, engine, clock, retry=0.0)
    for _ in range(2):
        with pytest.raises(AdapterUnavailableError):
            await adapter.fetch(fetch_request(fixture_server.origin))
    assert engine.launches == 2


# --------------------------------------------------------------------------- #
# 5 and 6. Headless mode and timeouts are configuration, never identity
# --------------------------------------------------------------------------- #


def test_the_browser_settings_have_safe_defaults() -> None:
    retrieval = Settings().retrieval
    assert retrieval.browser_headless is True
    assert retrieval.browser_launch_timeout_seconds == 30.0
    assert retrieval.browser_launch_retry_seconds == 300.0
    assert retrieval.browser_diagnostics_dir is None


def test_a_relative_diagnostics_directory_is_refused() -> None:
    with pytest.raises(ValueError, match="absolute"):
        Settings.model_validate({"retrieval": {"browser_diagnostics_dir": "shots"}})


def test_chromium_launch_options_carry_mode_and_timeout() -> None:
    options = ChromiumEngine(headless=False, launch_timeout_seconds=12.5).launch_options()
    assert options["headless"] is False
    assert options["timeout"] == 12_500
    args = options["args"]
    assert isinstance(args, list)
    assert "--disable-background-networking" in args
    assert ChromiumEngine(headless=False).profile == "playwright-chromium-headed"


def test_camoufox_launch_options_carry_mode_and_timeout_and_keep_the_fixed_identity() -> None:
    pytest.importorskip("camoufox")
    headed = CamoufoxEngine(headless=False, launch_timeout_seconds=12.0).launch_options()
    headless = CamoufoxEngine().launch_options()
    assert headed["headless"] is False
    assert headed["timeout"] == 12_000
    assert headed["humanize"] is False
    assert headed["geoip"] is False
    assert headed["fingerprint"] == headless["fingerprint"], "the mode never changes the identity"
    assert CamoufoxEngine(headless=False).profile.endswith("-headed")


def test_the_container_passes_the_browser_settings_to_both_engines(
    local_container: Container, tmp_path: Path
) -> None:
    retrieval = local_container.settings.retrieval.model_copy(
        update={
            "browser_headless": False,
            "browser_launch_timeout_seconds": 15.0,
            "browser_launch_retry_seconds": 42.0,
            "browser_diagnostics_dir": str(tmp_path / "diag"),
        }
    )
    local_container.settings = local_container.settings.model_copy(update={"retrieval": retrieval})
    chromium, camoufox = local_container.browser_adapters()
    for adapter in (chromium, camoufox):
        assert adapter.engine.headless is False  # type: ignore[attr-defined]
        assert adapter.engine.launch_timeout_seconds == 15  # type: ignore[attr-defined]
        assert adapter.launch_retry_seconds == 42
        assert adapter.diagnostics_dir == tmp_path / "diag"
    assert chromium.name is AdapterName.PLAYWRIGHT
    assert camoufox.name is AdapterName.CAMOUFOX


# --------------------------------------------------------------------------- #
# 2, 3 and 4. Rendering, inspection and screenshots, with a real Chromium
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class Diagnostics:
    directory: Path
    pngs: list[Path] = field(default_factory=list)

    def read(self) -> list[dict[str, Any]]:
        self.pngs = sorted(self.directory.glob("*.png"))
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.directory.glob("*.json"))]


def chromium_adapter(container: Container, directory: Path | None) -> BrowserRetrievalAdapter:
    return BrowserRetrievalAdapter(
        policy_factory=container.retrieval_policy,
        ssrf_factory=container.ssrf_guard,
        clock=container.clock,
        engine=ChromiumEngine(),
        diagnostics_dir=directory,
    )


@pytest.mark.browser
async def test_a_diagnostic_screenshot_and_rendered_summary_are_written_beside_the_evidence(
    local_container: Container, fixture_server: FixtureServer, tmp_path: Path
) -> None:
    diagnostics = Diagnostics(tmp_path / "diag")
    adapter = chromium_adapter(local_container, diagnostics.directory)
    try:
        first = await adapter.fetch(fetch_request(fixture_server.origin))
        second = await adapter.fetch(fetch_request(fixture_server.origin))
    finally:
        await adapter.aclose()

    assert first.status is RetrievalStatus.SUCCESS
    assert second.status is RetrievalStatus.SUCCESS
    records = diagnostics.read()
    assert len(diagnostics.pngs) == 2, "a second attempt never overwrites the first"
    for png in diagnostics.pngs:
        assert png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    record = records[0]
    assert record["adapter"] == "playwright"
    assert record["status"] == "success"
    assert record["http_status"] == 200
    assert record["user_agent"] == UA
    assert record["rendered_text_chars"] > 0
    assert first.body is not None
    assert record["raw_bytes"] == first.body.length
    assert record["screenshot"].endswith(".png")
    assert fixture_server.log.paths == ("/robots.txt", "/robots.txt"), "a screenshot requests nothing"


@pytest.mark.browser
async def test_a_challenge_is_photographed_and_still_stops(
    local_container: Container, tmp_path: Path
) -> None:
    diagnostics = Diagnostics(tmp_path / "diag")
    adapter = chromium_adapter(local_container, diagnostics.directory)
    with FixtureServer(root_mode="challenge") as server:
        try:
            execution = await adapter.fetch(fetch_request(server.origin))
        finally:
            await adapter.aclose()
        assert server.log.paths == ("/robots.txt",), "the page's own scripts reached nothing"
    assert execution.status is RetrievalStatus.CHALLENGE_DETECTED
    (record,) = diagnostics.read()
    assert record["status"] == "challenge_detected"
    assert len(diagnostics.pngs) == 1


@pytest.mark.browser
async def test_without_a_directory_nothing_is_written(
    local_container: Container, fixture_server: FixtureServer, tmp_path: Path
) -> None:
    adapter = chromium_adapter(local_container, None)
    try:
        execution = await adapter.fetch(fetch_request(fixture_server.origin))
    finally:
        await adapter.aclose()
    assert execution.status is RetrievalStatus.SUCCESS
    assert [p for p in tmp_path.rglob("*") if p.suffix in {".png", ".json"}] == []  # noqa: ASYNC240


@pytest.mark.browser
async def test_the_engine_is_released_and_can_launch_again(local_container: Container) -> None:
    engine = ChromiumEngine()
    first = await engine.launch()
    assert first.is_connected()
    await engine.aclose()
    assert not first.is_connected()
    assert engine._browser is None
    assert engine._driver is None
    second = await engine.launch()
    assert second.is_connected()
    await engine.aclose()


@pytest.mark.browser
async def test_a_failed_chromium_launch_releases_its_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = ChromiumEngine(launch_timeout_seconds=5)

    def refuse(_self: ChromiumEngine) -> dict[str, Any]:
        return {"headless": True, "args": [], "timeout": 5000, "executable_path": "Z:/none.exe"}

    monkeypatch.setattr(ChromiumEngine, "launch_options", refuse)
    with pytest.raises(Exception, match=r"none\.exe|doesn't exist|ENOENT|spawn"):
        await engine.launch()
    assert engine._driver is None, "the Playwright driver was left running"


def test_camoufox_stays_the_fourth_rung(local_container: Container) -> None:
    assert [a.name for a in local_container.browser_adapters()] == [
        AdapterName.PLAYWRIGHT,
        AdapterName.CAMOUFOX,
    ]
    assert {"timeout"} <= camoufox_module.ALLOWED_LAUNCH_OPTIONS
    assert "proxy" not in camoufox_module.ALLOWED_LAUNCH_OPTIONS


@pytest.mark.camoufox
async def test_camoufox_writes_diagnostics_and_keeps_the_honest_identity(
    local_container: Container, fixture_server: FixtureServer, tmp_path: Path
) -> None:
    """The real fourth rung, headless, with diagnostics on. Skips with the launch error if it
    cannot start here (inside the MSIX desktop app it cannot; ADR 0031)."""
    diagnostics = Diagnostics(tmp_path / "diag")
    adapter = BrowserRetrievalAdapter(
        policy_factory=local_container.retrieval_policy,
        ssrf_factory=local_container.ssrf_guard,
        clock=local_container.clock,
        engine=CamoufoxEngine(executable=configured_camoufox_executable()),
        allowed_hosts=frozenset(),
        diagnostics_dir=diagnostics.directory,
    )
    try:
        health = await adapter.health()
        if not health.healthy:
            pytest.skip(f"Camoufox will not launch on this host: {health.detail}")
        execution = await adapter.fetch(fetch_request(fixture_server.origin))
    finally:
        await adapter.aclose()
    assert execution.status is RetrievalStatus.SUCCESS
    assert fixture_server.log.paths == ("/robots.txt",)
    assert [e.headers.get("user-agent") for e in fixture_server.log.entries] == [UA]
    (record,) = diagnostics.read()
    assert record["adapter"] == "camoufox"
    assert record["profile"].endswith("-headless")
    assert record["rendered_text_chars"] > 0
    assert len(diagnostics.pngs) == 1
