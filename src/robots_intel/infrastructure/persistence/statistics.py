"""Read-only aggregate queries for the dashboard's overview and cross-run pages (ADR 0028).

Every figure the dashboard shows beside a run comes from here, computed from the
tables the workers and use cases already write: ``origins``, ``retrieval_attempts``,
``origin_bot_policies``, ``analysis_runs``, ``jobs`` and ``exports``. Nothing here
writes, and nothing here makes a request to any website.

A count is a count of stored rows. An origin is one row of one run, so the same
host analysed in two runs counts twice in ``origins_total`` and once in
``distinct_hosts``; the pages say which they show.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from robots_intel.domain.robots.identity import retrieval_outcome
from robots_intel.domain.status import BotVerdict, RetrievalStatus, RunState
from robots_intel.infrastructure.persistence.tables import (
    AnalysisRunRow,
    ExportRow,
    JobRow,
    OriginBotPolicyRow,
    OriginRow,
    RetrievalAttemptRow,
)

__all__ = [
    "AttentionGroup",
    "BotVerdictCounts",
    "Breakdown",
    "DailyActivity",
    "ExportSummary",
    "OriginListing",
    "OriginSummary",
    "PlatformSummary",
    "RecentAttempt",
    "SqlStatistics",
]

ANSWERED_OK: Final = frozenset({RetrievalStatus.SUCCESS.value, RetrievalStatus.REDIRECTED_SUCCESS.value})
"""A robots.txt body was received."""
NO_FILE: Final = frozenset({RetrievalStatus.NOT_FOUND.value})
"""The origin answered that there is no robots.txt: a result, not a failure."""
CHALLENGE: Final = RetrievalStatus.CHALLENGE_DETECTED.value
NO_PROVIDER: Final = frozenset({"none"})
RESTRICTIVE: Final = (BotVerdict.FULLY_BLOCKED.value, BotVerdict.PARTIALLY_BLOCKED.value)
ACTIVE_RUNS: Final = (RunState.PENDING.value, RunState.RUNNING.value)
FINISHED_RUNS: Final = (RunState.COMPLETED.value, RunState.COMPLETED_WITH_FAILURES.value)
MAX_PAGE: Final = 200


@dataclass(frozen=True, slots=True)
class PlatformSummary:
    """The overview's headline figures."""

    origins_total: int
    origins_finished: int
    distinct_hosts: int
    retrieval_ok: int
    robots_missing: int
    retrieval_failed: int
    fully_disallowed: int
    restricted: int
    challenges_total: int
    challenges_cloudflare: int
    other_firewall: int
    runs_total: int
    runs_active: int
    runs_finished: int
    jobs_pending: int
    jobs_running: int
    jobs_failed: int
    exports_total: int
    attempts_total: int

    @property
    def success_rate(self) -> float | None:
        """Share of finished origins whose robots.txt answered (a body, or a clear 404)."""
        if not self.origins_finished:
            return None
        return (self.retrieval_ok + self.robots_missing) / self.origins_finished


@dataclass(frozen=True, slots=True)
class Breakdown:
    """Counts by status, policy, provider, adapter and HTTP status."""

    retrieval: tuple[tuple[str, int], ...]
    policy: tuple[tuple[str, int], ...]
    provider: tuple[tuple[str, int], ...]
    http_status: tuple[tuple[str, int], ...]
    adapters: tuple[tuple[str, int, float], ...]
    """``(adapter, attempts, mean milliseconds)``."""


@dataclass(frozen=True, slots=True)
class AttentionGroup:
    """Origins that share one unreadable retrieval status, with a few of them named."""

    status: str
    count: int
    examples: tuple[tuple[str, str], ...]
    """``(origin_id, host)`` of the most recent few."""


@dataclass(frozen=True, slots=True)
class DailyActivity:
    day: date
    attempts: int
    answered: int
    failed: int


@dataclass(frozen=True, slots=True)
class RecentAttempt:
    origin_id: str
    run_id: str
    host: str
    robots_url: str
    adapter: str
    status: str
    http_status: int | None
    finished_at: datetime
    total_ms: float
    error_class: str | None
    error_detail: str | None


