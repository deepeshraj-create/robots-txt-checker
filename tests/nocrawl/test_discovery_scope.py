"""Discovery stays inside the scope rule (Stage 7a, ADR 0015).

Discovery is the feature most able to turn this system into a crawler: it reads
hosts out of documents and then requests things from them. So it is held to the
same proof as the adapters — the fixture server's own log — and to two more:
the evidence that named a host is never itself requested, and an additional
origin's evidence is never followed.
"""

from __future__ import annotations

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.use_cases.discover_hosts import DiscoveryOptions
from robots_intel.domain.status import ResourceKind
from robots_intel.interfaces.composition import Container
from tests.fixtures.server import FixtureServer

pytestmark = pytest.mark.nocrawl


async def test_discovery_requests_only_root_robots_txt_files(local_container: Container) -> None:
    with FixtureServer(root_mode="discovery") as server:
        result = await local_container.analyse_run()(
            plan_origins([server.origin]),
            local_container.analysis_options(),
            discovery=DiscoveryOptions(enabled=True, analyse_threshold=0.0),
            retain_analyses=True,
        )
        assert set(server.log.paths) == {"/robots.txt"}
        assert "/sitemap.xml" not in server.log.paths
        assert "/shop/robots.txt" not in server.log.paths
        assert server.log.bait_hits() == ()
    assert all(a.resource.url.endswith("/robots.txt") for a in result.analyses)
    assert all(a.resource.kind is not ResourceKind.NON_STANDARD_CANDIDATE for a in result.analyses)


async def test_discovery_is_one_hop(local_container: Container) -> None:
    """With the threshold at zero every evidenced host is analysed, and still
    nothing an additional origin names is followed."""
    with FixtureServer(root_mode="discovery") as server:
        result = await local_container.analyse_run()(
            plan_origins([server.origin]),
            local_container.analysis_options(),
            discovery=DiscoveryOptions(enabled=True, analyse_threshold=0.0),
            retain_analyses=True,
        )
    additional = [a for a in result.analyses if a.resource.kind is ResourceKind.ADDITIONAL]
    assert additional
    for analysis in additional:
        assert result.discovery[analysis.resource.origin.key].plan.planned == ()
    assert len(result.analyses) == 1 + len(additional)
