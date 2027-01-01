"""The browser rungs' policy gates, with stub engines so no browser is needed.

CF-27: a browser that crashes mid-attempt is a skipped rung, not a connection
failure at the origin — the ladder would otherwise escalate on our own fault.

CF-28: the operator's allow-list refuses an unapproved host before anything is
resolved, waited for or launched; the refusal is per request, so the next
origin can still use the rung; and an unavailable rung still falls back.

CF-29: Camoufox runs only with an explicit list, and its launch options are
gated: every forbidden option is refused by name.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.retrieval import AdapterAvailability, RobotsFetchRequest
from robots_intel.application.use_cases.retrieve_robots import AdapterLadder, StopReason
from robots_intel.config import RetrievalSettings, Settings
from robots_intel.domain.errors import (
    BrowserCrashedError,
    ConfigurationError,
    HostNotAllowedError,
    OutOfScopeUrlError,
)
from robots_intel.domain.status import AdapterName, RetrievalStatus
from robots_intel.infrastructure.network.policy import RobotsOnlyPolicy
from robots_intel.infrastructure.network.ssrf import SsrfGuard
from robots_intel.infrastructure.retrieval.browser import BrowserRetrievalAdapter, _Leash
from robots_intel.infrastructure.retrieval.camoufox import (
    ALLOWED_LAUNCH_OPTIONS,
    FORBIDDEN_LAUNCH_OPTIONS,
    CamoufoxEngine,
    check_camoufox_options,
)
from robots_intel.infrastructure.retrieval.evidence import ExecutionBuilder
from robots_intel.interfaces.composition import build_container
from tests.conftest import FakeClock, configured_camoufox_executable, operator_settings
from tests.unit.test_escalation import FakeAdapter

LOOPBACK = "http://127.0.0.1:50123"


def request_for(origin: str) -> RobotsFetchRequest:
    return RobotsFetchRequest(
        resource=plan_origins([origin]).resources[0],
        user_agent="RobotsIntelTest/1.0 (+https://example.invalid/bot)",
        timeout_seconds=5.0,
        max_bytes=512 * 1024,
        max_redirects=5,
        correlation_id="corr_policy",
    )


class _DeadBrowser:
    """A browser whose context dies, the way a crashed renderer reports it."""

    version = "stub"

    async def new_context(self, **_: Any) -> Any:
        message = "BrowserContext.new_page: Target page, context or browser has been closed"
        raise RuntimeError(message)


@dataclass(slots=True)
class StubEngine:
    adapter: AdapterName = AdapterName.PLAYWRIGHT
    browser: Any = field(default_factory=_DeadBrowser)
    launches: int = 0

    @property
    def profile(self) -> str:
        return "stub"

    async def availability(self) -> AdapterAvailability:
        return AdapterAvailability(adapter=self.adapter, installed=True, browser_present=True)

    async def launch(self) -> Any:
        self.launches += 1
        return self.browser

    async def aclose(self) -> None:
        return


@dataclass(slots=True)
class CountingLimiter:
    acquired: list[str] = field(default_factory=list)

    async def acquire(self, host: str) -> None:
        self.acquired.append(host)

    def note_retry_after(self, host: str, seconds: float) -> None:  # pragma: no cover - never reached
        return

    def is_tripped(self, host: str) -> bool:  # pragma: no cover - never reached
        return False

    def note_failure(self, host: str) -> None:  # pragma: no cover - never reached
        return

    def note_success(self, host: str) -> None:  # pragma: no cover - never reached
        return

    def hold(self, host: str) -> Any:  # pragma: no cover - never reached
        raise NotImplementedError


def adapter(
    engine: StubEngine, allowed: frozenset[str] | None, limiter: CountingLimiter | None = None
) -> BrowserRetrievalAdapter:
    return BrowserRetrievalAdapter(
        policy_factory=RobotsOnlyPolicy,
        ssrf_factory=lambda: SsrfGuard(allow_private=True),
        clock=FakeClock(),
        rate_limiter=limiter,
        engine=engine,
        allowed_hosts=allowed,
    )


# --------------------------------------------------------------------------- #
# CF-28


async def test_cf_28_a_host_not_on_the_list_is_refused_before_anything_happens() -> None:
    engine = StubEngine()
    limiter = CountingLimiter()
    rung = adapter(engine, frozenset({"approved.example"}), limiter)

    with pytest.raises(HostNotAllowedError, match=r"not on retrieval.browser_allowed_hosts"):
        await rung.fetch(request_for("https://other.example"))

    assert engine.launches == 0, "no browser is started for an unapproved host"
    assert limiter.acquired == [], "no politeness slot is spent on a request never made"


async def test_cf_28_the_ladder_records_the_refusal_as_a_skip_and_forgets_it() -> None:
    """Per request: an unapproved host says nothing about the next origin."""
    http = FakeAdapter(AdapterName.HTTP, RetrievalStatus.TIMEOUT)
    engine = StubEngine()
    ladder = AdapterLadder([http, adapter(engine, frozenset())])

    refused = await ladder.retrieve(request_for("https://other.example"))
    assert [skip.adapter for skip in refused.skipped] == [AdapterName.PLAYWRIGHT]
    assert "browser_allowed_hosts" in refused.skipped[0].reason
    assert refused.chosen is not None
    assert refused.chosen.adapter is AdapterName.HTTP
    assert engine.launches == 0

    # The next origin is loopback, which every list allows: the rung is tried.
    await ladder.retrieve(request_for(LOOPBACK))
    assert engine.launches == 1


async def test_cf_28_an_unavailable_rung_falls_back_to_the_next_one() -> None:
    http = FakeAdapter(AdapterName.HTTP, RetrievalStatus.TIMEOUT)
    missing = FakeAdapter(
        AdapterName.PLAYWRIGHT, RetrievalStatus.SUCCESS, usable=False, reason="not installed"
    )
    camoufox = FakeAdapter(AdapterName.CAMOUFOX, RetrievalStatus.SUCCESS)
    outcome = await AdapterLadder([http, missing, camoufox]).retrieve(request_for("https://example.test"))

    assert [skip.adapter for skip in outcome.skipped] == [AdapterName.PLAYWRIGHT]
    assert outcome.chosen is not None
    assert outcome.chosen.adapter is AdapterName.CAMOUFOX
    assert outcome.stop_reason == StopReason.CONCLUSIVE


async def test_cf_28_a_redirect_may_not_carry_the_browser_off_the_list() -> None:
    """Checked before the guard resolves anything, so no DNS is needed here."""
    policy = RobotsOnlyPolicy()
    leash = _Leash(
        policy=policy,
        guard=SsrfGuard(resolver=lambda *_: pytest.fail("an unapproved hop must not be resolved")),
        builder=ExecutionBuilder(
            adapter=AdapterName.PLAYWRIGHT,
            adapter_version="test",
            profile="stub",
            requested_url="https://approved.example/robots.txt",
            started_at=datetime(2026, 12, 5, tzinfo=UTC),
            started=0.0,
        ),
        rate_limiter=None,
        allowed_hosts=frozenset({"approved.example"}),
        target="https://approved.example/robots.txt",
        max_redirects=5,
        timeout_ms=5000,
        user_agent="RobotsIntelTest/1.0 (+https://example.invalid/robots-intelligence-bot)",
    )
    with pytest.raises(OutOfScopeUrlError, match="browser allow-list"):
        await leash._approve_hop(
            hop=0,
            current="https://approved.example/robots.txt",
            location="https://elsewhere.example/robots.txt",
            status=301,
            pairs=(),
            elapsed_ms=1.0,
        )


def test_cf_28_the_list_is_configured_as_hosts_and_never_as_urls() -> None:
    settings = Settings.model_validate(
        {"retrieval": {"browser_allowed_hosts": [" A.Example. ", "b.example:8443"]}}
    )
    assert settings.retrieval.browser_allowed_hosts == ("a.example", "b.example:8443")
    assert settings.retrieval.browser_allow_list == frozenset({"a.example", "b.example:8443"})
    assert Settings().retrieval.browser_allow_list is None

    with pytest.raises(ValidationError, match="not a URL"):
        Settings.model_validate({"retrieval": {"browser_allowed_hosts": ["https://a.example"]}})


async def test_cf_28_the_container_gives_each_browser_rung_its_list(tmp_path: Path) -> None:
    def ladder_for(hosts: list[str], *, public: bool = True) -> dict[AdapterName, frozenset[str] | None]:
        settings = Settings.model_validate(
            {
                "database": {"url": f"sqlite+aiosqlite:///{(tmp_path / 'c.db').as_posix()}"},
                "retrieval": {
                    "enable_playwright": True,
                    "enable_camoufox": True,
                    "browser_allowed_hosts": hosts,
                    "camoufox_public_hosts": public,
                },
            }
        )
        container = build_container(settings)
        return {
            rung.name: rung.allowed_hosts
            for rung in container.retrieval_ladder().adapters
            if isinstance(rung, BrowserRetrievalAdapter)
        }

    assert ladder_for([]) == {AdapterName.PLAYWRIGHT: None, AdapterName.CAMOUFOX: None}
    assert ladder_for([], public=False) == {AdapterName.PLAYWRIGHT: None, AdapterName.CAMOUFOX: frozenset()}
    for public in (True, False):
        assert ladder_for(["a.example"], public=public) == {
            AdapterName.PLAYWRIGHT: frozenset({"a.example"}),
            AdapterName.CAMOUFOX: frozenset({"a.example"}),
        }


# --------------------------------------------------------------------------- #
# CF-27


async def test_cf_27_a_crash_mid_attempt_is_a_skip_not_a_connection_failure() -> None:
    engine = StubEngine()
    with pytest.raises(BrowserCrashedError, match="may have received the request"):
        await adapter(engine, None).fetch(request_for(LOOPBACK))


async def test_cf_27_the_ladder_does_not_escalate_on_our_own_crash_and_does_not_forget_the_rung() -> None:
    engine = StubEngine()
    camoufox = FakeAdapter(AdapterName.CAMOUFOX, RetrievalStatus.SUCCESS)
    ladder = AdapterLadder([adapter(engine, None), camoufox])

    first = await ladder.retrieve(request_for(LOOPBACK))
    assert [skip.adapter for skip in first.skipped] == [AdapterName.PLAYWRIGHT]
    assert "crashed" in first.skipped[0].reason
    assert all(attempt.status is not RetrievalStatus.CONNECTION_FAILURE for attempt in first.attempts)

    await ladder.retrieve(request_for(LOOPBACK))
    assert engine.launches == 2, "one crash does not retire the rung for the run"


# --------------------------------------------------------------------------- #
# CF-29


def test_cf_29_camoufox_will_not_run_on_any_host_by_accident() -> None:
    """Code that forgets the list is refused; any public host has to be asked for (ADR 0036)."""
    with pytest.raises(ConfigurationError, match="explicit host allow-list"):
        adapter(StubEngine(adapter=AdapterName.CAMOUFOX), None)


async def test_cf_29_camoufox_with_an_empty_list_serves_loopback_only() -> None:
    rung = adapter(StubEngine(adapter=AdapterName.CAMOUFOX), frozenset())
    with pytest.raises(HostNotAllowedError):
        await rung.fetch(request_for("https://example.test"))


def test_cf_29_camoufox_confined_to_loopback_warns_at_startup() -> None:
    settings = Settings.model_validate({"retrieval": {"camoufox_public_hosts": False}})
    assert any("enable_camoufox" in warning for warning in settings.startup_warnings())
    listed = Settings.model_validate(
        {"retrieval": {"camoufox_public_hosts": False, "browser_allowed_hosts": ["a.example"]}}
    )
    assert not any("enable_camoufox" in warning for warning in listed.startup_warnings())


BASE: dict[str, Any] = {
    "headless": True,
    "humanize": False,
    "os": "windows",
    "fingerprint": object(),
    "block_images": True,
    "enable_cache": False,
    "geoip": False,
    "i_know_what_im_doing": True,
}


LOCATION_ONLY = frozenset({"executable_path", "timeout"})
"""Options that say where the build is (ADR 0031) or how long it may take to start (ADR 0034),
never what identity it presents."""


def test_cf_29_the_fixed_options_pass() -> None:
    check_camoufox_options(BASE)
    assert set(BASE) | LOCATION_ONLY == ALLOWED_LAUNCH_OPTIONS


def test_cf_29_the_fixed_options_with_a_binary_path_pass() -> None:
    check_camoufox_options({**BASE, "executable_path": r"C:\camoufox\camoufox.exe"})


@pytest.mark.parametrize("option", sorted(FORBIDDEN_LAUNCH_OPTIONS))
def test_cf_29_each_forbidden_option_is_rejected_by_name(option: str) -> None:
    with pytest.raises(ConfigurationError, match=f"'{option}' is never used"):
        check_camoufox_options({**BASE, option: "anything"})


def test_cf_29_every_forbidden_option_carries_a_reason() -> None:
    assert all(reason.strip() for reason in FORBIDDEN_LAUNCH_OPTIONS.values())
    assert not (set(FORBIDDEN_LAUNCH_OPTIONS) & ALLOWED_LAUNCH_OPTIONS)


def test_cf_29_an_option_nobody_listed_is_refused_too() -> None:
    """An allow-list: a new Camoufox option is refused until someone decides."""
    with pytest.raises(ConfigurationError, match="'some_future_option' is not an option"):
        check_camoufox_options({**BASE, "some_future_option": True})


@pytest.mark.parametrize("option", ["humanize", "geoip"])
def test_cf_29_humanisation_and_location_lookup_must_stay_off(option: str) -> None:
    with pytest.raises(ConfigurationError, match=f"'{option}' must be False"):
        check_camoufox_options({**BASE, option: True})


def test_cf_29_an_unpinned_fingerprint_is_refused() -> None:
    options = {key: value for key, value in BASE.items() if key != "fingerprint"}
    with pytest.raises(ConfigurationError, match="must be pinned"):
        check_camoufox_options(options)


def test_cf_29_the_engines_own_options_pass_the_gate() -> None:
    """``launch_options`` calls the gate itself; this proves the real set passes."""
    pytest.importorskip("camoufox")
    options = CamoufoxEngine().launch_options()
    assert set(options) <= ALLOWED_LAUNCH_OPTIONS


# --------------------------------------------------------------------------- #
# retrieval.camoufox_executable (ADR 0031): where the build is, never who it is
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "path",
    [
        r"C:\Users\me\AppData\Local\camoufox\camoufox.exe",
        "/opt/camoufox/camoufox",
        r"D:\browsers\CAMOUFOX.EXE",
    ],
)
def test_an_absolute_camoufox_binary_path_is_accepted(path: str) -> None:
    settings = Settings(retrieval=RetrievalSettings(camoufox_executable=f"  {path} "))
    assert settings.retrieval.camoufox_executable == path


@pytest.mark.parametrize("blank", ["", "   "])
async def test_a_blank_camoufox_path_means_the_package_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, blank: str
) -> None:
    """Blank is the same as not set, all the way to the build that would be launched.

    Blank by the variable an operator would use, over a ``.env`` that names another build, so the
    answer cannot come from the machine the test runs on. Nothing is launched.
    """
    multiversion = pytest.importorskip("camoufox.multiversion", reason="the 'camoufox' extra is missing")
    variable = "ROBOTS_INTEL__RETRIEVAL__CAMOUFOX_EXECUTABLE"
    installed = tmp_path / "package" / "camoufox.exe"
    installed.parent.mkdir()
    installed.write_bytes(b"MZ")
    monkeypatch.setattr(multiversion, "get_active_path", lambda: installed.parent)
    env_file = tmp_path / ".env"
    env_file.write_text(f"{variable}={(tmp_path / 'other' / 'camoufox.exe').as_posix()}\n", encoding="utf-8")
    monkeypatch.setenv(variable, blank)

    settings = Settings(_env_file=env_file)  # type: ignore[call-arg]
    assert settings.retrieval.camoufox_executable is None

    _, camoufox = build_container(settings).browser_adapters()
    availability = await camoufox.availability()
    assert availability.browser_path == str(installed)
    assert Settings(retrieval=RetrievalSettings(camoufox_executable=blank)).retrieval == RetrievalSettings()


def test_a_project_env_file_does_not_reach_a_test(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """``tests/conftest.py`` ``only_the_settings_a_test_sets``, from a folder whose ``.env`` is wrong
    in every way: a path that would launch something else, and a key that would refuse to load."""
    (tmp_path / ".env").write_text(
        "ROBOTS_INTEL__RETRIEVAL__CAMOUFOX_EXECUTABLE=/elsewhere/camoufox\nROBOTS_INTEL__NO_SUCH_KEY=1\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    assert Settings() == Settings(_env_file=None)  # type: ignore[call-arg]
    assert Settings().retrieval == RetrievalSettings()


def test_the_launch_tests_get_this_machines_camoufox_from_any_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The path is the operator's, read from a named file and never from the working directory."""
    named = tmp_path / "project.env"
    named.write_text(
        "ROBOTS_INTEL__RETRIEVAL__CAMOUFOX_EXECUTABLE=/opt/camoufox/camoufox\n", encoding="utf-8"
    )
    before = configured_camoufox_executable()
    monkeypatch.chdir(tmp_path)
    found = operator_settings(named)
    assert found is not None
    assert found.retrieval.camoufox_executable == "/opt/camoufox/camoufox"
    assert configured_camoufox_executable() == before
    assert operator_settings(tmp_path / "absent.env") == Settings(environment="ci")


@pytest.mark.parametrize(
    ("path", "fragment"),
    [
        ("camoufox.exe", "absolute path"),
        (r"browsers\camoufox.exe", "absolute path"),
        (r"C:\Windows\System32\cmd.exe", "camoufox binary itself"),
        ("/usr/bin/firefox", "camoufox binary itself"),
    ],
)
def test_a_camoufox_path_that_is_not_an_absolute_camoufox_binary_is_refused(path: str, fragment: str) -> None:
    with pytest.raises(ValidationError, match=fragment):
        Settings(retrieval=RetrievalSettings(camoufox_executable=path))
