"""Stage 9a: the analysis projection tables (ADR 0021).

What a run stores for querying must agree with the analysis it came from, must
be replaced rather than patched, must be absent when there was nothing to parse,
and must answer the cross-origin question the tables exist for.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from robots_intel.application.analysis_projection import project_analysis
from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.repositories import (
    AnalysisProjection,
    FindingRecord,
    GroupRecord,
    RuleRecord,
)
from robots_intel.application.use_cases.analyse_origin import AnalysisOptions
from robots_intel.domain.status import BotVerdict
from robots_intel.infrastructure.persistence.tables import (
    OriginBotPolicyRow,
    OriginFindingRow,
    OriginGroupRow,
    OriginRuleRow,
)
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
        plan_origins([fixture_server.origin]), options(local_container), retain_analyses=True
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
        plan_origins([fixture_server.origin]), options(local_container), retain_analyses=True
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
        result = await local_container.analyse_run()(
            plan_origins([server.origin]), options(local_container), retain_analyses=True
        )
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
        plan_origins([fixture_server.origin]), options(local_container), retain_analyses=True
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
        plan_origins([fixture_server.origin]), options(local_container), retain_analyses=True
    )
    origin_id = next(iter(result.origin_ids.values()))
    async with local_container.unit_of_work() as uow:
        await uow.analyses.put_origin_projection(origin_id, AnalysisProjection(profile="rfc9309"))
        await uow.commit()
    async with local_container.unit_of_work() as uow:
        assert await uow.analyses.get_origin_projection(origin_id) is None


# --------------------------------------------------------------------------- #
# The bulk write (Stage 10 T1): the same rows the ORM objects wrote
# --------------------------------------------------------------------------- #

PROJECTION_TABLES = (OriginGroupRow, OriginRuleRow, OriginBotPolicyRow, OriginFindingRow)


async def _orm_reference_write(session: AsyncSession, origin_id: str, projection: AnalysisProjection) -> None:
    """The writer as it was before the bulk insert (``8459b74``), kept here as the reference."""
    session.add_all(
        OriginGroupRow(
            origin_id=origin_id,
            analysis_profile=projection.profile,
            group_index=group.group_index,
            start_line=group.start_line,
            tokens=list(group.tokens),
            rule_count=group.rule_count,
            crawl_delays=[[line, value] for line, value in group.crawl_delays],
            merged_from=list(group.merged_from),
        )
        for group in projection.groups
    )
    session.add_all(
        OriginRuleRow(
            origin_id=origin_id,
            analysis_profile=projection.profile,
            **{
                **dataclasses.asdict(rule),
                "applies_to": list(rule.applies_to),
                "conflicts_with_lines": list(rule.conflicts_with_lines),
            },
        )
        for rule in projection.rules
    )
    session.add_all(
        OriginBotPolicyRow(
            origin_id=origin_id,
            analysis_profile=projection.profile,
            **{**dataclasses.asdict(bot), "group_lines": list(bot.group_lines)},
        )
        for bot in projection.bots
    )
    session.add_all(
        OriginFindingRow(
            origin_id=origin_id,
            analysis_profile=projection.profile,
            code=finding.code,
            severity=finding.severity,
            message=finding.message,
            line=finding.line,
            lines=list(finding.lines),
        )
        for finding in projection.findings
    )
    await session.flush()


async def _rows(container: Container, origin_id: str) -> dict[str, list[tuple[object, ...]]]:
    """Every column except the surrogate ``id`` and the ``origin_id``, in ``id`` order."""
    out: dict[str, list[tuple[object, ...]]] = {}
    async with container.unit_of_work() as uow:
        for table in PROJECTION_TABLES:
            columns = [c for c in table.__table__.columns if c.name not in {"id", "origin_id"}]
            result = await uow.session.execute(
                select(*columns).where(table.origin_id == origin_id).order_by(table.id)
            )
            out[table.__tablename__] = [tuple(row) for row in result.all()]
    return out


async def _count(container: Container, origin_id: str) -> int:
    async with container.unit_of_work() as uow:
        total = 0
        for table in PROJECTION_TABLES:
            total += int(
                await uow.session.scalar(select(func.count()).where(table.origin_id == origin_id)) or 0
            )
        return total


def _rich_projection(base: AnalysisProjection) -> AnalysisProjection:
    """A real projection plus rows that exercise every column shape: nulls, lists, floats."""
    return dataclasses.replace(
        base,
        groups=(
            *base.groups,
            GroupRecord(
                group_index=len(base.groups),
                start_line=900,
                tokens=("a", "b"),
                rule_count=2,
                crawl_delays=((901, "2.5"), (902, "x")),
                merged_from=(1, 3),
            ),
        ),
        rules=(
            *base.rules,
            dataclasses.replace(
                _rule(1001), beaten_by_line=1002, shadowed=True, conflicts_with_lines=(1002,)
            ),
            dataclasses.replace(
                _rule(1002), allow=True, redundant=True, unreachable=True, applies_to=("a", "b")
            ),
        ),
        findings=(
            *base.findings,
            FindingRecord(code="f1", severity="warning", message="first", line=None, lines=(3, 4)),
            FindingRecord(code="f2", severity="info", message="second", line=7),
            FindingRecord(code="f3", severity="error", message="third"),
        ),
    )


async def _two_origins(container: Container, origin: str) -> tuple[str, str, AnalysisProjection]:
    first = await container.analyse_run()(plan_origins([origin]), options(container), retain_analyses=True)
    second = await container.analyse_run()(plan_origins([origin]), options(container), retain_analyses=True)
    analysis = first.analyses[0]
    projection = project_analysis(analysis, profile=str(options(container).profile))
    assert projection is not None
    return next(iter(first.origin_ids.values())), next(iter(second.origin_ids.values())), projection


async def test_the_bulk_write_stores_exactly_the_rows_the_orm_wrote(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    """Every column of every row in all four tables, and their order, as before the change."""
    bulk_origin, orm_origin, real = await _two_origins(local_container, fixture_server.origin)
    projection = _rich_projection(real)
    assert projection.groups
    assert projection.rules
    assert projection.bots
    assert projection.findings

    async with local_container.unit_of_work() as uow:
        await uow.analyses.put_origin_projection(bulk_origin, projection)
        await uow.commit()
    async with local_container.unit_of_work() as uow:
        for table in PROJECTION_TABLES:
            await uow.session.execute(delete(table).where(table.origin_id == orm_origin))
        await _orm_reference_write(uow.session, orm_origin, projection)
        await uow.commit()

    bulk, orm = await _rows(local_container, bulk_origin), await _rows(local_container, orm_origin)
    assert bulk == orm
    assert {name: len(rows) for name, rows in bulk.items()} == {
        "origin_groups": len(projection.groups),
        "origin_rules": len(projection.rules),
        "origin_bot_policies": len(projection.bots),
        "origin_findings": len(projection.findings),
    }
    async with local_container.unit_of_work() as uow:
        assert await uow.analyses.get_origin_projection(bulk_origin) == projection


async def test_the_projection_can_follow_its_origin_in_one_transaction(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    """The origin and its projection are written in one unit of work (``AnalyseRun._store``)."""
    first = await local_container.analyse_run()(
        plan_origins([fixture_server.origin]), options(local_container), retain_analyses=True
    )
    analysis = first.analyses[0]
    projection = project_analysis(analysis, profile="rfc9309")
    assert projection is not None
    async with local_container.unit_of_work() as uow:
        stored = await uow.origins.get(next(iter(first.origin_ids.values())))
    assert stored is not None
    new_id = "org_pending_projection"
    other_run = await local_container.analyse_run().open_run(
        plan_origins([fixture_server.origin]), options(local_container)
    )
    async with local_container.unit_of_work() as uow:
        await uow.origins.add_all(
            other_run, [dataclasses.replace(stored, origin_id=new_id, run_id=other_run)]
        )
        await uow.analyses.put_origin_projection(new_id, projection)
        await uow.commit()
    async with local_container.unit_of_work() as uow:
        assert await uow.analyses.get_origin_projection(new_id) == projection


async def test_a_projection_for_an_unknown_origin_is_refused_and_writes_nothing(
    local_container: Container,
) -> None:
    """The foreign key still holds: rows never outlive or precede their origin."""
    projection = AnalysisProjection(profile="rfc9309", rules=(_rule(2),))
    async with local_container.unit_of_work() as uow:
        with pytest.raises(IntegrityError):
            await uow.analyses.put_origin_projection("org_missing", projection)
    assert await _count(local_container, "org_missing") == 0


async def test_a_duplicate_rule_line_is_refused_and_the_old_projection_survives(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    """The uniqueness constraint still applies, and a failed replace rolls back whole."""
    result = await local_container.analyse_run()(
        plan_origins([fixture_server.origin]), options(local_container), retain_analyses=True
    )
    origin_id = next(iter(result.origin_ids.values()))
    async with local_container.unit_of_work() as uow:
        before = await uow.analyses.get_origin_projection(origin_id)
    duplicate = AnalysisProjection(profile="rfc9309", rules=(_rule(5), _rule(5)))
    async with local_container.unit_of_work() as uow:
        with pytest.raises(IntegrityError):
            await uow.analyses.put_origin_projection(origin_id, duplicate)
    async with local_container.unit_of_work() as uow:
        assert await uow.analyses.get_origin_projection(origin_id) == before


async def test_a_rolled_back_projection_leaves_no_rows(
    local_container: Container, fixture_server: FixtureServer
) -> None:
    result = await local_container.analyse_run()(
        plan_origins([fixture_server.origin]), options(local_container), retain_analyses=True
    )
    origin_id = next(iter(result.origin_ids.values()))
    async with local_container.unit_of_work() as uow:
        for table in PROJECTION_TABLES:
            await uow.session.execute(delete(table).where(table.origin_id == origin_id))
        await uow.commit()
    async with local_container.unit_of_work() as uow:
        await uow.analyses.put_origin_projection(
            origin_id, AnalysisProjection(profile="x", rules=(_rule(2),))
        )
        # Leaving without commit rolls back.
    assert await _count(local_container, origin_id) == 0
