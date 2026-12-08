"""Stage 7a end to end: discovery from evidence, in a real run against the fixture server.

The fixture's ``discovery`` mode serves a robots.txt whose ``Host:`` line names
``localhost`` on the same port (confidence 0.5, analysed), whose ``Sitemap:``
names ``127.0.0.2`` (confidence 0.3, recorded only) and whose comment mentions
``/shop/robots.txt`` (a candidate, recorded, never fetched).
"""

from __future__ import annotations

from robots_intel.application.inputs import plan_origins
from robots_intel.application.use_cases.discover_hosts import DiscoveryOptions
from robots_intel.domain.status import DiscoverySource, DiscoveryStatus, ResourceKind, RunState
from robots_intel.infrastructure.reporting.json_report import build_report
from robots_intel.interfaces.composition import Container
from tests.fixtures.server import FixtureServer

ON = DiscoveryOptions(enabled=True)


async def test_discovery_is_off_by_default_and_adds_nothing(local_container: Container) -> None:
    with FixtureServer(root_mode="discovery") as server:
        result = await local_container.analyse_run()(
            plan_origins([server.origin]), local_container.analysis_options(), retain_analyses=True
        )
        assert server.log.paths == ("/robots.txt",)
    assert len(result.analyses) == 1
    assert result.discovery == {}
    async with local_container.unit_of_work() as uow:
        (origin_id,) = result.origin_ids.values()
        record = await uow.origins.get(origin_id)
        assert record is not None
        assert record.discovery_status is DiscoveryStatus.NOT_REQUESTED
        assert await uow.origins.list_discovered_hosts(origin_id) == ()


async def test_evidenced_hosts_are_recorded_and_the_confident_one_is_analysed(
    local_container: Container,
) -> None:
    with FixtureServer(root_mode="discovery") as server:
        result = await local_container.analyse_run()(
            plan_origins([server.origin]),
            local_container.analysis_options(),
            discovery=ON,
            retain_analyses=True,
        )
        paths = server.log.paths
        bait = server.log.bait_hits()
        port = server.port

    # Two robots.txt requests, one per origin; the sitemap and the candidate never.
    assert paths == ("/robots.txt", "/robots.txt")
    assert bait == ()

    keys = [(a.resource.origin.key, a.resource.kind) for a in result.analyses]
    assert keys == [
        (f"http://127.0.0.1:{port}", ResourceKind.AUTHORITATIVE),
        (f"http://localhost:{port}", ResourceKind.ADDITIONAL),
    ]
    first = result.discovery[f"http://127.0.0.1:{port}"]
    assert first.status is DiscoveryStatus.FOUND
    assert {(h.host, h.source) for h in first.hosts} == {
        ("localhost", DiscoverySource.HOST_DIRECTIVE),
        ("127.0.0.2", DiscoverySource.SITEMAP_DIRECTIVE),
    }
    assert first.plan.not_analysed == (
        (f"http://127.0.0.2:{port}", "confidence 0.30 is below 0.50: recorded only"),
    )
    assert [c.url for c in first.candidates] == [f"http://127.0.0.1:{port}/shop/robots.txt"]

    additional = result.discovery[f"http://localhost:{port}"]
    assert "one hop" in additional.note
    assert additional.hosts == ()


async def test_discovery_is_persisted_with_the_origin(local_container: Container) -> None:
    with FixtureServer(root_mode="discovery") as server:
        result = await local_container.analyse_run()(
            plan_origins([server.origin]),
            local_container.analysis_options(),
            discovery=ON,
            retain_analyses=True,
        )
        port = server.port

    input_id = result.origin_ids[f"http://127.0.0.1:{port}"]
    extra_id = result.origin_ids[f"http://localhost:{port}"]
    async with local_container.unit_of_work() as uow:
        record = await uow.origins.get(input_id)
        assert record is not None
        assert record.discovery_status is DiscoveryStatus.FOUND
        hosts = await uow.origins.list_discovered_hosts(input_id)
        assert {h.host for h in hosts} == {"localhost", "127.0.0.2"}
        assert all(h.evidence for h in hosts)
        resources = await uow.origins.list_resources(input_id)
        assert [r.kind for r in resources] == [
            ResourceKind.AUTHORITATIVE,
            ResourceKind.NON_STANDARD_CANDIDATE,
        ]

        extra = await uow.origins.get(extra_id)
        assert extra is not None
        assert extra.provenance.source == "discovery"
        assert "host_directive" in extra.provenance.original
        (extra_resource,) = await uow.origins.list_resources(extra_id)
        assert extra_resource.kind is ResourceKind.ADDITIONAL
        assert extra_resource.discovered_from is not None
        assert extra_resource.discovered_from.host == "localhost"


