"""Benchmark network isolation (Stage 10 P1; benchmark plan §N; ADR 0026).

The benchmark may reach the fleet manifest's exact ``(address, port)`` pairs
and nothing else. These tests are the evidence for that, in three layers:

1. the guard on its own, against every class of address the plan lists;
2. the wiring: every request path of ``BenchmarkContainer`` gets that guard,
   and no code path in ``src/`` builds a plain guard somewhere else;
3. real runs against the fixture fleet, on the synchronous and the queued
   path, including redirect hops to loopback and to cloud metadata.

Production SSRF behaviour is not changed: the production guard still refuses
the fleet's own addresses, and the default setting stays off.
"""

from __future__ import annotations

import ast
import socket
from collections.abc import AsyncIterator, Iterator, Mapping
from pathlib import Path
from typing import Any

import httpx
import pytest

from benchmarks.fleet import Endpoint, EndpointSpec, Fleet, FleetManifest
from benchmarks.isolation import (
    NOT_IN_MANIFEST,
    BenchmarkConfigurationError,
    BenchmarkContainer,
    FixtureOnlyGuard,
    benchmark_settings,
    build_benchmark_container,
    check_benchmark_settings,
    check_input_origins,
)
from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.probe import ProbeRequest
from robots_intel.config import (
    DiagnosticsSettings,
    DiscoverySettings,
    HistorySettings,
    RetrievalSettings,
    Settings,
)
from robots_intel.domain.errors import SsrfBlockedError
from robots_intel.domain.status import RetrievalStatus, RunState
from robots_intel.infrastructure.network.probe import SocketNetworkProbe
from robots_intel.infrastructure.network.ssrf import SsrfGuard
from robots_intel.infrastructure.persistence.tables import Base
from robots_intel.interfaces.api.app import create_app

PORT = 50_001
LISTED = "127.0.1.5"
MANIFEST = FleetManifest((Endpoint(LISTED, PORT), Endpoint("127.0.1.6", PORT + 1)))
SRC = Path(__file__).resolve().parents[2] / "src" / "robots_intel"


def guard() -> FixtureOnlyGuard:
    return FixtureOnlyGuard(manifest=MANIFEST)


def refused(host: str, port: int | None = PORT) -> SsrfBlockedError:
    with pytest.raises(SsrfBlockedError) as caught:
        guard().resolve_and_check(host, port=port)
    return caught.value


# --------------------------------------------------------------------------- #
# 1. The guard on its own
# --------------------------------------------------------------------------- #


def test_a_manifest_pair_is_allowed_and_the_decision_recorded() -> None:
    g = guard()
    assert g.check_literal(LISTED, port=PORT) == (LISTED,)
    assert g.resolve_and_check(LISTED, port=PORT) == (LISTED,)
    assert [d.allowed for d in g.decisions] == [True, True]
    assert "benchmark fixture endpoint" in g.decisions[0].reason
    g.check_pinned(LISTED, [LISTED])  # approved, so no error


@pytest.mark.parametrize("port", [PORT + 1, PORT + 2, 80, 443, 8080, 1024, None])
def test_a_manifest_address_on_any_other_port_is_refused(port: int | None) -> None:
    error = refused(LISTED, port)
    assert NOT_IN_MANIFEST in error.reason


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.1.7", "127.255.255.254", "127.0.0.2"])
def test_loopback_addresses_not_in_the_manifest_are_refused(host: str) -> None:
    assert NOT_IN_MANIFEST in refused(host).reason


@pytest.mark.parametrize("host", ["10.0.0.1", "172.16.0.1", "192.168.1.1", "100.64.0.1"])
def test_private_and_cgnat_addresses_are_refused(host: str) -> None:
    refused(host)


@pytest.mark.parametrize(
    "host",
    [
        "169.254.169.254",
        "169.254.170.2",
        "100.100.100.200",
        "fd00:ec2::254",
        "0.0.0.0",  # noqa: S104 - a refusal test, nothing binds to it
        "255.255.255.255",
        "224.0.0.1",
        "240.0.0.1",
        "8.8.8.8",
    ],
)
def test_metadata_reserved_multicast_and_public_addresses_are_refused(host: str) -> None:
    refused(host)


@pytest.mark.parametrize(
    "host",
    [
        "::1",
        "fd00::1",
        "fe80::1",
        "::ffff:127.0.1.5",  # the mapped form of the listed address
        "::ffff:7f00:105",
        "[::ffff:127.0.1.5]",
        "2130706693",  # 127.0.1.5 as one integer
        "0x7f.0.1.5",
        "127.0.1.05",
        "127.1.5",
    ],
)
def test_ipv6_mapped_and_alternative_spellings_are_refused(host: str) -> None:
    refused(host)