@dataclass(frozen=True, slots=True)
class OriginSummary:
    """One origin row as the Results page lists it, with its latest attempt."""

    origin_id: str
    run_id: str
    host: str
    robots_url: str
    retrieval_status: str | None
    policy_status: str | None
    provider: str | None
    source: str
    http_status: int | None
    retrieved_at: datetime | None
    total_ms: float | None
    fully_blocked: int
    partially_blocked: int
    bot_verdict: str | None
    """The chosen bot's verdict, when the page was asked about one bot."""
    content_validity: str | None = None
    agent_match: str | None = None
    """Our crawler's group match (ADR 0035): matched, wildcard, no_match, not_applicable; ``None``
    when not recorded (an origin stored before the summary existed)."""
    agent_allow: int | None = None
    agent_disallow: int | None = None
    file_allow: int | None = None
    file_disallow: int | None = None
    file_sitemaps: int | None = None

    @property
    def retrieval_outcome(self) -> str:
        """``retrieved``, ``empty`` or the retrieval status; never changed by the group match."""
        return retrieval_outcome(self.retrieval_status, self.content_validity)

    @property
    def robots_available(self) -> str:
        """``yes`` (a body), ``no`` (the origin said there is none), ``unknown`` or ``pending``."""
        if self.retrieval_status is None:
            return "pending"
        if self.retrieval_status in ANSWERED_OK:
            return "yes"
        if self.retrieval_status in NO_FILE:
            return "no"
        return "unknown"


@dataclass(frozen=True, slots=True)
class OriginListing:
    items: tuple[OriginSummary, ...]
    total: int
    offset: int
    limit: int

    @property
    def next_offset(self) -> int | None:
        return self.offset + self.limit if self.offset + self.limit < self.total else None

    @property
    def previous_offset(self) -> int | None:
        return max(0, self.offset - self.limit) if self.offset else None


@dataclass(frozen=True, slots=True)
class BotVerdictCounts:
    token: str
    operator: str
    purpose: str
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    def count(self, verdict: str) -> int:
        return self.counts.get(verdict, 0)


