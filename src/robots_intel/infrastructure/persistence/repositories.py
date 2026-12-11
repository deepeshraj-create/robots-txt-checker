"""SQLAlchemy implementations of the repository ports.

Each repository converts between rows and the frozen domain records the ports
declare. Nothing lazy crosses the boundary: a repository returns fully built
value objects, so a caller can never trigger a query against a closed session.

Two behaviours are worth knowing before reading the code:

* **Raw bytes are deduplicated.** An attempt's ``execution.body`` is stripped
  before the evidence document is stored and the digest is kept in
  ``raw_sha256``. Reading an attempt rehydrates the body from
  ``raw_documents``, so the record handed back is complete and identical to
  what was written.
* **Cursors are opaque and stable.** Paging is keyed on
  ``(timestamp, primary key)``, not on an offset, because rows keep arriving
  while an operator reads and offsets then skip or repeat.
"""

from __future__ import annotations

import base64
import binascii
import dataclasses
import json
from collections.abc import AsyncIterator, Callable, Sequence
from datetime import datetime
from typing import Any, Final

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from robots_intel.application.ports.repositories import (
    AnalysisProjection,
    AttemptRecord,
    BotPolicyRecord,
    ExportRecord,
    FindingRecord,
    GroupRecord,
    OriginRecord,
    Page,
    RuleRecord,
    RunRecord,
)
from robots_intel.application.ports.retrieval import AdapterExecution, RawBody
from robots_intel.application.ports.system import Clock
from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.history.snapshots import StoredSnapshot
from robots_intel.domain.origins.models import DiscoveredHost, Origin, RobotsResourceRef
from robots_intel.domain.robots.identity import AgentMatch, FileCounts, OwnAgentAssessment, RuleSummary
from robots_intel.domain.robots.models import ParseResult
from robots_intel.domain.status import (
    AdapterName,
    ContentValidity,
    DiscoveryStatus,
    EffectivePolicyStatus,
    HistoricalStatus,
    RetrievalStatus,
    RunState,
)
from robots_intel.domain.urls.models import InputProvenance, RejectedInput
from robots_intel.infrastructure.persistence.codec import from_jsonable, to_jsonable
from robots_intel.infrastructure.persistence.tables import (
    AnalysisRunRow,
    DiscoveredHostRow,
    ExportRow,
    HistorySnapshotRow,
    OriginBotPolicyRow,
    OriginFindingRow,
    OriginGroupRow,
    OriginRow,
    OriginRuleRow,
    ParseResultRow,
    RawDocumentRow,
    RedirectHopRow,
    RejectedInputRow,
    RetrievalAttemptRow,
    RobotsResourceRow,
)

__all__ = [
    "SqlAnalysisRepository",
    "SqlAttemptRepository",
    "SqlExportRepository",
    "SqlOriginRepository",
    "SqlRawDocumentRepository",
    "SqlRunRepository",
    "decode_cursor",
    "encode_cursor",
]

STREAM_CHUNK: Final = 64 * 1024
"""Chunk size for streaming a stored document out to a response."""

_FRESH_STATUSES: Final = frozenset(
    {
        RetrievalStatus.SUCCESS.value,
        RetrievalStatus.REDIRECTED_SUCCESS.value,
        RetrievalStatus.NOT_FOUND.value,
    }
)
"""Statuses a cached attempt may satisfy.

A 404 is cacheable because RFC 9309 section 2.3.1 makes it a *conclusion*
(full allow), not a failure. A challenge, a timeout or a 5xx is never served
from cache: the next run must find out whether it still happens.
"""