@pytest.mark.parametrize("host", ["localhost", "fleet.test", "127.0.1.5.nip.io", "example.com"])
def test_hostnames_are_refused_without_resolving(host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_dns(*_args: object, **_kwargs: object) -> None:
        msg = "the benchmark guard must never resolve a name"
        raise AssertionError(msg)

    monkeypatch.setattr(socket, "getaddrinfo", no_dns)
    error = refused(host)
    assert "hostname" in error.reason or "not an IP literal" in error.reason


def test_check_pinned_refuses_an_address_the_guard_never_approved() -> None:
    g = guard()
    g.check_literal(LISTED, port=PORT)
    with pytest.raises(SsrfBlockedError):
        g.check_pinned(LISTED, ["127.0.1.6"])
    with pytest.raises(SsrfBlockedError):
        g.check_pinned(LISTED, ["127.0.0.1"])


def test_refusals_are_recorded_as_evidence() -> None:
    g = guard()
    with pytest.raises(SsrfBlockedError):
        g.check_literal("169.254.169.254", port=PORT)
    assert len(g.decisions) == 1
    assert g.decisions[0].allowed is False


def test_the_guard_takes_no_allow_private_and_no_resolver() -> None:
    with pytest.raises(BenchmarkConfigurationError):
        FixtureOnlyGuard(allow_private=True, manifest=MANIFEST)
    with pytest.raises(BenchmarkConfigurationError):
        FixtureOnlyGuard(resolver=lambda _host, _port: ["127.0.1.5"], manifest=MANIFEST)


def test_an_empty_manifest_allows_nothing() -> None:
    with pytest.raises(SsrfBlockedError):
        FixtureOnlyGuard().check_literal(LISTED, port=PORT)


@pytest.mark.parametrize(
    ("address", "port"),
    [
        ("10.0.0.1", 50_000),
        ("192.168.1.1", 50_000),
        ("169.254.169.254", 50_000),
        ("::1", 50_000),
        ("127.0.1.05", 50_000),
        ("localhost", 50_000),
        ("127.0.1.5", 80),
        ("127.0.1.5", 70_000),
    ],
)
def test_a_manifest_can_list_canonical_loopback_on_unprivileged_ports_only(address: str, port: int) -> None:
    with pytest.raises(ValueError, match="fleet"):
        FleetManifest((Endpoint(address, port),))


def test_a_manifest_refuses_duplicate_pairs() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        FleetManifest((Endpoint(LISTED, PORT), Endpoint(LISTED, PORT)))


def test_a_manifest_round_trips_through_its_file(tmp_path: Path) -> None:
    path = tmp_path / "m.json"
    MANIFEST.write(path)
    assert FleetManifest.read(path) == MANIFEST
    assert not (tmp_path / "m.json.partial").exists()


def test_input_origins_outside_the_manifest_are_refused_before_submission() -> None:
    assert check_input_origins(MANIFEST.origins, MANIFEST) == MANIFEST.origins
    for origin in (f"http://127.0.0.1:{PORT}", "https://example.com", f"http://{LISTED}:{PORT + 9}"):
        with pytest.raises(BenchmarkConfigurationError, match="not in the fleet manifest"):
            check_input_origins((*MANIFEST.origins, origin), MANIFEST)


# --------------------------------------------------------------------------- #
# Production is unchanged
# --------------------------------------------------------------------------- #


def test_production_defaults_keep_private_addresses_off() -> None:
    assert RetrievalSettings().allow_private_addresses is False


def test_the_production_guard_still_refuses_the_fleets_own_address() -> None:
    with pytest.raises(SsrfBlockedError):
        SsrfGuard().check_literal(LISTED, port=PORT)


# --------------------------------------------------------------------------- #
# Settings the benchmark refuses
# --------------------------------------------------------------------------- #


def _settings(tmp_path: Path, **groups: Any) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        **groups,
    )


@pytest.mark.parametrize(
    "groups",
    [
        {"retrieval": RetrievalSettings(allow_private_addresses=True)},
        {"discovery": DiscoverySettings(enabled=True)},
        {"discovery": DiscoverySettings(certificate_transparency=True)},
        {"discovery": DiscoverySettings(common_crawl_index=True)},
        {"history": HistorySettings(enabled=True)},
        {
            "diagnostics": DiagnosticsSettings(
                ip_intel_provider="http", ip_intel_url_template="https://ip.invalid/{ip}"
            )
        },
        {"environment": "production"},
    ],
)
def test_settings_that_could_reach_outside_the_fleet_are_refused(
    tmp_path: Path, groups: dict[str, Any]
) -> None:
    with pytest.raises(BenchmarkConfigurationError):
        check_benchmark_settings(_settings(tmp_path, **groups))