async def test_the_report_carries_discovery(local_container: Container) -> None:
    with FixtureServer(root_mode="discovery") as server:
        result = await local_container.analyse_run()(
            plan_origins([server.origin]),
            local_container.analysis_options(),
            discovery=ON,
            retain_analyses=True,
        )
    report = build_report(result, generated_at="2026-12-05T00:00:00+00:00")
    first, extra = report["origins"]
    assert first["discovery"]["status"] == "found"
    assert {h["source"] for h in first["discovery"]["hosts"]} == {"host_directive", "sitemap_directive"}
    assert first["discovery"]["candidates"][0]["kind"] == "non_standard_candidate"
    assert first["discovered_from"] is None
    assert extra["resource_kind"] == "additional"
    assert extra["discovered_from"]["host"] == "localhost"


async def test_a_failing_additional_origin_does_not_fail_the_run(local_container: Container) -> None:
    """The run's state is about the origins the operator asked for."""
    with FixtureServer() as server:
        result = await local_container.analyse_run()(
            plan_origins([server.origin]),
            local_container.analysis_options(),
            discovery=DiscoveryOptions(enabled=True, default_port_variant=True),
            retain_analyses=True,
        )
    assert [a.resource.kind for a in result.analyses] == [ResourceKind.AUTHORITATIVE, ResourceKind.ADDITIONAL]
    assert result.analyses[1].resource.origin.key == "http://127.0.0.1"
    assert result.state is RunState.COMPLETED
    assert len(result.inputs) == 1


async def test_an_origin_already_in_the_input_is_not_analysed_twice(local_container: Container) -> None:
    with FixtureServer(root_mode="discovery") as server:
        plan = plan_origins([server.origin, f"http://localhost:{server.port}"])
        result = await local_container.analyse_run()(
            plan, local_container.analysis_options(), discovery=ON, retain_analyses=True
        )
        assert server.log.paths == ("/robots.txt", "/robots.txt")
    assert all(a.resource.kind is ResourceKind.AUTHORITATIVE for a in result.analyses)


async def test_third_party_sources_are_not_asked_about_an_ip_origin(local_container: Container) -> None:
    """Stage 7b: the container's real CT and CC sources, switched on, against the loopback fixture.

    ``127.0.0.1`` is not a domain name, so neither source sends a request (the
    allow-list would refuse one anyway); each says why, and the run is unaffected.
    """
    sources_on = DiscoveryOptions(enabled=True, certificate_transparency=True, common_crawl_index=True)
    with FixtureServer(root_mode="discovery") as server:
        result = await local_container.analyse_run()(
            plan_origins([server.origin]),
            local_container.analysis_options(),
            discovery=sources_on,
            retain_analyses=True,
        )
        paths = server.log.paths
        port = server.port
    assert paths == ("/robots.txt", "/robots.txt")
    first = result.discovery[f"http://127.0.0.1:{port}"]
    assert first.status is DiscoveryStatus.FOUND
    assert [r.source for r in first.sources] == [
        DiscoverySource.CERTIFICATE_TRANSPARENCY,
        DiscoverySource.COMMON_CRAWL_INDEX,
    ]
    for report in first.sources:
        assert report.hosts == 0
        assert report.unavailable_reason == "127.0.0.1 is not a domain name, so this source was not asked"
    built = build_report(result, generated_at="2026-12-05T00:00:00+00:00")
    assert [s["source"] for s in built["origins"][0]["discovery"]["sources"]] == [
        "certificate_transparency",
        "common_crawl_index",
    ]
