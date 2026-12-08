"""A whole run, end to end, against the fixture server and a real database.

This is the Stage 5a slice: URL -> normalise -> origin -> HTTP adapter ->
validate -> parse -> match -> persist -> report. Every test asserts on three
things at once — the conclusion, what was stored, and what was requested —
because the slice is only proven if all three agree.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.use_cases.analyse_origin import (
    AnalysisOptions,
    interpret_execution,
)
from robots_intel.domain.status import (
    BotVerdict,
    ContentValidity,
    EffectivePolicyStatus,
    ResourceKind,
    RetrievalStatus,
    RunState,
)
from robots_intel.infrastructure.reporting.json_report import build_report
from robots_intel.interfaces.composition import Container
from tests.fixtures.server import FixtureServer

AGENTS = ("*", "Googlebot")
PROBES = ("/", "/admin", "/admin/public")


def server_in(mode: str | None = None, *, redirect_to: str | None = None) -> Iterator[FixtureServer]:
    with FixtureServer(root_mode=mode, root_redirect_to=redirect_to) as running:
        yield running


def options(container: Container) -> AnalysisOptions:
    return container.analysis_options(agents=AGENTS, probe_paths=PROBES)


# --------------------------------------------------------------------------- #
# The happy path, all the way through
# --------------------------------------------------------------------------- #


async def test_one_origin_is_analysed_end_to_end_with_exactly_one_request(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    """The Stage 5a gate, stated as one test."""
    plan = plan_origins([fixture_server.origin])
    result = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)

    assert fixture_server.log.paths == ("/robots.txt",)
    assert fixture_server.log.bait_hits() == ()

    assert result.state is RunState.COMPLETED
    assert len(result.analyses) == 1
    analysis = result.analyses[0]
    assert analysis.retrieval_status is RetrievalStatus.SUCCESS
    assert analysis.policy_status is EffectivePolicyStatus.RULES_APPLY
    assert analysis.content_validity is ContentValidity.VALID_ROBOTS
    assert analysis.readable is True


async def test_the_rules_are_parsed_and_matched_for_each_agent(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    """The fixture file disallows ``/admin`` and allows ``/admin/public``, so a
    correct longest-match with Allow winning ties is visible in the verdicts."""
    plan = plan_origins([fixture_server.origin])
    result = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
    analysis = result.analyses[0]

    assert analysis.parse is not None
    assert [agent.token for agent in analysis.agents] == list(AGENTS)
    for agent in analysis.agents:
        assert agent.verdict is BotVerdict.PARTIALLY_BLOCKED
        assert agent.blocked_paths == ("/admin",)
        assert agent.allowed_paths == ("/", "/admin/public")


async def test_a_sitemap_declaration_is_reported_and_never_requested(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    plan = plan_origins([fixture_server.origin])
    result = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
    parse = result.analyses[0].parse
    assert parse is not None
    assert [sitemap.url for sitemap in parse.sitemaps] == ["https://example.test/sitemap.xml"]
    assert "/sitemap.xml" not in fixture_server.log.paths


# --------------------------------------------------------------------------- #
# What was persisted
# --------------------------------------------------------------------------- #


async def test_the_run_the_origin_and_the_attempt_are_all_stored(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    plan = plan_origins([fixture_server.origin])
    result = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
    origin_id = result.origin_ids[plan.resources[0].origin.key]

    async with local_container.unit_of_work() as uow:
        run = await uow.runs.get(result.run_id)
        origin = await uow.origins.get(origin_id)
        attempts = await uow.attempts.list_for_origin(origin_id)

    assert run is not None
    assert run.state is RunState.COMPLETED
    assert run.origin_count == 1

    assert origin is not None
    assert origin.origin.key == plan.resources[0].origin.key
    assert origin.retrieval_status is RetrievalStatus.SUCCESS
    assert origin.policy_status is EffectivePolicyStatus.RULES_APPLY

    assert len(attempts) == 1
    assert attempts[0].execution.requested_url.endswith("/robots.txt")


async def test_the_raw_bytes_are_stored_content_addressed(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    plan = plan_origins([fixture_server.origin])
    result = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
    body = result.analyses[0].execution.body
    assert body is not None

    async with local_container.unit_of_work() as uow:
        stored = await uow.raw_documents.get(body.sha256)
    assert stored is not None
    assert stored.content == body.content


async def test_a_stored_attempt_can_be_reanalysed_without_refetching(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    """The whole point of immutable evidence.

    A new probe path is answered from what is already stored, and the request
    log shows the origin was not asked a second time.
    """
    plan = plan_origins([fixture_server.origin])
    result = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
    origin_id = result.origin_ids[plan.resources[0].origin.key]

    async with local_container.unit_of_work() as uow:
        attempts = await uow.attempts.list_for_origin(origin_id)

    reanalysed = interpret_execution(
        plan.resources[0],
        attempts[0].execution,
        local_container.analysis_options(agents=("*",), probe_paths=("/admin/public/page",)),
    )

    assert fixture_server.log.paths == ("/robots.txt",)
    assert reanalysed.agents[0].allowed_paths == ("/admin/public/page",)


async def test_the_parse_is_cached_by_raw_digest_and_parser_version(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    plan = plan_origins([fixture_server.origin])
    result = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
    analysis = result.analyses[0]
    assert analysis.parse is not None
    assert analysis.execution.body is not None

    async with local_container.unit_of_work() as uow:
        stored = await uow.analyses.get_parse_result(
            analysis.execution.body.sha256,
            analysis.parse.parser_version,
        )
    assert stored is not None
    assert len(stored.groups) == len(analysis.parse.groups)


async def test_rejected_inputs_are_stored_against_the_run(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    """A 500-row file that yields 480 results has to account for the other 20."""
    plan = plan_origins([fixture_server.origin, "not a url at all", "Domain"])
    result = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)

    async with local_container.unit_of_work() as uow:
        rejected = await uow.runs.list_rejected_inputs(result.run_id)

    assert {entry.provenance.original for entry in rejected} == {"not a url at all", "Domain"}
    assert {entry.code for entry in rejected} == {
        "url_normalization_failed",
        "input_looks_like_a_label",
    }
    assert fixture_server.log.paths == ("/robots.txt",)


async def test_the_resource_is_recorded_as_the_authoritative_one(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    plan = plan_origins([f"{fixture_server.origin}/products/42?page=3"])
    result = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
    origin_id = result.origin_ids[plan.resources[0].origin.key]

    async with local_container.unit_of_work() as uow:
        resources = await uow.origins.list_resources(origin_id)

    assert len(resources) == 1
    assert resources[0].kind is ResourceKind.AUTHORITATIVE
    assert resources[0].url == f"{fixture_server.origin}/robots.txt"
    assert fixture_server.log.paths == ("/robots.txt",)


# --------------------------------------------------------------------------- #
# Failure modes, through the whole slice
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("mode", "retrieval", "policy", "verdict"),
    [
        ("missing", RetrievalStatus.NOT_FOUND, EffectivePolicyStatus.FULL_ALLOW, BotVerdict.ALLOWED),
        (
            "error",
            RetrievalStatus.SERVER_ERROR,
            EffectivePolicyStatus.FULL_DISALLOW,
            BotVerdict.FULLY_BLOCKED,
        ),
        (
            "challenge",
            RetrievalStatus.CHALLENGE_DETECTED,
            EffectivePolicyStatus.UNKNOWN,
            BotVerdict.UNKNOWN,
        ),
        (
            "forbidden",
            RetrievalStatus.ACCESS_DENIED,
            EffectivePolicyStatus.UNKNOWN,
            BotVerdict.UNKNOWN,
        ),
        (
            "soft404",
            RetrievalStatus.INVALID_CONTENT,
            EffectivePolicyStatus.UNKNOWN,
            BotVerdict.UNKNOWN,
        ),
        (
            "ratelimited",
            RetrievalStatus.RATE_LIMITED,
            EffectivePolicyStatus.UNKNOWN,
            BotVerdict.UNKNOWN,
        ),
    ],
)
async def test_each_outcome_keeps_its_axes_separate(
    local_container: Container,
    mode: str,
    retrieval: RetrievalStatus,
    policy: EffectivePolicyStatus,
    verdict: BotVerdict,
) -> None:
    for server in server_in(mode):
        plan = plan_origins([server.origin])
        result = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
        analysis = result.analyses[0]

        assert analysis.retrieval_status is retrieval, mode
        assert analysis.policy_status is policy, mode
        assert {agent.verdict for agent in analysis.agents} == {verdict}, mode
        assert server.log.bait_hits() == (), mode


async def test_an_unreadable_origin_is_never_reported_as_permission_to_crawl(
    local_container: Container,
) -> None:
    """A challenge means the rules are unknown. The report must not round that
    up to a permissive file, which is the mistake with real consequences."""
    for server in server_in("challenge"):
        plan = plan_origins([server.origin])
        result = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
        analysis = result.analyses[0]

        assert analysis.readable is False
        assert analysis.parse is None
        assert analysis.policy_status is EffectivePolicyStatus.UNKNOWN
        assert all(agent.verdict is BotVerdict.UNKNOWN for agent in analysis.agents)

        report = build_report(result, generated_at="2026-12-05T00:00:00+00:00")
        assert report["origins"][0]["analysis"] is None
        assert report["run"]["state"] == "completed_with_failures"


async def test_a_404_means_the_rules_are_absent_not_that_they_were_read(
    local_container: Container,
) -> None:
    """``FULL_ALLOW`` with ``readable`` false: RFC 9309 section 2.3.1.3 says an
    absent file means unrestricted access, and that is still not the same as
    having read the origin's own rules."""
    for server in server_in("missing"):
        plan = plan_origins([server.origin])
        result = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
        analysis = result.analyses[0]
        assert analysis.policy_status is EffectivePolicyStatus.FULL_ALLOW
        assert analysis.readable is False
        assert result.state is RunState.COMPLETED_WITH_FAILURES


