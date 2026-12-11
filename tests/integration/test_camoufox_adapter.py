"""Camoufox: the fenced parts asserted, and the rest honestly skipped.

Camoufox does not start on the development host. The cause is in the Camoufox
build — a side-by-side activation context that names a ``mozglue`` assembly
Windows will not resolve — and it is identical on all three builds installed
here, so it is not a bad download. See ``src/.../camoufox.py`` for the exact
evidence and ``docs/LIMITATIONS.md`` for the standing entry.

That splits this file in two, deliberately:

* the tests that do not need a browser run **always**, and they are the ones
  that guard the ethics: humanisation off, the fingerprint pinned, geolocation
  lookup off, the fixed profile recorded. Those claims must not be allowed to
  go unchecked just because the browser is broken here;
* the tests that need a launch are marked ``camoufox``, are deselected by
  default, and **skip with the launch error printed** when the browser will not
  start. They never pass by default, and they never pretend.
"""

from __future__ import annotations

import builtins
import random
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.retrieval import AdapterAvailability, RobotsFetchRequest
from robots_intel.domain.errors import AdapterUnavailableError
from robots_intel.domain.status import AdapterName, ContentValidity, RetrievalStatus
from robots_intel.infrastructure.retrieval.browser import BrowserRetrievalAdapter
from robots_intel.infrastructure.retrieval.camoufox import (
    FIXED_FINGERPRINT_SEED,
    FIXED_OS,
    CamoufoxEngine,
    camoufox_availability,
    fixed_fingerprint,
)
from robots_intel.interfaces.composition import Container, build_container
from tests.conftest import configured_camoufox_executable
from tests.fixtures.server import FixtureServer

if TYPE_CHECKING:
    from pathlib import Path

    from playwright.async_api import Browser

    from robots_intel.config import Settings

pytest.importorskip("camoufox", reason="the 'camoufox' extra is not installed")

TEST_UA = "RobotsIntelTest/1.0 (+https://example.invalid/robots-intelligence-bot)"


def fetch_request(origin: str) -> RobotsFetchRequest:
    resource = plan_origins([origin]).resources[0]
    return RobotsFetchRequest(
        resource=resource,
        user_agent=TEST_UA,
        timeout_seconds=30.0,
        max_bytes=512 * 1024,
        max_redirects=5,
        correlation_id="corr_camoufox",
    )


def server_in(mode: str | None = None, *, redirect_to: str | None = None) -> Iterator[FixtureServer]:
    with FixtureServer(root_mode=mode, root_redirect_to=redirect_to) as running:
        yield running


# --------------------------------------------------------------------------- #
# No browser needed: the fence itself
# --------------------------------------------------------------------------- #


def test_humanisation_is_off() -> None:
    """Simulated human mouse movement exists to defeat behavioural detection.

    That is circumvention by definition, so it is not merely left at its
    default — it is passed as false, and asserted here.
    """
    assert CamoufoxEngine().launch_options()["humanize"] is False


def test_the_geolocation_lookup_is_off() -> None:
    """``geoip`` sends the host's address to a lookup, and shapes the identity
    from the answer. Nothing here needs a plausible location."""
    assert CamoufoxEngine().launch_options()["geoip"] is False


def test_the_fingerprint_is_pinned_rather_than_generated_per_launch() -> None:
    options = CamoufoxEngine().launch_options()
    assert options["fingerprint"], "a launch with no pinned fingerprint rotates the identity"
    assert options["os"] == FIXED_OS


def test_the_same_seed_gives_the_same_identity_every_time() -> None:
    """The measurement behind the claim, kept as a test.

    Camoufox's default is rotation: ``identity_salt()`` returns random bits
    when nothing is pinned. This is what makes "one fixed profile" true rather
    than aspirational, so it is asserted on the generated identity and not only
    on the options dictionary.
    """
    first = fixed_fingerprint()
    second = fixed_fingerprint()
    assert first == second


def test_deriving_the_identity_leaves_the_random_state_alone() -> None:
    """A seeded global RNG left behind would make unrelated code reproducible
    by accident, which is its own kind of bug."""
    random.seed(1234)
    before = random.random()  # noqa: S311 - a draw from the global RNG is the subject here
    random.seed(1234)
    fixed_fingerprint()
    assert random.random() == before  # noqa: S311 - same


def test_no_executable_path_is_passed_unless_one_is_configured() -> None:
    assert "executable_path" not in CamoufoxEngine().launch_options()


def test_a_configured_executable_changes_where_not_who() -> None:
    """ADR 0031: the path is the only difference; the identity stays pinned."""
    default = CamoufoxEngine().launch_options()
    located = CamoufoxEngine(executable=r"D:\browsers\camoufox.exe").launch_options()
    assert located.pop("executable_path") == r"D:\browsers\camoufox.exe"
    assert located == default