def test_the_environment_cannot_turn_private_addresses_or_history_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ROBOTS_INTEL__RETRIEVAL__ALLOW_PRIVATE_ADDRESSES", "true")
    monkeypatch.setenv("ROBOTS_INTEL__HISTORY__ENABLED", "true")
    try:
        settings = benchmark_settings(database_url="sqlite+aiosqlite:///:memory:", export_dir=str(tmp_path))
    except BenchmarkConfigurationError:
        return  # refused outright: also acceptable
    assert settings.retrieval.allow_private_addresses is False
    assert settings.history.enabled is False


# --------------------------------------------------------------------------- #
# 2. Wiring
# --------------------------------------------------------------------------- #


def _container(tmp_path: Path, manifest: FleetManifest = MANIFEST, **retrieval: Any) -> BenchmarkContainer:
    settings = benchmark_settings(
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'bench.db').as_posix()}",
        export_dir=str(tmp_path / "exports"),
        retrieval=RetrievalSettings(**retrieval),
    )
    return build_benchmark_container(settings, manifest)


@pytest.mark.anyio
async def test_every_request_path_of_the_benchmark_container_gets_the_fixture_guard(tmp_path: Path) -> None:
    container = _container(tmp_path, enable_curl_cffi=True, enable_playwright=True, enable_camoufox=True)
    try:
        assert isinstance(container.ssrf, FixtureOnlyGuard)
        assert isinstance(container.ssrf_guard(), FixtureOnlyGuard)
        assert isinstance(container.network_probe().guard, FixtureOnlyGuard)
        ladder = container.retrieval_ladder()
        assert len(ladder.adapters) == 4
        for adapter in ladder.adapters:
            factory = adapter.ssrf_factory  # type: ignore[attr-defined]
            assert isinstance(factory(), FixtureOnlyGuard), adapter.name
        spare = await container.all_adapters()
        try:
            for adapter in spare:
                assert isinstance(adapter.ssrf_factory(), FixtureOnlyGuard), adapter.name  # type: ignore[attr-defined]
        finally:
            for adapter in spare:
                await adapter.aclose()
        assert container.settings.retrieval.allow_private_addresses is False
    finally:
        await container.aclose()


def test_an_empty_manifest_is_refused_by_the_container(tmp_path: Path) -> None:
    with pytest.raises(BenchmarkConfigurationError, match="empty"):
        _container(tmp_path, manifest=FleetManifest())


def _guard_constructions() -> set[tuple[str, str]]:
    """Every place in ``src/`` that calls ``SsrfGuard(...)``, as (file, enclosing function)."""
    found: set[tuple[str, str]] = set()
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            for node in ast.walk(function):
                if isinstance(node, ast.Call):
                    name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                    if name == "SsrfGuard":
                        found.add((path.relative_to(SRC).as_posix(), function.name))
    return found


def test_no_code_path_builds_a_plain_ssrf_guard_outside_the_containers_factory() -> None:
    """Fails if a new request path constructs its own guard.

    ``BenchmarkContainer`` overrides ``Container.ssrf_guard()``. That reaches every
    request path only while every guard comes from that method; a guard built
    anywhere else would be a production guard the benchmark cannot replace. If
    this fails, the benchmark phase stops and making that path injectable is
    proposed as a separate production change (approval A12).
    """
    assert _guard_constructions() == {
        ("interfaces/composition.py", "ssrf_guard"),
        ("interfaces/composition.py", "build_container"),
    }


def test_every_ssrf_factory_in_the_composition_root_is_the_overridable_method() -> None:
    tree = ast.parse((SRC / "interfaces" / "composition.py").read_text(encoding="utf-8"))
    factories = [
        kw.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for kw in node.keywords
        if kw.arg == "ssrf_factory"
    ]
    assert factories, "no ssrf_factory found: the wiring has changed, re-check the isolation"
    for value in factories:
        assert isinstance(value, ast.Attribute)
        assert value.attr == "ssrf_guard"
        assert isinstance(value.value, ast.Name)
        assert value.value.id == "self"


# --------------------------------------------------------------------------- #
# 3. Real runs against the fleet
# --------------------------------------------------------------------------- #

SPECS = (
    EndpointSpec("valid"),
    EndpointSpec("redirect_private"),
    EndpointSpec("redirect_metadata"),
    EndpointSpec("redirect", redirect_to=0),
)


@pytest.fixture
def fleet() -> Iterator[Fleet]:
    with Fleet(SPECS) as running:
        yield running


@pytest.fixture
async def fleet_container(tmp_path: Path, fleet: Fleet) -> AsyncIterator[BenchmarkContainer]:
    container = _container(tmp_path, manifest=fleet.manifest, requests_per_second_per_host=10.0)
    async with container.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield container
    finally:
        await container.aclose()