@dataclass(frozen=True, slots=True)
class ExportSummary:
    export_id: str
    run_id: str
    report_format: str
    created_at: datetime
    size_bytes: int | None
    options: dict[str, Any]


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _source(provenance: object) -> str:
    if isinstance(provenance, dict):
        value = provenance.get("source")
        if isinstance(value, str):
            return value
    return ""


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class SqlStatistics:
    """Aggregates over stored results, one short read-only session per call."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory

    async def summary(self) -> PlatformSummary:
        async with self._sessions() as session:
            origins = (
                await session.execute(
                    select(
                        func.count(),
                        func.count(OriginRow.retrieval_status),
                        func.count(func.distinct(OriginRow.origin_key)),
                        func.sum(case((OriginRow.retrieval_status.in_(ANSWERED_OK), 1), else_=0)),
                        func.sum(case((OriginRow.retrieval_status.in_(NO_FILE), 1), else_=0)),
                        func.sum(case((OriginRow.policy_status == "full_disallow", 1), else_=0)),
                        func.sum(case((OriginRow.retrieval_status == CHALLENGE, 1), else_=0)),
                        func.sum(
                            case(
                                (
                                    and_(
                                        OriginRow.retrieval_status == CHALLENGE,
                                        OriginRow.provider == "cloudflare",
                                    ),
                                    1,
                                ),
                                else_=0,
                            )
                        ),
                        func.sum(
                            case(
                                (
                                    and_(
                                        OriginRow.provider.is_not(None),
                                        OriginRow.provider.not_in(("none", "cloudflare")),
                                    ),
                                    1,
                                ),
                                else_=0,
                            )
                        ),
                    )
                )
            ).one()
            restricted = await session.scalar(
                select(func.count(func.distinct(OriginBotPolicyRow.origin_id))).where(
                    OriginBotPolicyRow.verdict.in_(RESTRICTIVE)
                )
            )
            runs = dict(
                (
                    await session.execute(
                        select(AnalysisRunRow.state, func.count()).group_by(AnalysisRunRow.state)
                    )
                ).all()
            )
            jobs = dict(
                (await session.execute(select(JobRow.state, func.count()).group_by(JobRow.state))).all()
            )
            exports = await session.scalar(select(func.count()).select_from(ExportRow))
            attempts = await session.scalar(select(func.count()).select_from(RetrievalAttemptRow))
        total, finished, distinct, ok, missing, disallowed, challenges, cloudflare, firewall = (
            int(v or 0) for v in origins
        )
        return PlatformSummary(
            origins_total=total,
            origins_finished=finished,
            distinct_hosts=distinct,
            retrieval_ok=ok,
            robots_missing=missing,
            retrieval_failed=finished - ok - missing,
            fully_disallowed=disallowed,
            restricted=int(restricted or 0),
            challenges_total=challenges,
            challenges_cloudflare=cloudflare,
            other_firewall=firewall,
            runs_total=sum(runs.values()),
            runs_active=sum(runs.get(s, 0) for s in ACTIVE_RUNS),
            runs_finished=sum(runs.get(s, 0) for s in FINISHED_RUNS),
            jobs_pending=jobs.get("pending", 0),
            jobs_running=jobs.get("leased", 0),
            jobs_failed=jobs.get("failed", 0),
            exports_total=int(exports or 0),
            attempts_total=int(attempts or 0),
        )

    async def breakdown(self, *, run_id: str | None = None) -> Breakdown:
        """Counts across every run, or across one run's origins and attempts."""
        origin_scope: list[Any] = [OriginRow.run_id == run_id] if run_id else []
        attempt_scope: list[Any] = (
            [RetrievalAttemptRow.origin_id.in_(select(OriginRow.origin_id).where(OriginRow.run_id == run_id))]
            if run_id
            else []
        )
        async with self._sessions() as session:

            async def grouped(column: Any, scope: list[Any]) -> tuple[tuple[str, int], ...]:
                rows = await session.execute(
                    select(column, func.count())
                    .where(column.is_not(None), *scope)
                    .group_by(column)
                    .order_by(column)
                )
                return tuple((str(value), int(count)) for value, count in rows.all())

            retrieval = await grouped(OriginRow.retrieval_status, origin_scope)
            policy = await grouped(OriginRow.policy_status, origin_scope)
            provider = await grouped(OriginRow.provider, origin_scope)
            http = await grouped(RetrievalAttemptRow.http_status, attempt_scope)
            adapters = await session.execute(
                select(RetrievalAttemptRow.adapter, func.count(), func.avg(RetrievalAttemptRow.total_ms))
                .where(*attempt_scope)
                .group_by(RetrievalAttemptRow.adapter)
                .order_by(RetrievalAttemptRow.adapter)
            )
            adapter_rows = tuple((str(a), int(n), float(ms or 0.0)) for a, n, ms in adapters.all())
        return Breakdown(
            retrieval=retrieval, policy=policy, provider=provider, http_status=http, adapters=adapter_rows
        )

    async def needs_attention(self, *, hosts_per_group: int = 5) -> tuple[AttentionGroup, ...]:
        """Origins whose robots.txt could not be read, grouped by why, most frequent first.

        Two bounded queries: the count per status, and at most ``hosts_per_group`` of the newest
        origins per status (a window function), so the page never loads every failed origin.
        """
        unreadable = (
            OriginRow.retrieval_status.is_not(None),
            OriginRow.retrieval_status.not_in(ANSWERED_OK | NO_FILE),
        )
        ranked = (
            select(
                OriginRow.retrieval_status.label("status"),
                OriginRow.origin_id.label("origin_id"),
                func.coalesce(OriginRow.display_host, OriginRow.host).label("host"),
                func.row_number()
                .over(partition_by=OriginRow.retrieval_status, order_by=OriginRow.origin_id.desc())
                .label("rank"),
            )
            .where(*unreadable)
            .subquery()
        )
        async with self._sessions() as session:
            counted = (
                await session.execute(
                    select(OriginRow.retrieval_status, func.count())
                    .where(*unreadable)
                    .group_by(OriginRow.retrieval_status)
                )
            ).all()
            examples = (
                await session.execute(
                    select(ranked.c.status, ranked.c.origin_id, ranked.c.host)
                    .where(ranked.c.rank <= hosts_per_group)
                    .order_by(ranked.c.status, ranked.c.rank)
                )
            ).all()
        counts = {str(status): int(n) for status, n in counted}
        named: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for status, origin_id, host in examples:
            named[str(status)].append((origin_id, host))
        return tuple(
            AttentionGroup(status=status, count=counts[status], examples=tuple(named[status]))
            for status in sorted(counts, key=lambda s: (-counts[s], s))
        )

    async def runs_in_flight(self) -> int:
        async with self._sessions() as session:
            found = await session.scalar(
                select(func.count()).select_from(AnalysisRunRow).where(AnalysisRunRow.state.in_(ACTIVE_RUNS))
            )
        return int(found or 0)

    async def daily_activity(self, *, now: datetime, days: int = 14) -> tuple[DailyActivity, ...]:
        """Attempts per UTC day for the last ``days`` days, oldest first; empty days included."""
        start = (now.astimezone(UTC) - timedelta(days=days - 1)).date()
        since = datetime(start.year, start.month, start.day, tzinfo=UTC)
        async with self._sessions() as session:
            rows = await session.execute(
                select(RetrievalAttemptRow.finished_at, RetrievalAttemptRow.status).where(
                    RetrievalAttemptRow.finished_at >= since
                )
            )
            found = rows.all()
        per_day: dict[date, list[int]] = defaultdict(lambda: [0, 0, 0])
        for finished_at, status in found:
            bucket = per_day[_as_utc(finished_at).date()]
            bucket[0] += 1
            if status in ANSWERED_OK or status in NO_FILE:
                bucket[1] += 1
            else:
                bucket[2] += 1
        return tuple(
            DailyActivity(day=day, attempts=c[0], answered=c[1], failed=c[2])
            for day in (start + timedelta(days=i) for i in range(days))
            for c in (per_day.get(day, [0, 0, 0]),)
        )

    async def recent_attempts(
        self, *, limit: int = 10, failures_only: bool = False
    ) -> tuple[RecentAttempt, ...]:
        statement = (
            select(RetrievalAttemptRow, OriginRow.run_id, OriginRow.display_host, OriginRow.host)
            .join(OriginRow, OriginRow.origin_id == RetrievalAttemptRow.origin_id)
            .order_by(RetrievalAttemptRow.finished_at.desc(), RetrievalAttemptRow.attempt_id.desc())
            .limit(min(limit, MAX_PAGE))
        )
        if failures_only:
            statement = statement.where(RetrievalAttemptRow.status.not_in(ANSWERED_OK | NO_FILE))
        async with self._sessions() as session:
            rows = (await session.execute(statement)).all()
        out: list[RecentAttempt] = []
        for attempt, run_id, display_host, host in rows:
            execution = attempt.execution if isinstance(attempt.execution, dict) else {}
            detail = execution.get("error_detail")
            out.append(
                RecentAttempt(
                    origin_id=attempt.origin_id,
                    run_id=run_id,
                    host=display_host or host,
                    robots_url=attempt.requested_url,
                    adapter=attempt.adapter,
                    status=attempt.status,
                    http_status=attempt.http_status,
                    finished_at=_as_utc(attempt.finished_at),
                    total_ms=attempt.total_ms,
                    error_class=attempt.error_class,
                    error_detail=detail if isinstance(detail, str) else None,
                )
            )
        return tuple(out)

    async def list_origins(
        self,
        *,
        search: str | None = None,
        run_id: str | None = None,
        retrieval_status: str | None = None,
        policy_status: str | None = None,
        provider: str | None = None,
        bot: str | None = None,
        bot_verdict: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> OriginListing:
        """Origins across every run, newest first, each with its latest attempt."""
        limit = max(1, min(limit, MAX_PAGE))
        offset = max(0, offset)
        latest = (
            select(
                RetrievalAttemptRow.origin_id.label("origin_id"),
                func.max(RetrievalAttemptRow.sequence).label("sequence"),
            )
            .group_by(RetrievalAttemptRow.origin_id)
            .subquery()
        )
        last = (
            select(
                RetrievalAttemptRow.origin_id.label("origin_id"),
                RetrievalAttemptRow.http_status.label("http_status"),
                RetrievalAttemptRow.finished_at.label("finished_at"),
                RetrievalAttemptRow.total_ms.label("total_ms"),
            )
            .join(
                latest,
                and_(
                    latest.c.origin_id == RetrievalAttemptRow.origin_id,
                    latest.c.sequence == RetrievalAttemptRow.sequence,
                ),
            )
            .subquery()
        )
        verdicts = (
            select(
                OriginBotPolicyRow.origin_id.label("origin_id"),
                func.sum(
                    case((OriginBotPolicyRow.verdict == BotVerdict.FULLY_BLOCKED.value, 1), else_=0)
                ).label("fully"),
                func.sum(
                    case((OriginBotPolicyRow.verdict == BotVerdict.PARTIALLY_BLOCKED.value, 1), else_=0)
                ).label("partially"),
            )
            .group_by(OriginBotPolicyRow.origin_id)
            .subquery()
        )
        chosen = (
            select(
                OriginBotPolicyRow.origin_id.label("origin_id"), OriginBotPolicyRow.verdict.label("verdict")
            )
            .where(OriginBotPolicyRow.token == (bot or ""))
            .subquery()
        )
        conditions: list[Any] = []
        if search:
            pattern = _like(search.strip()[:200])
            conditions.append(
                or_(
                    OriginRow.host.like(pattern, escape="\\"),
                    OriginRow.display_host.like(pattern, escape="\\"),
                    OriginRow.origin_key.like(pattern, escape="\\"),
                )
            )
        if run_id:
            conditions.append(OriginRow.run_id == run_id)
        if retrieval_status:
            conditions.append(OriginRow.retrieval_status == retrieval_status)
        if policy_status:
            conditions.append(OriginRow.policy_status == policy_status)
        if provider:
            conditions.append(OriginRow.provider == provider)
        if bot and bot_verdict:
            conditions.append(chosen.c.verdict == bot_verdict)

        base = (
            select(
                OriginRow,
                last.c.http_status,
                last.c.finished_at,
                last.c.total_ms,
                verdicts.c.fully,
                verdicts.c.partially,
                chosen.c.verdict,
            )
            .outerjoin(last, last.c.origin_id == OriginRow.origin_id)
            .outerjoin(verdicts, verdicts.c.origin_id == OriginRow.origin_id)
            .outerjoin(chosen, chosen.c.origin_id == OriginRow.origin_id)
            .where(*conditions)
        )
        async with self._sessions() as session:
            total = await session.scalar(select(func.count()).select_from(base.subquery()))
            rows = await session.execute(
                base.order_by(OriginRow.origin_id.desc()).offset(offset).limit(limit)
            )
            found = rows.all()
        items = tuple(
            OriginSummary(
                origin_id=row.origin_id,
                run_id=row.run_id,
                host=row.display_host or row.host,
                robots_url=f"{row.origin_key}/robots.txt",
                retrieval_status=row.retrieval_status,
                policy_status=row.policy_status,
                provider=row.provider,
                source=_source(row.provenance),
                http_status=http_status,
                retrieved_at=_as_utc(finished_at) if finished_at is not None else None,
                total_ms=total_ms,
                fully_blocked=int(fully or 0),
                partially_blocked=int(partially or 0),
                bot_verdict=verdict if bot else None,
                content_validity=row.content_validity,
                agent_match=row.agent_match,
                agent_allow=row.agent_allow,
                agent_disallow=row.agent_disallow,
                file_allow=row.file_allow,
                file_disallow=row.file_disallow,
                file_sitemaps=row.file_sitemaps,
            )
            for row, http_status, finished_at, total_ms, fully, partially, verdict in found
        )
        return OriginListing(items=items, total=int(total or 0), offset=offset, limit=limit)

    async def bot_verdicts(self) -> tuple[BotVerdictCounts, ...]:
        """Per catalogued bot, how many analysed origins gave each verdict, in catalogue order."""
        statement = select(
            OriginBotPolicyRow.token,
            OriginBotPolicyRow.operator,
            OriginBotPolicyRow.purpose,
            OriginBotPolicyRow.verdict,
            func.count(func.distinct(OriginBotPolicyRow.origin_id)),
            func.min(OriginBotPolicyRow.id),
        ).group_by(
            OriginBotPolicyRow.token,
            OriginBotPolicyRow.operator,
            OriginBotPolicyRow.purpose,
            OriginBotPolicyRow.verdict,
        )
        async with self._sessions() as session:
            rows = (await session.execute(statement)).all()
        order: dict[str, int] = {}
        bots: dict[str, BotVerdictCounts] = {}
        for token, operator, purpose, verdict, count, first in rows:
            entry = bots.setdefault(token, BotVerdictCounts(token=token, operator=operator, purpose=purpose))
            entry.counts[verdict] = entry.counts.get(verdict, 0) + int(count)
            order[token] = min(order.get(token, first), first)
        return tuple(sorted(bots.values(), key=lambda b: order[b.token]))

    async def exports(self, *, limit: int = 100) -> tuple[ExportSummary, ...]:
        statement = (
            select(ExportRow)
            .order_by(ExportRow.created_at.desc(), ExportRow.export_id.desc())
            .limit(min(limit, MAX_PAGE))
        )
        async with self._sessions() as session:
            rows = (await session.scalars(statement)).all()
        return tuple(
            ExportSummary(
                export_id=r.export_id,
                run_id=r.run_id,
                report_format=r.report_format,
                created_at=_as_utc(r.created_at),
                size_bytes=r.size_bytes,
                options=dict(r.options or {}),
            )
            for r in rows
        )