def test_availability_reads_a_configured_build_without_launching_it(tmp_path: Path) -> None:
    binary = tmp_path / "camoufox.exe"
    binary.write_bytes(b"not launched")
    (tmp_path / "version.json").write_text('{"version": "158.0.1", "build": "beta.41"}', encoding="utf-8")

    availability = camoufox_availability(executable=str(binary))

    assert availability.browser_present is True
    assert availability.browser_path == str(binary)
    assert availability.version == "158.0.1-beta.41"
    assert availability.reason is None


def test_availability_of_a_configured_build_without_its_version_file(tmp_path: Path) -> None:
    binary = tmp_path / "camoufox.exe"
    binary.write_bytes(b"not launched")
    availability = camoufox_availability(executable=str(binary))
    assert availability.browser_present is True
    assert availability.version is None


def test_a_configured_path_that_is_not_on_disk_is_reported_not_launched(tmp_path: Path) -> None:
    availability = camoufox_availability(executable=str(tmp_path / "camoufox.exe"))
    assert availability.browser_present is False
    assert availability.reason is not None
    assert "not on disk" in availability.reason


async def test_the_container_passes_the_configured_executable(local_settings: Settings) -> None:
    retrieval = local_settings.retrieval.model_copy(
        update={"enable_camoufox": True, "camoufox_executable": r"C:\x\camoufox.exe"}
    )
    container = build_container(local_settings.model_copy(update={"retrieval": retrieval}))
    try:
        engines = [getattr(a, "engine", None) for a in await container.all_adapters()]
    finally:
        await container.aclose()
    camoufox = [e for e in engines if isinstance(e, CamoufoxEngine)]
    assert [e.executable for e in camoufox] == [r"C:\x\camoufox.exe"]


def test_the_profile_names_the_seed_so_the_identity_is_traceable() -> None:
    """A dependency upgrade can change what a seed produces. Recording the seed
    makes the identity traceable to a commit and a lockfile."""
    profile = CamoufoxEngine().profile
    assert str(FIXED_FINGERPRINT_SEED) in profile
    assert FIXED_OS in profile


def test_the_adapter_reports_camoufox_as_its_name() -> None:
    adapter = BrowserRetrievalAdapter(
        policy_factory=lambda: pytest.fail("the name needs no policy"),
        ssrf_factory=lambda: pytest.fail("the name needs no guard"),
        clock=pytest.fail,  # type: ignore[arg-type]
        engine=CamoufoxEngine(),
        allowed_hosts=frozenset(),  # loopback only, the Camoufox default (CF-29)
    )
    assert adapter.name is AdapterName.CAMOUFOX
    assert adapter.profile.startswith("camoufox-")


async def test_availability_finds_the_build_without_launching_it() -> None:
    """Which is exactly why ``availability()`` is not enough on this host: it
    reports a build that is installed and cannot start."""
    availability = await CamoufoxEngine().availability()
    assert availability.installed is True
    assert availability.adapter is AdapterName.CAMOUFOX
    if availability.browser_present:
        assert availability.browser_path is not None
    else:
        assert availability.reason is not None


def test_availability_names_the_extra_when_camoufox_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_import = builtins.__import__

    def refuse(name: str, *args: object, **kwargs: object) -> object:
        if name.startswith("camoufox"):
            msg = "No module named 'camoufox'"
            raise ImportError(msg)
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", refuse)

    availability = camoufox_availability()
    assert availability.installed is False
    assert availability.usable is False
    assert availability.install_hint is not None
    assert "camoufox fetch" in availability.install_hint


# --------------------------------------------------------------------------- #
# A browser that will not start, asserted without a browser
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class UnlaunchableEngine:
    """An engine whose launch raises, which is Camoufox here.

    A stub rather than the real thing, so this runs everywhere — including on a
    host where Camoufox *does* start, which is exactly where the behaviour
    would otherwise go unasserted.
    """

    adapter: AdapterName = AdapterName.CAMOUFOX
    launches: int = 0

    @property
    def profile(self) -> str:
        return "camoufox-stub"

    async def availability(self) -> AdapterAvailability:
        return AdapterAvailability(adapter=self.adapter, installed=True, browser_present=True)

    async def launch(self) -> Browser:
        self.launches += 1
        message = "Error: BrowserType.launch: spawn UNKNOWN"
        raise RuntimeError(message)

    async def aclose(self) -> None:
        return


async def test_a_browser_that_will_not_start_is_an_unusable_adapter(
    local_container: Container,
) -> None:
    """Not a retrieval failure. The origin was never contacted.

    The first version of this adapter let the launch error fall into the broad
    transport handler, and the ladder reported Camoufox as
    ``connection_failure`` — a claim the fixture server's empty request log
    contradicted. Raising ``AdapterUnavailableError`` is what makes the ladder
    record a skipped rung instead.
    """
    engine = UnlaunchableEngine()
    adapter = BrowserRetrievalAdapter(
        policy_factory=local_container.retrieval_policy,
        ssrf_factory=local_container.ssrf_guard,
        clock=local_container.clock,
        rate_limiter=local_container.rate_limiter,
        engine=engine,
        allowed_hosts=frozenset(),  # loopback only, the Camoufox default (CF-29)
    )

    for server in server_in():
        with pytest.raises(AdapterUnavailableError) as raised:
            await adapter.fetch(fetch_request(server.origin))

        assert "spawn UNKNOWN" in raised.value.reason
        assert server.log.paths == (), "the origin was contacted after all"
        assert engine.launches == 1