def encode_cursor(*parts: str) -> str:
    """An opaque cursor over the sort key's components.

    Opaque because the sort key is an implementation detail: a client that
    parsed it would break the next time a listing gained a tie-breaker.
    """
    payload = json.dumps(list(parts), separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")


def decode_cursor(cursor: str, *, expected: int) -> tuple[str, ...]:
    """Read a cursor, or refuse it. A malformed cursor is never ignored.

    Silently restarting from the top on a bad cursor would hand an operator a
    page they have already seen and call it the next one.
    """
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        parts = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        if not isinstance(parts, list) or len(parts) != expected:
            raise ValueError(parts)  # noqa: TRY301 - handled by the one except below
        return tuple(str(part) for part in parts)
    except (ValueError, TypeError, binascii.Error) as exc:
        msg = f"malformed page cursor: {cursor!r}"
        raise ConfigurationError(msg) from exc


# --------------------------------------------------------------------------- #
# Runs
# --------------------------------------------------------------------------- #


class SqlExportRepository:
    """ExportRecords (Stage 9c). Newest first per run."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_record(row: ExportRow) -> ExportRecord:
        return ExportRecord(
            export_id=row.export_id,
            run_id=row.run_id,
            report_format=row.report_format,
            created_at=row.created_at,
            size_bytes=row.size_bytes,
            path=row.path,
            options=dict(row.options or {}),
        )

    async def add(self, export: ExportRecord) -> None:
        self._session.add(
            ExportRow(
                export_id=export.export_id,
                run_id=export.run_id,
                report_format=export.report_format,
                created_at=export.created_at,
                size_bytes=export.size_bytes,
                path=export.path,
                options=dict(export.options),
            )
        )
        await self._session.flush()

    async def get(self, export_id: str) -> ExportRecord | None:
        row = await self._session.get(ExportRow, export_id)
        return None if row is None else self._to_record(row)

    async def list_for_run(self, run_id: str) -> tuple[ExportRecord, ...]:
        statement = (
            select(ExportRow)
            .where(ExportRow.run_id == run_id)
            .order_by(ExportRow.created_at.desc(), ExportRow.export_id.desc())
        )
        return tuple(self._to_record(row) for row in (await self._session.scalars(statement)).all())


class SqlRunRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_record(row: AnalysisRunRow) -> RunRecord:
        return RunRecord(
            run_id=row.run_id,
            state=RunState(row.state),
            created_at=row.created_at,
            started_at=row.started_at,
            finished_at=row.finished_at,
            origin_count=row.origin_count,
            completed_count=row.completed_count,
            failed_count=row.failed_count,
            options=row.options,
            note=row.note,
        )

    async def create(self, run: RunRecord) -> None:
        self._session.add(
            AnalysisRunRow(
                run_id=run.run_id,
                state=run.state.value,
                created_at=run.created_at,
                started_at=run.started_at,
                finished_at=run.finished_at,
                origin_count=run.origin_count,
                completed_count=run.completed_count,
                failed_count=run.failed_count,
                options=run.options,
                note=run.note,
            )
        )
        await self._session.flush()

    async def get(self, run_id: str) -> RunRecord | None:
        row = await self._session.get(AnalysisRunRow, run_id)
        return None if row is None else self._to_record(row)

    async def list(self, *, cursor: str | None = None, limit: int = 50) -> Page[RunRecord]:
        statement = select(AnalysisRunRow).order_by(
            AnalysisRunRow.created_at.desc(), AnalysisRunRow.run_id.desc()
        )
        if cursor is not None:
            created_raw, run_id = decode_cursor(cursor, expected=2)
            created_at = datetime.fromisoformat(created_raw)
            statement = statement.where(
                (AnalysisRunRow.created_at < created_at)
                | ((AnalysisRunRow.created_at == created_at) & (AnalysisRunRow.run_id < run_id))
            )
        rows = (await self._session.scalars(statement.limit(limit + 1))).all()
        page, next_cursor = _cut(rows, limit, lambda row: (row.created_at.isoformat(), row.run_id))
        return Page(items=tuple(self._to_record(row) for row in page), next_cursor=next_cursor)

    async def set_state(self, run_id: str, state: RunState, *, at: datetime) -> None:
        row = await self._session.get(AnalysisRunRow, run_id)
        if row is None:
            msg = f"no such run: {run_id}"
            raise ConfigurationError(msg)
        row.state = state.value
        if state is RunState.RUNNING and row.started_at is None:
            row.started_at = at
        if state in (RunState.PENDING, RunState.RUNNING):
            row.finished_at = None  # resumed (Stage 9b): open again
        if state in (
            RunState.COMPLETED,
            RunState.COMPLETED_WITH_FAILURES,
            RunState.CANCELLED,
            RunState.FAILED,
        ):
            row.finished_at = at
        await self._session.flush()

    async def add_progress(self, run_id: str, *, succeeded: bool) -> None:
        row = await self._session.get(AnalysisRunRow, run_id)
        if row is None:
            return
        if succeeded:
            row.completed_count = (row.completed_count or 0) + 1
        else:
            row.failed_count = (row.failed_count or 0) + 1
        await self._session.flush()

    async def set_counts(self, run_id: str, *, completed: int, failed: int) -> None:
        row = await self._session.get(AnalysisRunRow, run_id)
        if row is None:
            return
        row.completed_count = completed
        row.failed_count = failed
        await self._session.flush()

    async def record_rejected_inputs(self, run_id: str, rejected: Sequence[RejectedInput]) -> None:
        for item in rejected:
            self._session.add(
                RejectedInputRow(
                    run_id=run_id,
                    code=item.code,
                    reason=item.reason,
                    provenance=to_jsonable(item.provenance),
                    notes=list(item.notes),
                )
            )
        await self._session.flush()

    async def list_rejected_inputs(self, run_id: str) -> tuple[RejectedInput, ...]:
        """Every input the run could not use."""
        statement = (
            select(RejectedInputRow).where(RejectedInputRow.run_id == run_id).order_by(RejectedInputRow.id)
        )
        rows = (await self._session.scalars(statement)).all()
        return tuple(
            RejectedInput(
                provenance=from_jsonable(InputProvenance, row.provenance),
                code=row.code,
                reason=row.reason,
                notes=tuple(row.notes),
            )
            for row in rows
        )


# --------------------------------------------------------------------------- #
# Origins
# --------------------------------------------------------------------------- #


def _summary_of(row: OriginRow) -> RuleSummary | None:
    """The stored ADR 0035 summary, or ``None`` when it was never recorded for this origin."""
    if row.agent_match is None:
        return None
    counts = (
        None
        if row.file_allow is None
        else FileCounts(
            allow=row.file_allow,
            disallow=row.file_disallow or 0,
            sitemaps=row.file_sitemaps or 0,
            groups=row.file_groups or 0,
        )
    )
    return RuleSummary(
        content_validity=None if row.content_validity is None else ContentValidity(row.content_validity),
        own=OwnAgentAssessment(
            token=row.agent_token,
            match=AgentMatch(row.agent_match),
            matched_token=row.agent_matched_token,
            group_lines=tuple(row.agent_group_lines or ()),
            allow=row.agent_allow or 0,
            disallow=row.agent_disallow or 0,
        ),
        counts=counts,
    )


class SqlOriginRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_record(row: OriginRow) -> OriginRecord:
        return OriginRecord(
            origin_id=row.origin_id,
            run_id=row.run_id,
            origin=Origin(scheme=row.scheme, host=row.host, port=row.port),
            provenance=from_jsonable(InputProvenance, row.provenance),
            retrieval_status=None if row.retrieval_status is None else RetrievalStatus(row.retrieval_status),
            policy_status=None if row.policy_status is None else EffectivePolicyStatus(row.policy_status),
            display_host="" if row.display_host == row.host else row.display_host,
            discovery_status=DiscoveryStatus(row.discovery_status),
            historical_status=HistoricalStatus(row.historical_status),
            provider=row.provider,
            skipped_adapters=tuple(
                (AdapterName(name), reason) for name, reason in (row.skipped_adapters or [])
            ),
            summary=_summary_of(row),
        )

    async def add_all(self, run_id: str, origins: Sequence[OriginRecord]) -> None:
        for record in origins:
            self._session.add(
                OriginRow(
                    origin_id=record.origin_id,
                    run_id=run_id,
                    origin_key=record.origin.key,
                    scheme=record.origin.scheme,
                    host=record.origin.host,
                    port=record.origin.port,
                    display_host=record.host_for_display,
                    provenance=to_jsonable(record.provenance),
                    retrieval_status=None
                    if record.retrieval_status is None
                    else record.retrieval_status.value,
                    policy_status=None if record.policy_status is None else record.policy_status.value,
                    skipped_adapters=[[str(name), reason] for name, reason in record.skipped_adapters],
                )
            )
        await self._session.flush()

    async def get(self, origin_id: str) -> OriginRecord | None:
        row = await self._session.get(OriginRow, origin_id)
        return None if row is None else self._to_record(row)

    async def find_by_key(self, run_id: str, origin_key: str) -> OriginRecord | None:
        statement = select(OriginRow).where(OriginRow.run_id == run_id, OriginRow.origin_key == origin_key)
        row = (await self._session.scalars(statement)).first()
        return None if row is None else self._to_record(row)

    async def list_for_run(
        self,
        run_id: str,
        *,
        cursor: str | None = None,
        limit: int = 50,
        policy_status: str | None = None,
        provider: str | None = None,
        bot_verdict: tuple[str, str] | None = None,
    ) -> Page[OriginRecord]:
        conditions: list[Any] = [OriginRow.run_id == run_id]
        if policy_status is not None:
            conditions.append(OriginRow.policy_status == policy_status)
        if provider is not None:
            conditions.append(OriginRow.provider == provider)
        if bot_verdict is not None:
            token, verdict = bot_verdict
            conditions.append(
                OriginRow.origin_id.in_(
                    select(OriginBotPolicyRow.origin_id).where(
                        func.lower(OriginBotPolicyRow.token) == token.lower(),
                        OriginBotPolicyRow.verdict == verdict,
                    )
                )
            )
        statement = select(OriginRow).where(*conditions).order_by(OriginRow.origin_key)
        if cursor is not None:
            (last_key,) = decode_cursor(cursor, expected=1)
            statement = statement.where(OriginRow.origin_key > last_key)
        rows = (await self._session.scalars(statement.limit(limit + 1))).all()
        total = await self._session.scalar(select(func.count()).select_from(OriginRow).where(*conditions))
        page, next_cursor = _cut(rows, limit, lambda row: (row.origin_key,))
        return Page(
            items=tuple(self._to_record(row) for row in page),
            next_cursor=next_cursor,
            total=total,
        )

    async def set_statuses(
        self,
        origin_id: str,
        *,
        retrieval_status: RetrievalStatus | None = None,
        policy_status: EffectivePolicyStatus | None = None,
        provider: str | None = None,
        discovery_status: DiscoveryStatus | None = None,
        historical_status: HistoricalStatus | None = None,
    ) -> None:
        """Set only the axes given. ``None`` leaves an axis alone."""
        row = await self._session.get(OriginRow, origin_id)
        if row is None:
            msg = f"no such origin: {origin_id}"
            raise ConfigurationError(msg)
        if retrieval_status is not None:
            row.retrieval_status = retrieval_status.value
        if policy_status is not None:
            row.policy_status = policy_status.value
        if provider is not None:
            row.provider = provider
        if discovery_status is not None:
            row.discovery_status = discovery_status.value
        if historical_status is not None:
            row.historical_status = historical_status.value
        await self._session.flush()

    async def set_summary(self, origin_id: str, summary: RuleSummary) -> None:
        row = await self._session.get(OriginRow, origin_id)
        if row is None:
            msg = f"no such origin: {origin_id}"
            raise ConfigurationError(msg)
        own, counts = summary.own, summary.counts
        row.content_validity = None if summary.content_validity is None else summary.content_validity.value
        row.agent_token = own.token
        row.agent_match = own.match.value
        row.agent_matched_token = own.matched_token
        row.agent_group_lines = list(own.group_lines)
        row.agent_allow = own.allow
        row.agent_disallow = own.disallow
        row.file_allow = None if counts is None else counts.allow
        row.file_disallow = None if counts is None else counts.disallow
        row.file_sitemaps = None if counts is None else counts.sitemaps
        row.file_groups = None if counts is None else counts.groups
        await self._session.flush()

    async def add_discovered_hosts(self, origin_id: str, hosts: Sequence[DiscoveredHost]) -> None:
        for host in hosts:
            self._session.add(
                DiscoveredHostRow(
                    origin_id=origin_id,
                    host=host.host,
                    source=host.source.value,
                    evidence=host.evidence,
                    discovered_at=host.discovered_at,
                    confidence=host.confidence,
                    payload=to_jsonable(host),
                )
            )
        await self._session.flush()

    async def list_discovered_hosts(self, origin_id: str) -> tuple[DiscoveredHost, ...]:
        statement = (
            select(DiscoveredHostRow)
            .where(DiscoveredHostRow.origin_id == origin_id)
            .order_by(DiscoveredHostRow.host, DiscoveredHostRow.source)
        )
        rows = (await self._session.scalars(statement)).all()
        return tuple(from_jsonable(DiscoveredHost, row.payload) for row in rows)

    async def add_snapshots(self, origin_id: str, snapshots: Sequence[StoredSnapshot]) -> None:
        for snapshot in snapshots:
            self._session.add(
                HistorySnapshotRow(
                    origin_id=origin_id,
                    archive=snapshot.ref.archive,
                    captured_at=snapshot.ref.timestamp,
                    original_url=snapshot.ref.original_url,
                    digest=snapshot.ref.digest,
                    raw_sha256=snapshot.raw_sha256,
                    error=snapshot.error,
                    payload=to_jsonable(snapshot),
                )
            )
        await self._session.flush()

    async def list_snapshots(self, origin_id: str) -> tuple[StoredSnapshot, ...]:
        statement = (
            select(HistorySnapshotRow)
            .where(HistorySnapshotRow.origin_id == origin_id)
            .order_by(HistorySnapshotRow.captured_at, HistorySnapshotRow.archive, HistorySnapshotRow.id)
        )
        rows = (await self._session.scalars(statement)).all()
        return tuple(from_jsonable(StoredSnapshot, row.payload) for row in rows)

    async def add_resources(self, origin_id: str, resources: Sequence[RobotsResourceRef]) -> None:
        for index, resource in enumerate(resources):
            self._session.add(
                RobotsResourceRow(
                    resource_id=f"{origin_id}-r{index}",
                    origin_id=origin_id,
                    url=resource.url,
                    kind=resource.kind.value,
                    payload=to_jsonable(resource),
                )
            )
        await self._session.flush()

    async def list_resources(self, origin_id: str) -> tuple[RobotsResourceRef, ...]:
        statement = (
            select(RobotsResourceRow)
            .where(RobotsResourceRow.origin_id == origin_id)
            .order_by(RobotsResourceRow.resource_id)
        )
        rows = (await self._session.scalars(statement)).all()
        return tuple(from_jsonable(RobotsResourceRef, row.payload) for row in rows)


# --------------------------------------------------------------------------- #
# Attempts
# --------------------------------------------------------------------------- #


class SqlAttemptRepository:
    """Attempts are append-only. Nothing here updates a row."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, attempt: AttemptRecord) -> None:
        execution = attempt.execution
        body = execution.body
        stripped = dataclasses.replace(execution, body=None)

        row = RetrievalAttemptRow(
            attempt_id=attempt.attempt_id,
            origin_id=attempt.origin_id,
            resource_id=None,
            origin_key=attempt.resource.origin.key,
            sequence=attempt.sequence,
            adapter=execution.adapter.value,
            adapter_version=execution.adapter_version,
            profile=execution.profile,
            status=execution.status.value,
            http_status=execution.http_status,
            requested_url=execution.requested_url,
            final_url=execution.final_url,
            started_at=execution.started_at,
            finished_at=execution.finished_at,
            total_ms=execution.timing.total_ms,
            redirect_count=execution.redirect_count,
            raw_sha256=None if body is None else body.sha256,
            error_class=execution.error_class,
            resource=to_jsonable(attempt.resource),
            execution=to_jsonable(stripped),
        )
        self._session.add(row)

        for hop in execution.redirect_chain:
            self._session.add(
                RedirectHopRow(
                    attempt_id=attempt.attempt_id,
                    hop_index=hop.index,
                    url=hop.url,
                    status=hop.status,
                    location=hop.location,
                    resolved_ip=hop.resolved_ip,
                    elapsed_ms=hop.elapsed_ms,
                    policy_checked=hop.policy_checked,
                    ssrf_checked=hop.ssrf_checked,
                )
            )
        await self._session.flush()

    async def _to_record(self, row: RetrievalAttemptRow) -> AttemptRecord:
        execution = from_jsonable(AdapterExecution, row.execution)
        if row.raw_sha256 is not None:
            document = await self._session.get(RawDocumentRow, row.raw_sha256)
            if document is not None:
                execution = dataclasses.replace(
                    execution,
                    body=RawBody(
                        content=document.content,
                        sha256=document.sha256,
                        truncated=document.truncated,
                        declared_length=document.declared_length,
                    ),
                )
        return AttemptRecord(
            attempt_id=row.attempt_id,
            origin_id=row.origin_id,
            resource=from_jsonable(RobotsResourceRef, row.resource),
            execution=execution,
            sequence=row.sequence,
        )

    async def list_for_origin(self, origin_id: str) -> tuple[AttemptRecord, ...]:
        statement = (
            select(RetrievalAttemptRow)
            .where(RetrievalAttemptRow.origin_id == origin_id)
            .order_by(RetrievalAttemptRow.sequence)
        )
        rows = (await self._session.scalars(statement)).all()
        return tuple([await self._to_record(row) for row in rows])

    async def latest_successful(self, origin_id: str) -> AttemptRecord | None:
        statement = (
            select(RetrievalAttemptRow)
            .where(
                RetrievalAttemptRow.origin_id == origin_id,
                RetrievalAttemptRow.status.in_(
                    [RetrievalStatus.SUCCESS.value, RetrievalStatus.REDIRECTED_SUCCESS.value]
                ),
            )
            .order_by(RetrievalAttemptRow.sequence.desc())
        )
        row = (await self._session.scalars(statement)).first()
        return None if row is None else await self._to_record(row)

    async def find_fresh(self, origin_key: str, *, not_older_than: datetime) -> AttemptRecord | None:
        statement = (
            select(RetrievalAttemptRow)
            .where(
                RetrievalAttemptRow.origin_key == origin_key,
                RetrievalAttemptRow.finished_at >= not_older_than,
                RetrievalAttemptRow.status.in_(sorted(_FRESH_STATUSES)),
            )
            .order_by(RetrievalAttemptRow.finished_at.desc())
        )
        row = (await self._session.scalars(statement)).first()
        return None if row is None else await self._to_record(row)


# --------------------------------------------------------------------------- #
# Raw documents
# --------------------------------------------------------------------------- #


class SqlRawDocumentRepository:
    """Content-addressed and immutable. A second ``put`` of the same bytes is a no-op."""

    def __init__(self, session: AsyncSession, clock: Clock) -> None:
        self._session = session
        self._clock = clock

    async def put(self, body: RawBody) -> str:
        existing = await self._session.get(RawDocumentRow, body.sha256)
        if existing is not None:
            return existing.sha256
        self._session.add(
            RawDocumentRow(
                sha256=body.sha256,
                content=body.content,
                byte_length=body.length,
                truncated=body.truncated,
                declared_length=body.declared_length,
                first_seen_at=self._clock.now(),
            )
        )
        await self._session.flush()
        return body.sha256

    async def get(self, sha256: str) -> RawBody | None:
        row = await self._session.get(RawDocumentRow, sha256)
        if row is None:
            return None
        return RawBody(
            content=row.content,
            sha256=row.sha256,
            truncated=row.truncated,
            declared_length=row.declared_length,
        )

    async def stream(self, sha256: str) -> AsyncIterator[bytes]:
        body = await self.get(sha256)
        if body is None:
            return
        for start in range(0, len(body.content), STREAM_CHUNK):
            yield body.content[start : start + STREAM_CHUNK]


# --------------------------------------------------------------------------- #
# Analyses
# --------------------------------------------------------------------------- #


class SqlAnalysisRepository:
    """One row per ``(document, parser version)``.

    A parser fix never overwrites the analysis a report was built on: it adds a
    row, and ``documents_needing_reparse`` finds what the new version has not
    seen yet.
    """

    def __init__(self, session: AsyncSession, clock: Clock) -> None:
        self._session = session
        self._clock = clock

    async def put_parse_result(self, raw_sha256: str, result: ParseResult) -> None:
        existing = await self._session.get(ParseResultRow, (raw_sha256, result.parser_version))
        document: dict[str, Any] = to_jsonable(result)
        if existing is not None:
            existing.document = document
            existing.line_count = result.line_count
            existing.group_count = len(result.groups)
            existing.warning_count = len(result.warnings)
            existing.has_managed_section = result.has_managed_section
        else:
            self._session.add(
                ParseResultRow(
                    raw_sha256=raw_sha256,
                    parser_version=result.parser_version,
                    created_at=self._clock.now(),
                    document=document,
                    line_count=result.line_count,
                    group_count=len(result.groups),
                    warning_count=len(result.warnings),
                    has_managed_section=result.has_managed_section,
                )
            )
        await self._session.flush()

    async def get_parse_result(self, raw_sha256: str, parser_version: str) -> ParseResult | None:
        row = await self._session.get(ParseResultRow, (raw_sha256, parser_version))
        return None if row is None else from_jsonable(ParseResult, row.document)

    async def documents_needing_reparse(self, parser_version: str, *, limit: int = 500) -> tuple[str, ...]:
        parsed = select(ParseResultRow.raw_sha256).where(ParseResultRow.parser_version == parser_version)
        statement = (
            select(RawDocumentRow.sha256)
            .where(RawDocumentRow.sha256.not_in(parsed))
            .order_by(RawDocumentRow.first_seen_at)
            .limit(limit)
        )
        return tuple((await self._session.scalars(statement)).all())

    # -- the projection (Stage 9a, ADR 0021) ------------------------------- #

    async def put_origin_projection(self, origin_id: str, projection: AnalysisProjection) -> None:
        """Replace, never patch: delete this origin's rows, then write the new set.

        A reanalysis under a newer parser must not leave a rule from the old
        analysis behind, and patching row by row is how that happens.

        The rows are written with one bulk ``INSERT`` per table rather than one
        ORM object each (T1, Stage 10): a large robots.txt has thousands of
        rules, and building, tracking and flushing an object per rule was most
        of a run's time. The values are the same; the statements run in the
        caller's transaction, so a rollback still leaves nothing behind.
        """
        # Pending rows of this transaction first (the origin the projection
        # belongs to): the bulk statements below do not go through the flush.
        await self._session.flush()
        for table in (OriginGroupRow, OriginRuleRow, OriginBotPolicyRow, OriginFindingRow):
            await self._session.execute(delete(table).where(table.origin_id == origin_id))
        profile = projection.profile
        groups = [
            {
                "origin_id": origin_id,
                "analysis_profile": profile,
                "group_index": group.group_index,
                "start_line": group.start_line,
                "tokens": list(group.tokens),
                "rule_count": group.rule_count,
                "crawl_delays": [[line, value] for line, value in group.crawl_delays],
                "merged_from": list(group.merged_from),
            }
            for group in projection.groups
        ]
        rules = [
            {
                "origin_id": origin_id,
                "analysis_profile": profile,
                **dataclasses.asdict(rule),
                "applies_to": list(rule.applies_to),
                "conflicts_with_lines": list(rule.conflicts_with_lines),
            }
            for rule in projection.rules
        ]
        bots = [
            {
                "origin_id": origin_id,
                "analysis_profile": profile,
                **dataclasses.asdict(bot),
                "group_lines": list(bot.group_lines),
            }
            for bot in projection.bots
        ]
        findings = [
            {
                "origin_id": origin_id,
                "analysis_profile": profile,
                "code": finding.code,
                "severity": finding.severity,
                "message": finding.message,
                "line": finding.line,
                "lines": list(finding.lines),
            }
            for finding in projection.findings
        ]
        # In this order, so ``id`` (which orders findings on read) follows the projection's order.
        for table, rows in (
            (OriginGroupRow, groups),
            (OriginRuleRow, rules),
            (OriginBotPolicyRow, bots),
            (OriginFindingRow, findings),
        ):
            if rows:
                await self._session.execute(insert(table), rows)

    async def get_origin_projection(self, origin_id: str) -> AnalysisProjection | None:
        groups = (
            await self._session.scalars(
                select(OriginGroupRow)
                .where(OriginGroupRow.origin_id == origin_id)
                .order_by(OriginGroupRow.group_index)
            )
        ).all()
        rules = (
            await self._session.scalars(
                select(OriginRuleRow).where(OriginRuleRow.origin_id == origin_id).order_by(OriginRuleRow.line)
            )
        ).all()
        bots = (
            await self._session.scalars(
                select(OriginBotPolicyRow)
                .where(OriginBotPolicyRow.origin_id == origin_id)
                .order_by(OriginBotPolicyRow.token)
            )
        ).all()
        findings = (
            await self._session.scalars(
                select(OriginFindingRow)
                .where(OriginFindingRow.origin_id == origin_id)
                .order_by(OriginFindingRow.id)
            )
        ).all()
        if not (groups or rules or bots or findings):
            return None
        profiles = [
            *(row.analysis_profile for row in groups),
            *(row.analysis_profile for row in rules),
            *(row.analysis_profile for row in bots),
            *(row.analysis_profile for row in findings),
        ]
        return AnalysisProjection(
            profile=profiles[0],
            groups=tuple(
                GroupRecord(
                    group_index=row.group_index,
                    start_line=row.start_line,
                    tokens=tuple(row.tokens),
                    rule_count=row.rule_count,
                    crawl_delays=tuple((int(line), str(value)) for line, value in row.crawl_delays),
                    merged_from=tuple(row.merged_from),
                )
                for row in groups
            ),
            rules=tuple(_rule_record(row) for row in rules),
            bots=tuple(_bot_record(row) for row in bots),
            findings=tuple(
                FindingRecord(
                    code=row.code,
                    severity=row.severity,
                    message=row.message,
                    line=row.line,
                    lines=tuple(row.lines),
                )
                for row in findings
            ),
        )

    async def origins_with_bot_verdict(self, run_id: str, token: str, verdict: str) -> tuple[str, ...]:
        statement = (
            select(OriginBotPolicyRow.origin_id)
            .join(OriginRow, OriginRow.origin_id == OriginBotPolicyRow.origin_id)
            .where(
                OriginRow.run_id == run_id,
                OriginBotPolicyRow.token == token,
                OriginBotPolicyRow.verdict == verdict,
            )
            .order_by(OriginBotPolicyRow.origin_id)
        )
        return tuple((await self._session.scalars(statement)).all())


def _rule_record(row: OriginRuleRow) -> RuleRecord:
    return RuleRecord(
        line=row.line,
        allow=row.allow,
        pattern=row.pattern,
        normalized_pattern=row.normalized_pattern,
        pattern_kind=row.pattern_kind,
        specificity=row.specificity,
        applies_to=tuple(row.applies_to),
        meaning=row.meaning,
        matching=row.matching,
        beaten_by_line=row.beaten_by_line,
        shadowed=row.shadowed,
        redundant=row.redundant,
        unreachable=row.unreachable,
        conflicts_with_lines=tuple(row.conflicts_with_lines),
        explanation=row.explanation,
    )


def _bot_record(row: OriginBotPolicyRow) -> BotPolicyRecord:
    return BotPolicyRecord(
        token=row.token,
        operator=row.operator,
        purpose=row.purpose,
        catalogue_verified=row.catalogue_verified,
        profile=row.profile,
        verdict=row.verdict,
        selection_source=row.selection_source,
        group_lines=tuple(row.group_lines),
        effective_crawl_delay=row.effective_crawl_delay,
        named_in_file=row.named_in_file,
        content_signal_search=row.content_signal_search,
        content_signal_ai_input=row.content_signal_ai_input,
        content_signal_ai_train=row.content_signal_ai_train,
    )


# --------------------------------------------------------------------------- #
# Paging helper
# --------------------------------------------------------------------------- #


def _cut[R](
    rows: Sequence[R],
    limit: int,
    key: Callable[[R], tuple[str, ...]],
) -> tuple[Sequence[R], str | None]:
    """Trim the look-ahead row and build the next cursor from the last kept row.

    One row beyond ``limit`` is fetched so "is there a next page?" is answered
    by fact rather than by returning a cursor that leads nowhere.
    """
    if len(rows) <= limit:
        return rows, None
    kept = rows[:limit]
    return kept, encode_cursor(*key(kept[-1]))