async def test_a_redirect_to_a_homepage_blocks_the_origin_and_fetches_nothing(
    local_container: Container,
) -> None:
    for server in server_in("redirect-homepage"):
        plan = plan_origins([server.origin])
        result = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)
        analysis = result.analyses[0]
        assert analysis.retrieval_status is RetrievalStatus.BLOCKED_BY_POLICY
        assert analysis.policy_status is EffectivePolicyStatus.UNKNOWN
        assert server.log.bait_hits() == ()


# --------------------------------------------------------------------------- #
# Several origins in one run
# --------------------------------------------------------------------------- #


async def test_a_run_of_several_origins_requests_one_robots_txt_from_each(
    local_container: Container,
) -> None:
    for first in server_in():
        for second in server_in("missing"):
            for third in server_in("challenge"):
                plan = plan_origins([first.origin, second.origin, third.origin])
                run = local_container.analyse_run()
                result = await run(plan, options(local_container), retain_analyses=True)

                assert len(result.analyses) == 3
                for server in (first, second, third):
                    assert server.log.paths == ("/robots.txt",)
                    assert server.log.bait_hits() == ()

                assert result.state is RunState.COMPLETED_WITH_FAILURES
                assert len(result.origin_ids) == 3


async def test_a_duplicate_origin_costs_one_request_not_two(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    """Deduplication is politeness, not just tidiness: it is somebody else's
    server that would answer the second request."""
    plan = plan_origins(
        [fixture_server.origin, f"{fixture_server.origin}/", f"{fixture_server.origin}/login"]
    )
    result = await local_container.analyse_run()(plan, options(local_container), retain_analyses=True)

    assert plan.origin_count == 1
    assert len(plan.duplicates) == 2
    assert len(result.analyses) == 1
    assert fixture_server.log.paths == ("/robots.txt",)