# --------------------------------------------------------------------------- #
# A launch needed: skipped, with the reason printed
# --------------------------------------------------------------------------- #


@pytest.fixture
async def adapter(local_container: Container) -> AsyncIterator[BrowserRetrievalAdapter]:
    """Launches Camoufox, or skips with the error the launch produced.

    ``pytest.skip`` with the real message rather than a quiet xfail: a browser
    that will not start is a fact about this host, and the fact is worth
    reading in the test output.
    """
    built = BrowserRetrievalAdapter(
        policy_factory=local_container.retrieval_policy,
        ssrf_factory=local_container.ssrf_guard,
        clock=local_container.clock,
        rate_limiter=local_container.rate_limiter,
        engine=CamoufoxEngine(executable=configured_camoufox_executable()),
        allowed_hosts=frozenset(),  # loopback only, the Camoufox default (CF-29)
    )
    health = await built.health()
    if not health.healthy:
        await built.aclose()
        pytest.skip(f"Camoufox will not launch on this host: {health.detail}")
    try:
        yield built
    finally:
        await built.aclose()


@pytest.mark.camoufox
async def test_the_browser_requests_the_robots_txt_and_nothing_else(
    adapter: BrowserRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    execution = await adapter.fetch(fetch_request(fixture_server.origin))

    assert execution.status is RetrievalStatus.SUCCESS
    assert execution.adapter is AdapterName.CAMOUFOX
    assert execution.profile.startswith("camoufox-")
    assert fixture_server.log.paths == ("/robots.txt",)
    assert fixture_server.log.bait_hits() == ()


@pytest.mark.camoufox
async def test_the_user_agent_on_the_wire_is_ours_not_the_generated_identitys(
    adapter: BrowserRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    """The point of the whole fence: Camoufox assembles an identity, and it
    does not get to speak for us on the wire."""
    await adapter.fetch(fetch_request(fixture_server.origin))

    sent = fixture_server.log.entries[0].headers
    assert sent["user-agent"] == TEST_UA
    assert "Firefox/" not in sent["user-agent"]


@pytest.mark.camoufox
async def test_every_redirect_hop_carries_our_user_agent_not_camoufoxs(
    adapter: BrowserRetrievalAdapter,
) -> None:
    """Open issue 35: the first real launch sent ``... Firefox/158.0`` here. Every hop, not
    only the first, goes out with our header."""
    for target in server_in():
        for source in server_in(redirect_to=f"{target.origin}/robots.txt"):
            execution = await adapter.fetch(fetch_request(source.origin))

            assert execution.status is RetrievalStatus.REDIRECTED_SUCCESS
            sent = [entry.headers["user-agent"] for entry in (*source.log.entries, *target.log.entries)]
            assert sent == [TEST_UA, TEST_UA]


@pytest.mark.camoufox
async def test_the_content_is_validated_as_a_robots_txt(
    adapter: BrowserRetrievalAdapter, fixture_server: FixtureServer
) -> None:
    execution = await adapter.fetch(fetch_request(fixture_server.origin))
    assert execution.validation is not None
    assert execution.validation.validity is ContentValidity.VALID_ROBOTS


@pytest.mark.camoufox
async def test_a_challenge_is_classified_and_not_waited_out(
    adapter: BrowserRetrievalAdapter,
) -> None:
    for server in server_in("challenge"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.CHALLENGE_DETECTED
        assert server.log.paths == ("/robots.txt",)


@pytest.mark.camoufox
async def test_a_redirect_to_a_homepage_is_refused_and_the_homepage_is_not_fetched(
    adapter: BrowserRetrievalAdapter,
) -> None:
    """The same hop loop as the Chromium engine, because it is the same code."""
    for server in server_in("redirect-homepage"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.status is RetrievalStatus.BLOCKED_BY_POLICY
        assert server.log.paths == ("/robots.txt",)
        assert server.log.bait_hits() == ()


@pytest.mark.camoufox
async def test_what_the_page_would_have_fetched_is_recorded(
    adapter: BrowserRetrievalAdapter,
) -> None:
    for server in server_in("soft404"):
        execution = await adapter.fetch(fetch_request(server.origin))
        assert execution.aborted_requests
        assert server.log.bait_hits() == ()


@pytest.mark.camoufox
async def test_health_reports_a_launch(adapter: BrowserRetrievalAdapter) -> None:
    health = await adapter.health()
    assert health.healthy is True
    assert health.detail is not None
    assert "launched" in health.detail
