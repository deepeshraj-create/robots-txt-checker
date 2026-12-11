"""Persistence ports.

Typed repositories behind ``Protocol``s, so the application layer never imports
SQLAlchemy. A ``UnitOfWork`` owns the transaction boundary: a use case opens one,
writes through the repositories it exposes, and commits once.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import Protocol, Self, runtime_checkable

from robots_intel.application.ports.retrieval import AdapterExecution, RawBody
from robots_intel.domain.history.snapshots import StoredSnapshot
from robots_intel.domain.origins.models import DiscoveredHost, Origin, RobotsResourceRef
from robots_intel.domain.robots.identity import RuleSummary
from robots_intel.domain.robots.models import ParseResult
from robots_intel.domain.status import (
    AdapterName,
    DiscoveryStatus,
    EffectivePolicyStatus,
    HistoricalStatus,
    RetrievalStatus,
    RunState,
)
from robots_intel.domain.urls.models import InputProvenance, RejectedInput

__all__ = [
    "AnalysisProjection",
    "AnalysisRepository",
    "AttemptRecord",
    "AttemptRepository",
    "BotPolicyRecord",
    "ExportRecord",
    "ExportRepository",
    "FindingRecord",
    "GroupRecord",
    "OriginRecord",
    "OriginRepository",
    "Page",
    "RawDocumentRepository",
    "RuleRecord",
    "RunRecord",
    "RunRepository",
    "UnitOfWork",
]


@dataclass(frozen=True, slots=True)
class Page[T]:
    """One page of results, with an opaque cursor.

    Cursor paging, not offsets: a run's rows keep arriving while an operator
    reads, and offsets skip or repeat under inserts.
    """

    items: tuple[T, ...]
    next_cursor: str | None
    total: int | None = None


@dataclass(frozen=True, slots=True)
class RunRecord:
    run_id: str
    state: RunState
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    origin_count: int
    completed_count: int
    failed_count: int
    options: str
    """The run's options, serialised, so a run can be explained or repeated."""
    note: str | None = None
    """The operator's free-text note, stored as given (Stage 9b)."""


@dataclass(frozen=True, slots=True)
class OriginRecord:
    origin_id: str
    run_id: str
    origin: Origin
    provenance: InputProvenance
    retrieval_status: RetrievalStatus | None
    policy_status: EffectivePolicyStatus | None
    display_host: str = ""
    """The Unicode form of an IDN host, for reports only.

    ``origin.host`` is always the punycode form, because that is what goes on
    the wire and what must be compared. Empty means the two are the same.
    """
    discovery_status: DiscoveryStatus = DiscoveryStatus.NOT_REQUESTED
    """Set by ``set_statuses`` after discovery; the default until then."""
    historical_status: HistoricalStatus = HistoricalStatus.NOT_REQUESTED
    """Set by ``set_statuses`` after history is collected; the default until then."""
    provider: str | None = None
    """The provider the diagnosis *indicated* (never confirmed), set when stored (Stage 9b)."""
    skipped_adapters: tuple[tuple[AdapterName, str], ...] = ()
    """Rungs the ladder could not use for this origin, with the reason (ADR 0029). A skipped
    rung sent nothing and is never an attempt."""
    summary: RuleSummary | None = None
    """Our crawler's group match and the file's counts (ADR 0035). ``None`` until stored, and on
    an origin stored before this was recorded."""

    @property
    def host_for_display(self) -> str:
        return self.display_host or self.origin.host


@dataclass(frozen=True, slots=True)
class AttemptRecord:
    attempt_id: str
    origin_id: str
    resource: RobotsResourceRef
    execution: AdapterExecution
    sequence: int
    """Position in the adapter ladder, so the escalation path is auditable."""


@dataclass(frozen=True, slots=True)
class ExportRecord:
    """One export file built from a run (Stage 9c, brief §7.7 "ExportRecords").

    ``path`` is where the file was written, for the server only; it is never
    returned to an API caller. ``options`` records what the export was asked
    to include, so the file can be explained later.
    """

    export_id: str
    run_id: str
    report_format: str
    created_at: datetime
    size_bytes: int | None
    path: str
    options: dict[str, object]


