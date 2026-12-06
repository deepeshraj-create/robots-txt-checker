"""Stage 9a: the analysis projection tables (ADR 0021).

What a run stores for querying must agree with the analysis it came from, must
be replaced rather than patched, must be absent when there was nothing to parse,
and must answer the cross-origin question the tables exist for.
"""

from __future__ import annotations

from collections.abc import Iterator

from robots_intel.application.analysis_projection import project_analysis
from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.repositories import AnalysisProjection, FindingRecord, RuleRecord
from robots_intel.application.use_cases.analyse_origin import AnalysisOptions
from robots_intel.domain.status import BotVerdict
from robots_intel.interfaces.composition import Container
from tests.fixtures.server import FixtureServer

AGENTS = ("*", "Googlebot")
PROBES = ("/", "/admin", "/admin/public")


def server_in(mode: str | None = None) -> Iterator[FixtureServer]:
    with FixtureServer(root_mode=mode) as running:
        yield running


def options(container: Container) -> AnalysisOptions:
    return container.analysis_options(agents=AGENTS, probe_paths=PROBES)


async def test_a_run_stores_a_projection_that_agrees_with_its_analysis(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    result = await local_container.analyse_run()(
        plan_origins([fixture_server.origin]), options(local_container)
    )
    analysis = result.analyses[0]
    origin_id = result.origin_ids[analysis.resource.origin.key]

    async with local_container.unit_of_work() as uow:
        stored = await uow.analyses.get_origin_projection(origin_id)

    assert stored is not None
    assert analysis.parse is not None
    assert analysis.rules is not None
    assert stored.profile == str(options(local_container).profile)
    assert [group.group_index for group in stored.groups] == [group.index for group in analysis.parse.groups]
    assert [rule.line for rule in stored.rules] == sorted({a.rule.line for a in analysis.rules.analyses})
    assert {bot.token for bot in stored.bots} == {policy.bot.token for policy in analysis.bots}
    assert len(stored.findings) == len(analysis.warnings)
    # Exactly what the pure mapping produced: nothing lost or added by the round trip.
    assert stored == project_analysis(analysis, profile=stored.profile)
    # Open issue 31 travels with every verdict.
    by_token = {policy.bot.token: policy.bot.verified for policy in analysis.bots}
    assert all(bot.catalogue_verified is by_token[bot.token] for bot in stored.bots)
    # Storing it fetched nothing.
    assert fixture_server.log.paths == ("/robots.txt",)


async def test_the_cross_origin_question_is_answered_from_the_tables(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    result = await local_container.analyse_run()(
        plan_origins([fixture_server.origin]), options(local_container)
    )
    analysis = result.analyses[0]
    origin_id = result.origin_ids[analysis.resource.origin.key]
    policy = analysis.bots[0]
    other = next(verdict for verdict in BotVerdict if verdict is not policy.verdict)

    async with local_container.unit_of_work() as uow:
        found = await uow.analyses.origins_with_bot_verdict(
            result.run_id, policy.bot.token, str(policy.verdict)
        )
        not_found = await uow.analyses.origins_with_bot_verdict(result.run_id, policy.bot.token, str(other))
        other_run = await uow.analyses.origins_with_bot_verdict(
            "run-none", policy.bot.token, str(policy.verdict)
        )

    assert found == (origin_id,)
    assert not_found == ()
    assert other_run == ()


async def test_an_unreadable_robots_txt_stores_no_projection(local_container: Container) -> None:
    """A 404 has no groups or rules; an empty projection would read as "a file with no rules"."""
    for server in server_in("missing"):
        result = await local_container.analyse_run()(plan_origins([server.origin]), options(local_container))
        analysis = result.analyses[0]
        origin_id = result.origin_ids[analysis.resource.origin.key]
        async with local_container.unit_of_work() as uow:
            assert await uow.analyses.get_origin_projection(origin_id) is None
        assert project_analysis(analysis, profile="rfc9309") is None


def _rule(line: int) -> RuleRecord:
    return RuleRecord(
        line=line,
        allow=False,
        pattern="/x",
        normalized_pattern="/x",
        pattern_kind="prefix",
        specificity=2,
        applies_to=("*",),
        meaning="m",
        matching="every path that starts with '/x'",
        beaten_by_line=None,
        shadowed=False,
        redundant=False,
        unreachable=False,
        conflicts_with_lines=(),
        explanation="",
    )


async def test_a_projection_is_replaced_whole_never_patched(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    """A reanalysis must not leave a rule from the old analysis behind."""
    result = await local_container.analyse_run()(
        plan_origins([fixture_server.origin]), options(local_container)
    )
    origin_id = next(iter(result.origin_ids.values()))
    old = AnalysisProjection(
        profile="rfc9309",
        rules=(_rule(2), _rule(3), _rule(4)),
        findings=(FindingRecord(code="old", severity="info", message="old"),),
    )
    new = AnalysisProjection(profile="google", rules=(_rule(7),))

    async with local_container.unit_of_work() as uow:
        await uow.analyses.put_origin_projection(origin_id, old)
        await uow.commit()
    async with local_container.unit_of_work() as uow:
        await uow.analyses.put_origin_projection(origin_id, new)
        await uow.commit()
    async with local_container.unit_of_work() as uow:
        stored = await uow.analyses.get_origin_projection(origin_id)

    assert stored == new


async def test_an_empty_projection_reads_back_as_none(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    result = await local_container.analyse_run()(
        plan_origins([fixture_server.origin]), options(local_container)
    )
    origin_id = next(iter(result.origin_ids.values()))
    async with local_container.unit_of_work() as uow:
        await uow.analyses.put_origin_projection(origin_id, AnalysisProjection(profile="rfc9309"))
        await uow.commit()
    async with local_container.unit_of_work() as uow:
        assert await uow.analyses.get_origin_projection(origin_id) is None
