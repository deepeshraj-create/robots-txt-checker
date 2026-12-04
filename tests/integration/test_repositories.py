"""The repositories against a real database.

The point of these is the behaviour the ports promise and the schema enforces:
evidence round-trips byte-exactly, raw bytes are deduplicated, attempts are
append-only, the cache lookup only serves conclusions it is allowed to serve,
cursor paging does not skip or repeat, and a reparse adds a row instead of
overwriting the analysis a report was built on.
"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError, StatementError

from robots_intel.application.ports.repositories import (
    AttemptRecord,
    OriginRecord,
    RunRecord,
    UnitOfWork,
)
from robots_intel.application.ports.retrieval import (
    AdapterExecution,
    ContentValidation,
    RawBody,
    RedirectHop,
    TimingBreakdown,
)
from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.origins.models import DiscoveredHost, Origin, RobotsResourceRef
from robots_intel.domain.robots.models import (
    AnalysisWarning,
    ContentSignals,
    EncodingReport,
    ParseResult,
    RobotsDirective,
    UserAgentGroup,
)
from robots_intel.domain.status import (
    AdapterName,
    ContentValidity,
    DirectiveClass,
    DirectiveStanding,
    DiscoverySource,
    EolStyle,
    ResourceKind,
    RetrievalStatus,
    RunState,
    Severity,
    WarningCode,
)
from robots_intel.domain.urls.models import InputProvenance, RejectedInput
from robots_intel.infrastructure.persistence.repositories import decode_cursor, encode_cursor
from robots_intel.infrastructure.persistence.tables import (
    RawDocumentRow,
    RedirectHopRow,
    RetrievalAttemptRow,
)
from robots_intel.infrastructure.persistence.unit_of_work import SqlUnitOfWork
from tests.conftest import START, FakeClock

ORIGIN = Origin(scheme="https", host="example.test")
PROVENANCE = InputProvenance(source="text", original="example.test")


def body(content: bytes) -> RawBody:
    return RawBody(
        content=content,
        sha256=hashlib.sha256(content).hexdigest(),
        truncated=False,
        declared_length=len(content),
    )


def run_record(run_id: str, *, created_at: datetime = START) -> RunRecord:
    return RunRecord(
        run_id=run_id,
        state=RunState.PENDING,
        created_at=created_at,
        started_at=None,
        finished_at=None,
        origin_count=0,
        completed_count=0,
        failed_count=0,
        options='{"parser_profile":"rfc9309"}',
    )


def origin_record(origin_id: str, run_id: str, origin: Origin = ORIGIN, **kwargs: object) -> OriginRecord:
    return OriginRecord(
        origin_id=origin_id,
        run_id=run_id,
        origin=origin,
        provenance=PROVENANCE,
        retrieval_status=None,
        policy_status=None,
        **kwargs,  # type: ignore[arg-type]
    )


def execution(
    *,
    status: RetrievalStatus = RetrievalStatus.SUCCESS,
    content: bytes | None = b"User-agent: *\nDisallow: /admin\n",
    finished_at: datetime = START,
    hops: tuple[RedirectHop, ...] = (),
) -> AdapterExecution:
    return AdapterExecution(
        adapter=AdapterName.HTTP,
        adapter_version="httpx/0.27.2",
        profile="default",
        requested_url=ORIGIN.robots_url,
        final_url=ORIGIN.robots_url,
        started_at=finished_at - timedelta(milliseconds=120),
        finished_at=finished_at,
        status=status,
        http_status=200 if content is not None else None,
        headers=(("content-type", "text/plain; charset=utf-8"),),
        redirect_chain=hops,
        resolved_ips=("203.0.113.9",),
        timing=TimingBreakdown(dns_ms=1.5, connect_ms=4.0, tls_ms=9.0, ttfb_ms=40.0, total_ms=120.0),
        tls=None,
        body=None if content is None else body(content),
        validation=ContentValidation(
            validity=ContentValidity.VALID_ROBOTS,
            content_type="text/plain",
            declared_charset="utf-8",
            detected_charset="utf-8",
            looks_like_html=False,
        ),
    )


def attempt_record(attempt_id: str, origin_id: str, *, sequence: int = 0, **kwargs: object) -> AttemptRecord:
    return AttemptRecord(
        attempt_id=attempt_id,
        origin_id=origin_id,
        resource=RobotsResourceRef(
            url=ORIGIN.robots_url,
            origin=ORIGIN,
            kind=ResourceKind.AUTHORITATIVE,
            provenance=PROVENANCE,
        ),
        execution=execution(**kwargs),  # type: ignore[arg-type]
        sequence=sequence,
    )


def parse_result(version: str = "1.0.0", warnings: int = 1) -> ParseResult:
    return ParseResult(
        parser_version=version,
        encoding=EncodingReport(
            encoding="utf-8",
            confidence=1.0,
            had_bom=False,
            declared_charset="utf-8",
            lossy=False,
            eol_style=EolStyle.LF,
            byte_length=31,
            truncated=False,
        ),
        directives=(
            RobotsDirective(
                line=1,
                raw="User-agent: *",
                key="user-agent",
                value="*",
                comment=None,
                classification=DirectiveClass.STANDARD,
                standing=DirectiveStanding.RECORD,
            ),
        ),
        groups=(UserAgentGroup(index=0, start_line=1, tokens=("*",), rules=()),),
        sitemaps=(),
        content_signals=ContentSignals(),
        warnings=tuple(
            AnalysisWarning(
                code=WarningCode.CRAWL_DELAY_NOT_NUMERIC,
                severity=Severity.WARNING,
                message=f"warning {index}",
                line=index + 1,
            )
            for index in range(warnings)
        ),
    )


# --------------------------------------------------------------------------- #
# Conformance
# --------------------------------------------------------------------------- #


async def test_the_unit_of_work_satisfies_its_port(uow: SqlUnitOfWork) -> None:
    async with uow as opened:
        assert isinstance(opened, UnitOfWork)


async def test_leaving_without_committing_discards_the_write(uow: SqlUnitOfWork) -> None:
    """Forgetting to commit must lose the write loudly, not appear to work."""
    async with uow as work:
        await work.runs.create(run_record("run_0001"))

    async with uow as work:
        assert await work.runs.get("run_0001") is None


async def test_an_exception_rolls_the_whole_transaction_back(uow: SqlUnitOfWork) -> None:
    async def write_then_fail() -> None:
        async with uow as work:
            await work.runs.create(run_record("run_0001"))
            await work.origins.add_all("run_0001", [origin_record("org_0001", "run_0001")])
            msg = "deliberate"
            raise RuntimeError(msg)

    with pytest.raises(RuntimeError, match="deliberate"):
        await write_then_fail()

    async with uow as work:
        assert await work.runs.get("run_0001") is None
        assert await work.origins.get("org_0001") is None


# --------------------------------------------------------------------------- #
# Runs and inputs
# --------------------------------------------------------------------------- #


async def test_a_run_roundtrips(uow: SqlUnitOfWork) -> None:
    created = run_record("run_0001")
    async with uow as work:
        await work.runs.create(created)
        await work.commit()

    async with uow as work:
        assert await work.runs.get("run_0001") == created


async def test_state_transitions_stamp_the_right_timestamps(uow: SqlUnitOfWork, clock: FakeClock) -> None:
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        clock.advance(5)
        await work.runs.set_state("run_0001", RunState.RUNNING, at=clock.now())
        clock.advance(60)
        await work.runs.set_state("run_0001", RunState.COMPLETED_WITH_FAILURES, at=clock.now())
        await work.commit()
        stored = await work.runs.get("run_0001")

    assert stored is not None
    assert stored.state is RunState.COMPLETED_WITH_FAILURES
    assert stored.started_at == START + timedelta(seconds=5)
    assert stored.finished_at == START + timedelta(seconds=65)


async def test_setting_the_state_of_a_missing_run_is_refused(uow: SqlUnitOfWork) -> None:
    async with uow as work:
        with pytest.raises(ConfigurationError, match="no such run"):
            await work.runs.set_state("nope", RunState.RUNNING, at=START)


async def test_rejected_inputs_are_kept_with_the_run(uow: SqlUnitOfWork) -> None:
    """A bad row must be reportable, not silently dropped."""
    rejected = [
        RejectedInput(
            provenance=InputProvenance(source="hosts.csv", original="htp://bad", row=7, column="url"),
            code="url_normalization_failed",
            reason="unsupported scheme 'htp'",
            notes=("did you mean http?",),
        ),
        RejectedInput(
            provenance=InputProvenance(source="hosts.csv", original="", row=8, column="url"),
            code="input_rejected",
            reason="empty value",
        ),
    ]
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.runs.record_rejected_inputs("run_0001", rejected)
        await work.commit()

    async with uow as work:
        stored = await work.runs.list_rejected_inputs("run_0001")

    assert stored == tuple(rejected)
    assert stored[0].provenance.describe() == "hosts.csv (row 7, column url): 'htp://bad'"


# --------------------------------------------------------------------------- #
# Origins
# --------------------------------------------------------------------------- #


async def test_an_origin_roundtrips_with_its_idn_display_form(uow: SqlUnitOfWork) -> None:
    record = origin_record(
        "org_0001",
        "run_0001",
        Origin(scheme="https", host="xn--bcher-kva.example"),
        display_host="bücher.example",
    )
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.origins.add_all("run_0001", [record])
        await work.commit()

    async with uow as work:
        stored = await work.origins.get("org_0001")

    assert stored == record
    assert stored is not None
    assert stored.origin.host == "xn--bcher-kva.example"
    assert stored.host_for_display == "bücher.example"


async def test_the_same_origin_cannot_be_added_twice_to_one_run(uow: SqlUnitOfWork) -> None:
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.commit()

    async with uow as work:
        with pytest.raises(IntegrityError):
            await work.origins.add_all(
                "run_0001",
                [origin_record("org_0001", "run_0001"), origin_record("org_0002", "run_0001")],
            )


async def test_the_same_origin_in_two_runs_is_fine(uow: SqlUnitOfWork) -> None:
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.runs.create(run_record("run_0002"))
        await work.origins.add_all("run_0001", [origin_record("org_0001", "run_0001")])
        await work.origins.add_all("run_0002", [origin_record("org_0002", "run_0002")])
        await work.commit()

    async with uow as work:
        assert await work.origins.find_by_key("run_0001", ORIGIN.key) is not None
        assert await work.origins.find_by_key("run_0002", ORIGIN.key) is not None
        assert await work.origins.find_by_key("run_0003", ORIGIN.key) is None


async def test_a_discovered_host_keeps_its_evidence(uow: SqlUnitOfWork) -> None:
    """A host with no evidence would be a guess, and guessing is forbidden."""
    host = DiscoveredHost(
        host="shop.example.test",
        source=DiscoverySource.CERTIFICATE_TRANSPARENCY,
        evidence="crt.sh entry 98765, SAN of a certificate issued 2026-11-02",
        discovered_at=START,
        confidence=0.85,
    )
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.origins.add_all("run_0001", [origin_record("org_0001", "run_0001")])
        await work.origins.add_discovered_hosts("org_0001", [host])
        await work.commit()

    async with uow as work:
        assert await work.origins.list_discovered_hosts("org_0001") == (host,)


async def test_a_non_standard_candidate_resource_is_recorded_but_not_fetchable(
    uow: SqlUnitOfWork,
) -> None:
    candidate = RobotsResourceRef(
        url="https://example.test/shop/robots.txt",
        origin=ORIGIN,
        kind=ResourceKind.NON_STANDARD_CANDIDATE,
        notes=("mentioned by a Sitemap: directive",),
    )
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.origins.add_all("run_0001", [origin_record("org_0001", "run_0001")])
        await work.origins.add_resources("org_0001", [candidate])
        await work.commit()

    async with uow as work:
        stored = await work.origins.list_resources("org_0001")

    assert stored == (candidate,)
    assert stored[0].is_fetchable_by_default is False


# --------------------------------------------------------------------------- #
# Evidence
# --------------------------------------------------------------------------- #


async def test_an_attempt_roundtrips_with_its_bytes_intact(uow: SqlUnitOfWork) -> None:
    raw = b"User-agent: *\r\nDisallow: /caf\xe9\n"
    record = attempt_record("att_0001", "org_0001", content=raw)
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.origins.add_all("run_0001", [origin_record("org_0001", "run_0001")])
        assert record.execution.body is not None
        await work.raw_documents.put(record.execution.body)
        await work.attempts.add(record)
        await work.commit()

    async with uow as work:
        stored = await work.attempts.list_for_origin("org_0001")

    assert stored == (record,)
    assert stored[0].execution.body is not None
    assert stored[0].execution.body.content == raw


async def test_identical_bytes_from_two_origins_are_stored_once(uow: SqlUnitOfWork) -> None:
    shared = b"User-agent: *\nAllow: /\n"
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.origins.add_all(
            "run_0001",
            [
                origin_record("org_0001", "run_0001", Origin(scheme="https", host="a.test")),
                origin_record("org_0002", "run_0001", Origin(scheme="https", host="b.test")),
            ],
        )
        first = await work.raw_documents.put(body(shared))
        second = await work.raw_documents.put(body(shared))
        await work.commit()

    assert first == second == hashlib.sha256(shared).hexdigest()

    async with uow as work:
        stored = await work.raw_documents.get(first)
    assert stored is not None
    assert stored.content == shared


async def test_an_attempt_id_cannot_be_reused(uow: SqlUnitOfWork) -> None:
    """Attempts are append-only evidence; a duplicate id would overwrite history."""
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.origins.add_all("run_0001", [origin_record("org_0001", "run_0001")])
        attempt = attempt_record("att_0001", "org_0001")
        assert attempt.execution.body is not None
        await work.raw_documents.put(attempt.execution.body)
        await work.attempts.add(attempt)
        await work.commit()

    async with uow as work:
        with pytest.raises(IntegrityError):
            await work.attempts.add(attempt_record("att_0001", "org_0001", sequence=1))


async def test_the_redirect_projection_matches_the_evidence_document(uow: SqlUnitOfWork) -> None:
    """The JSON is authoritative; the hop rows are a projection of it (ADR 0007)."""
    hops = (
        RedirectHop(
            index=0,
            url="https://example.test/robots.txt",
            status=301,
            location="https://www.example.test/robots.txt",
            headers=(("location", "https://www.example.test/robots.txt"),),
            resolved_ip="203.0.113.9",
            elapsed_ms=11.0,
        ),
        RedirectHop(
            index=1,
            url="https://www.example.test/robots.txt",
            status=200,
            location=None,
            headers=(),
            resolved_ip="203.0.113.10",
            elapsed_ms=22.0,
        ),
    )
    record = attempt_record("att_0001", "org_0001", status=RetrievalStatus.REDIRECTED_SUCCESS, hops=hops)
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.origins.add_all("run_0001", [origin_record("org_0001", "run_0001")])
        assert record.execution.body is not None
        await work.raw_documents.put(record.execution.body)
        await work.attempts.add(record)
        await work.commit()

    async with uow as work:
        rows = (
            await work.session.scalars(
                select(RedirectHopRow)
                .where(RedirectHopRow.attempt_id == "att_0001")
                .order_by(RedirectHopRow.hop_index)
            )
        ).all()
        projection = [(row.hop_index, row.url, row.status, row.resolved_ip) for row in rows]
        all_checked = all(row.policy_checked and row.ssrf_checked for row in rows)
        stored = (await work.attempts.list_for_origin("org_0001"))[0]

    assert projection == [(hop.index, hop.url, hop.status, hop.resolved_ip) for hop in hops]
    assert all_checked
    assert stored.execution.redirect_chain == hops


async def test_latest_successful_ignores_failed_attempts(uow: SqlUnitOfWork) -> None:
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.origins.add_all("run_0001", [origin_record("org_0001", "run_0001")])
        good = attempt_record("att_0001", "org_0001", sequence=0)
        assert good.execution.body is not None
        await work.raw_documents.put(good.execution.body)
        await work.attempts.add(good)
        await work.attempts.add(
            attempt_record(
                "att_0002",
                "org_0001",
                sequence=1,
                status=RetrievalStatus.CHALLENGE_DETECTED,
                content=None,
            )
        )
        await work.commit()

    async with uow as work:
        latest = await work.attempts.latest_successful("org_0001")

    assert latest is not None
    assert latest.attempt_id == "att_0001"


@pytest.mark.parametrize(
    ("status", "cacheable"),
    [
        (RetrievalStatus.SUCCESS, True),
        (RetrievalStatus.REDIRECTED_SUCCESS, True),
        (RetrievalStatus.NOT_FOUND, True),
        (RetrievalStatus.CHALLENGE_DETECTED, False),
        (RetrievalStatus.ACCESS_DENIED, False),
        (RetrievalStatus.RATE_LIMITED, False),
        (RetrievalStatus.TIMEOUT, False),
        (RetrievalStatus.SERVER_ERROR, False),
    ],
)
async def test_only_conclusions_are_served_from_the_cache(
    uow: SqlUnitOfWork, status: RetrievalStatus, cacheable: bool
) -> None:
    """A 404 is a conclusion (RFC 9309 2.3.1). A refusal or a timeout is not.

    Caching a challenge would freeze a wrong answer; the next run has to find
    out whether it still happens.
    """
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.origins.add_all("run_0001", [origin_record("org_0001", "run_0001")])
        attempt = attempt_record("att_0001", "org_0001", status=status, content=None)
        await work.attempts.add(attempt)
        await work.commit()

    async with uow as work:
        found = await work.attempts.find_fresh(ORIGIN.key, not_older_than=START - timedelta(hours=1))

    assert (found is not None) is cacheable


async def test_the_cache_ignores_an_attempt_outside_the_freshness_window(uow: SqlUnitOfWork) -> None:
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.origins.add_all("run_0001", [origin_record("org_0001", "run_0001")])
        old = attempt_record("att_0001", "org_0001", finished_at=START - timedelta(days=3))
        assert old.execution.body is not None
        await work.raw_documents.put(old.execution.body)
        await work.attempts.add(old)
        await work.commit()

    async with uow as work:
        assert await work.attempts.find_fresh(ORIGIN.key, not_older_than=START - timedelta(days=1)) is None
        assert (
            await work.attempts.find_fresh(ORIGIN.key, not_older_than=START - timedelta(days=7)) is not None
        )


# --------------------------------------------------------------------------- #
# Analyses
# --------------------------------------------------------------------------- #


async def test_a_parse_result_roundtrips(uow: SqlUnitOfWork) -> None:
    result = parse_result()
    digest = hashlib.sha256(b"x").hexdigest()
    async with uow as work:
        await work.raw_documents.put(body(b"x"))
        await work.analyses.put_parse_result(digest, result)
        await work.commit()

    async with uow as work:
        assert await work.analyses.get_parse_result(digest, "1.0.0") == result


async def test_a_new_parser_version_adds_a_row_rather_than_overwriting(uow: SqlUnitOfWork) -> None:
    """A parser fix must not rewrite the conclusion an existing report cites."""
    digest = hashlib.sha256(b"x").hexdigest()
    async with uow as work:
        await work.raw_documents.put(body(b"x"))
        await work.analyses.put_parse_result(digest, parse_result("1.0.0", warnings=1))
        await work.analyses.put_parse_result(digest, parse_result("1.1.0", warnings=3))
        await work.commit()

    async with uow as work:
        old = await work.analyses.get_parse_result(digest, "1.0.0")
        new = await work.analyses.get_parse_result(digest, "1.1.0")

    assert old is not None
    assert new is not None
    assert len(old.warnings) == 1
    assert len(new.warnings) == 3


async def test_documents_needing_reparse_finds_what_the_new_parser_has_not_seen(
    uow: SqlUnitOfWork,
) -> None:
    """This is what makes a parser fix re-appliable without refetching anything."""
    first, second = body(b"one"), body(b"two")
    async with uow as work:
        await work.raw_documents.put(first)
        await work.raw_documents.put(second)
        await work.analyses.put_parse_result(first.sha256, parse_result("1.0.0"))
        await work.commit()

    async with uow as work:
        assert await work.analyses.documents_needing_reparse("1.0.0") == (second.sha256,)
        pending = await work.analyses.documents_needing_reparse("2.0.0")

    assert set(pending) == {first.sha256, second.sha256}


async def test_a_document_can_be_streamed_in_chunks(uow: SqlUnitOfWork) -> None:
    content = b"a" * 200_000
    async with uow as work:
        await work.raw_documents.put(body(content))
        await work.commit()

    async with uow as work:
        chunks = [chunk async for chunk in work.raw_documents.stream(body(content).sha256)]

    assert len(chunks) > 1
    assert b"".join(chunks) == content


async def test_streaming_an_unknown_digest_yields_nothing(uow: SqlUnitOfWork) -> None:
    async with uow as work:
        assert [chunk async for chunk in work.raw_documents.stream("0" * 64)] == []


# --------------------------------------------------------------------------- #
# Paging
# --------------------------------------------------------------------------- #


async def test_run_paging_walks_every_row_exactly_once(uow: SqlUnitOfWork) -> None:
    async with uow as work:
        for index in range(25):
            await work.runs.create(
                run_record(f"run_{index:04d}", created_at=START + timedelta(minutes=index))
            )
        await work.commit()

    seen: list[str] = []
    cursor: str | None = None
    while True:
        async with uow as work:
            page = await work.runs.list(cursor=cursor, limit=7)
        seen.extend(item.run_id for item in page.items)
        if page.next_cursor is None:
            break
        cursor = page.next_cursor

    assert len(seen) == 25
    assert len(set(seen)) == 25
    assert seen == sorted(seen, reverse=True)


async def test_origin_paging_reports_the_total_and_walks_every_row(uow: SqlUnitOfWork) -> None:
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.origins.add_all(
            "run_0001",
            [
                origin_record(
                    f"org_{index:04d}", "run_0001", Origin(scheme="https", host=f"h{index:03d}.test")
                )
                for index in range(12)
            ],
        )
        await work.commit()

    seen: list[str] = []
    cursor: str | None = None
    while True:
        async with uow as work:
            page = await work.origins.list_for_run("run_0001", cursor=cursor, limit=5)
        assert page.total == 12
        seen.extend(item.origin_id for item in page.items)
        if page.next_cursor is None:
            break
        cursor = page.next_cursor

    assert len(set(seen)) == 12


async def test_the_last_page_carries_no_cursor(uow: SqlUnitOfWork) -> None:
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.commit()
        page = await work.runs.list(limit=10)

    assert len(page.items) == 1
    assert page.next_cursor is None


async def test_a_cursor_roundtrips() -> None:
    cursor = encode_cursor("2026-12-04T12:00:00+00:00", "run_0001")
    assert decode_cursor(cursor, expected=2) == ("2026-12-04T12:00:00+00:00", "run_0001")


@pytest.mark.parametrize("bad", ["not-base64!!", "", "e30", "WyJhIl0"])
async def test_a_malformed_cursor_is_refused_rather_than_ignored(uow: SqlUnitOfWork, bad: str) -> None:
    """Restarting from the top on a bad cursor would hand back a page already seen."""
    async with uow as work:
        with pytest.raises(ConfigurationError, match="malformed page cursor"):
            await work.runs.list(cursor=bad, limit=5)


# --------------------------------------------------------------------------- #
# Schema guarantees
# --------------------------------------------------------------------------- #


async def test_foreign_keys_are_enforced_on_sqlite(uow: SqlUnitOfWork) -> None:
    """SQLite enforces foreign keys only when the pragma is set per connection."""
    async with uow as work:
        with pytest.raises(IntegrityError, match="FOREIGN KEY constraint failed"):
            await work.origins.add_all("run_does_not_exist", [origin_record("org_0001", "run_x")])


async def test_a_referenced_raw_document_cannot_be_deleted(uow: SqlUnitOfWork) -> None:
    """RESTRICT: evidence must not be able to outlive the bytes it cites."""
    record = attempt_record("att_0001", "org_0001")
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.origins.add_all("run_0001", [origin_record("org_0001", "run_0001")])
        assert record.execution.body is not None
        digest = await work.raw_documents.put(record.execution.body)
        await work.attempts.add(record)
        await work.commit()

    async with uow as work:
        with pytest.raises(IntegrityError, match="FOREIGN KEY constraint failed"):
            await work.session.execute(delete(RawDocumentRow).where(RawDocumentRow.sha256 == digest))


async def test_a_timestamp_comes_back_timezone_aware(uow: SqlUnitOfWork) -> None:
    """SQLite has no tz-aware timestamp type; the column type must repair that."""
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.commit()
        stored = await work.runs.get("run_0001")

    assert stored is not None
    assert stored.created_at.tzinfo is not None
    assert stored.created_at.astimezone(UTC) == START


async def test_a_naive_timestamp_is_refused_at_the_database_boundary(uow: SqlUnitOfWork) -> None:
    naive = datetime(2026, 12, 4, 12, 0, 0)  # noqa: DTZ001 - the point of the test
    async with uow as work:
        with pytest.raises(StatementError, match="naive datetime"):
            await work.runs.create(run_record("run_0001", created_at=naive))


async def test_the_scalar_projection_matches_the_evidence_document(uow: SqlUnitOfWork) -> None:
    """Every indexed column is derived from the document, in the same
    transaction (ADR 0007).

    Attempts are immutable, which is what makes a projection safe here: there
    is no second write that could change the document and leave a column
    stale. This test is the check that the one write agrees with itself.
    """
    record = attempt_record("att_0001", "org_0001", status=RetrievalStatus.SUCCESS)
    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.origins.add_all("run_0001", [origin_record("org_0001", "run_0001")])
        assert record.execution.body is not None
        await work.raw_documents.put(record.execution.body)
        await work.attempts.add(record)
        await work.commit()

    async with uow as work:
        row = await work.session.get(RetrievalAttemptRow, "att_0001")
        assert row is not None
        projected = {
            "adapter": row.adapter,
            "adapter_version": row.adapter_version,
            "profile": row.profile,
            "status": row.status,
            "http_status": row.http_status,
            "requested_url": row.requested_url,
            "final_url": row.final_url,
            "total_ms": row.total_ms,
            "raw_sha256": row.raw_sha256,
        }
        document = dict(row.execution)

    execution = record.execution
    assert execution.body is not None
    assert projected == {
        "adapter": execution.adapter.value,
        "adapter_version": execution.adapter_version,
        "profile": execution.profile,
        "status": execution.status.value,
        "http_status": execution.http_status,
        "requested_url": execution.requested_url,
        "final_url": execution.final_url,
        "total_ms": execution.timing.total_ms,
        "raw_sha256": execution.body.sha256,
    }
    # The document is the authority and keeps everything the columns do not.
    assert document["status"] == execution.status.value
    assert document["headers"] == [list(pair) for pair in execution.headers]
    assert "body" not in document or document["body"] is None, (
        "the body belongs in raw_documents, keyed by digest, not inlined in the document"
    )


async def test_a_truncated_body_keeps_its_flag_through_a_round_trip(uow: SqlUnitOfWork) -> None:
    """``truncated`` changes what a parse result *means*: the discarded tail
    may have held the matching rule, so a conclusion drawn from a truncated
    document has to be qualified. Losing the flag would turn a qualified
    answer into a confident wrong one.
    """
    content = b"User-agent: *\n" + b"Disallow: /x\n" * 100
    truncated_body = RawBody(
        content=content,
        sha256=hashlib.sha256(content).hexdigest(),
        truncated=True,
        declared_length=900_000,
    )
    record = attempt_record("att_0001", "org_0001")
    record = replace(record, execution=replace(record.execution, body=truncated_body))

    async with uow as work:
        await work.runs.create(run_record("run_0001"))
        await work.origins.add_all("run_0001", [origin_record("org_0001", "run_0001")])
        await work.raw_documents.put(truncated_body)
        await work.attempts.add(record)
        await work.commit()

    async with uow as work:
        stored = (await work.attempts.list_for_origin("org_0001"))[0]
        row = await work.session.get(RawDocumentRow, truncated_body.sha256)
        assert row is not None
        document_row = (row.truncated, row.declared_length, row.byte_length)
        streamed = b"".join([chunk async for chunk in work.raw_documents.stream(truncated_body.sha256)])

    assert stored.execution.body is not None
    assert stored.execution.body.truncated is True
    assert stored.execution.body.declared_length == 900_000
    assert document_row == (True, 900_000, len(content))
    assert streamed == content