@runtime_checkable
class ExportRepository(Protocol):
    async def add(self, export: ExportRecord) -> None: ...

    async def get(self, export_id: str) -> ExportRecord | None: ...

    async def list_for_run(self, run_id: str) -> tuple[ExportRecord, ...]: ...


@runtime_checkable
class RunRepository(Protocol):
    async def create(self, run: RunRecord) -> None: ...

    async def get(self, run_id: str) -> RunRecord | None: ...

    async def list(self, *, cursor: str | None = None, limit: int = 50) -> Page[RunRecord]: ...

    async def set_state(self, run_id: str, state: RunState, *, at: datetime) -> None: ...

    async def add_progress(self, run_id: str, *, succeeded: bool) -> None:
        """Count one stored origin as completed or failed (Stage 9b), so a run's
        progress is readable while it runs."""
        ...

    async def set_counts(self, run_id: str, *, completed: int, failed: int) -> None:
        """Set the final counts when a run closes, from what was stored."""
        ...

    async def record_rejected_inputs(self, run_id: str, rejected: Sequence[RejectedInput]) -> None:
        """Rejected inputs are stored with the run, never dropped."""
        ...

    async def list_rejected_inputs(self, run_id: str) -> tuple[RejectedInput, ...]:
        """Every input the run could not use, so the report can name all of them."""
        ...


@runtime_checkable
class OriginRepository(Protocol):
    async def add_all(self, run_id: str, origins: Sequence[OriginRecord]) -> None: ...

    async def get(self, origin_id: str) -> OriginRecord | None: ...

    async def find_by_key(self, run_id: str, origin_key: str) -> OriginRecord | None: ...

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
        """A run's origins by origin key. Filters (Stage 9b) narrow the page and the
        ``total``; ``bot_verdict`` is ``(token, verdict)`` and reads the projection."""
        ...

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
        """Record what the retrieval concluded. Each axis is set independently.

        Passing ``None`` leaves an axis alone rather than clearing it: the
        statuses are decided by different steps at different times, and one
        step must not erase another's conclusion.
        """
        ...

    async def set_summary(self, origin_id: str, summary: RuleSummary) -> None:
        """Store our crawler's group match and the file's counts (ADR 0035), replacing any earlier one.

        A separate axis from the statuses: it is never read to decide a retrieval status.
        """
        ...

    async def add_discovered_hosts(self, origin_id: str, hosts: Sequence[DiscoveredHost]) -> None: ...

    async def list_discovered_hosts(self, origin_id: str) -> tuple[DiscoveredHost, ...]: ...

    async def add_snapshots(self, origin_id: str, snapshots: Sequence[StoredSnapshot]) -> None:
        """Archived captures kept for this origin (Stage 7c). The bytes are in ``raw_documents``."""
        ...

    async def list_snapshots(self, origin_id: str) -> tuple[StoredSnapshot, ...]:
        """Oldest first."""
        ...

    async def add_resources(self, origin_id: str, resources: Sequence[RobotsResourceRef]) -> None: ...

    async def list_resources(self, origin_id: str) -> tuple[RobotsResourceRef, ...]: ...


@runtime_checkable
class AttemptRepository(Protocol):
    async def add(self, attempt: AttemptRecord) -> None: ...

    async def list_for_origin(self, origin_id: str) -> tuple[AttemptRecord, ...]: ...

    async def latest_successful(self, origin_id: str) -> AttemptRecord | None: ...

    async def find_fresh(self, origin_key: str, *, not_older_than: datetime) -> AttemptRecord | None:
        """The cache lookup: a usable earlier result within its freshness window."""
        ...