def _check_fleet_log(fleet: Fleet) -> None:
    requests = fleet.requests
    assert requests, "the fleet saw no request"
    assert {(r.method, r.path) for r in requests} == {("GET", "/robots.txt")}
    assert all(fleet.manifest.allows(r.address, r.port) for r in requests)
    origins = fleet.manifest.endpoints
    # Each member once, and member 0 once more: the redirect member's allowed hop.
    by_member = [sum(1 for r in requests if (r.address, r.port) == (e.address, e.port)) for e in origins]
    assert by_member == [2, 1, 1, 1]


def _member(fleet: Fleet, text: str) -> str:
    """The manifest origin an origin string or key refers to."""
    matches = [e.origin for e in fleet.manifest.endpoints if f"{e.address}:{e.port}" in text]
    assert len(matches) == 1, text
    return matches[0]


def _check_outcomes(statuses: Mapping[str, str], fleet: Fleet) -> None:
    valid, private, metadata, redirect = (e.origin for e in fleet.manifest.endpoints)
    assert statuses == {
        valid: RetrievalStatus.SUCCESS,
        private: RetrievalStatus.BLOCKED_BY_POLICY,
        metadata: RetrievalStatus.BLOCKED_BY_POLICY,
        redirect: RetrievalStatus.REDIRECTED_SUCCESS,
    }


@pytest.mark.anyio
async def test_the_synchronous_path_reaches_only_manifest_pairs(
    fleet: Fleet, fleet_container: BenchmarkContainer
) -> None:
    result = await fleet_container.analyse_run()(
        plan_origins(fleet.manifest.origins, source="test"),
        fleet_container.analysis_options(),
        retain_analyses=True,
    )
    # Two origins were refused by our own guard, so the run records failures.
    assert result.state == RunState.COMPLETED_WITH_FAILURES
    statuses = {_member(fleet, a.resource.origin.key): a.retrieval_status for a in result.analyses}
    _check_outcomes(statuses, fleet)
    for analysis in result.analyses:
        if analysis.retrieval_status == RetrievalStatus.BLOCKED_BY_POLICY:
            # Refused by the benchmark guard at the redirect hop: not by the origin.
            assert analysis.execution.error_class == "SsrfBlockedError"
            assert NOT_IN_MANIFEST in (analysis.execution.error_detail or "")
            assert len(analysis.execution.redirect_chain) >= 1
    _check_fleet_log(fleet)


@pytest.mark.anyio
async def test_the_queued_path_through_the_api_reaches_only_manifest_pairs(
    fleet: Fleet, fleet_container: BenchmarkContainer
) -> None:
    app = create_app(container=fleet_container)
    app.state.container = fleet_container  # ASGITransport runs no lifespan; the worker is drained below
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as api:
        response = await api.post("/api/v1/runs", json={"urls": list(fleet.manifest.origins)})
        assert response.status_code == 202, response.text
        run_id = response.json()["run_id"]
        worker = fleet_container.job_worker(owner="benchmark-test")
        while await worker.run_once():
            pass
        run = (await api.get(f"/api/v1/runs/{run_id}")).json()
        assert run["state"] == RunState.COMPLETED_WITH_FAILURES
        assert (run["completed_count"], run["failed_count"]) == (2, 2)
        items = (await api.get(f"/api/v1/runs/{run_id}/origins")).json()["items"]
        statuses = {_member(fleet, item["origin"]): item["retrieval_status"] for item in items}
        _check_outcomes(statuses, fleet)
        for item in items:
            if item["retrieval_status"] == RetrievalStatus.BLOCKED_BY_POLICY:
                attempts = (await api.get(f"/api/v1/origins/{item['origin_id']}/attempts")).json()
                assert [a["error_class"] for a in attempts] == ["SsrfBlockedError"]
    _check_fleet_log(fleet)


@pytest.mark.anyio
async def test_the_probe_reaches_a_manifest_pair_and_nothing_else(fleet: Fleet, tmp_path: Path) -> None:
    container = _container(tmp_path, manifest=fleet.manifest)
    try:
        probe = container.network_probe()
        assert isinstance(probe, SocketNetworkProbe)
        member = fleet.manifest.endpoints[0]
        reached = await probe.probe(ProbeRequest(host=member.address, port=member.port, use_tls=False))
        assert reached.tcp is not None
        assert reached.tcp.connected
        for host, port in (("127.0.0.1", 9), ("169.254.169.254", 80), (member.address, member.port + 7)):
            blocked = await probe.probe(ProbeRequest(host=host, port=port, use_tls=False))
            assert blocked.tcp is None
            assert "blocked by our own policy" in (blocked.dns.error or "")
    finally:
        await container.aclose()
    assert fleet.requests == ()  # the probe sends no application data