@runtime_checkable
class RawDocumentRepository(Protocol):
    """Content-addressed store of raw bytes. Immutable once written."""

    async def put(self, body: RawBody) -> str:
        """Store the bytes and return their SHA-256. Idempotent."""
        ...

    async def get(self, sha256: str) -> RawBody | None: ...

    def stream(self, sha256: str) -> AsyncIterator[bytes]:
        """Stream the bytes, so a large document never has to be held in memory.

        A plain ``def`` returning an async iterator, not an ``async def``: the
        implementation is an async generator, and awaiting it first would defeat
        the point of streaming.
        """
        ...


@dataclass(frozen=True, slots=True)
class GroupRecord:
    """One user-agent group of an origin's robots.txt, as stored for querying."""

    group_index: int
    start_line: int
    tokens: tuple[str, ...]
    rule_count: int
    crawl_delays: tuple[tuple[int, str], ...] = ()
    merged_from: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class RuleRecord:
    """One rule's analysis under one parser profile (Stage 8's ``RuleAnalysis``, flattened)."""

    line: int
    allow: bool
    pattern: str
    normalized_pattern: str
    pattern_kind: str
    specificity: int
    applies_to: tuple[str, ...]
    meaning: str
    matching: str
    beaten_by_line: int | None
    shadowed: bool
    redundant: bool
    unreachable: bool
    conflicts_with_lines: tuple[int, ...]
    explanation: str


@dataclass(frozen=True, slots=True)
class BotPolicyRecord:
    """One catalogued bot's verdict for one origin.

    ``catalogue_verified`` travels with the verdict so no listing can present an
    unverified catalogue entry (open issue 31) as established fact.
    """

    token: str
    operator: str
    purpose: str
    catalogue_verified: bool
    profile: str
    verdict: str
    selection_source: str
    group_lines: tuple[int, ...]
    effective_crawl_delay: float | None
    named_in_file: bool
    content_signal_search: str
    content_signal_ai_input: str
    content_signal_ai_train: str


@dataclass(frozen=True, slots=True)
class FindingRecord:
    """One warning about the file: parse warnings and analysis warnings alike."""

    code: str
    severity: str
    message: str
    line: int | None = None
    lines: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class AnalysisProjection:
    """Everything stored for querying about one origin's analysis (ADR 0021).

    A projection, not the authority: the stored bytes, the stored parse and the
    catalogue reproduce it, which is why it is replaced whole rather than patched.
    """

    profile: str
    groups: tuple[GroupRecord, ...] = ()
    rules: tuple[RuleRecord, ...] = ()
    bots: tuple[BotPolicyRecord, ...] = ()
    findings: tuple[FindingRecord, ...] = ()


@runtime_checkable
class AnalysisRepository(Protocol):
    async def put_parse_result(self, raw_sha256: str, result: ParseResult) -> None:
        """Keyed by ``(raw_sha256, parser_version)``, so a reparse is a new row."""
        ...

    async def get_parse_result(self, raw_sha256: str, parser_version: str) -> ParseResult | None: ...

    async def documents_needing_reparse(self, parser_version: str, *, limit: int = 500) -> tuple[str, ...]:
        """Raw documents with no parse result for this parser version.

        This is what makes a parser fix re-appliable to stored history without
        refetching anything.
        """
        ...

    async def put_origin_projection(self, origin_id: str, projection: AnalysisProjection) -> None:
        """Replace the stored projection of one origin's analysis, whole."""
        ...

    async def get_origin_projection(self, origin_id: str) -> AnalysisProjection | None:
        """``None`` when nothing was projected for this origin (no readable file, or none stored)."""
        ...

    async def origins_with_bot_verdict(self, run_id: str, token: str, verdict: str) -> tuple[str, ...]:
        """Origin ids in a run where a catalogued bot received this verdict.

        The cross-origin query the tables exist for (ADR 0021).
        """
        ...


@runtime_checkable
class UnitOfWork(Protocol):
    """One transaction. Repositories are reached through it, never constructed."""

    runs: RunRepository
    origins: OriginRepository
    attempts: AttemptRepository
    raw_documents: RawDocumentRepository
    analyses: AnalysisRepository
    exports: ExportRepository

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...
