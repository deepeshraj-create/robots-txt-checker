"""The database schema.

Two rules shape it, both recorded in
`ADR 0007 <../../../docs/adr/0007-evidence-storage-and-projections.md>`_:

1. **Raw bytes are stored once, content-addressed.** A robots.txt body lives in
   ``raw_documents`` keyed by its SHA-256. An attempt references the digest; it
   never carries the bytes. Two origins serving an identical file share one row,
   and a re-analysis reads the same bytes the original report was built from.
2. **The evidence document is authoritative; columns are projections.** An
   attempt's full ``AdapterExecution`` is stored as one JSON document, exactly
   as the adapter produced it. The scalar columns beside it and the
   ``redirect_hops`` rows are a queryable projection written in the same
   transaction. Attempts are immutable, so the projection cannot drift — and a
   test asserts it matches.

Nothing here is imported by the domain or the application layer; both reach the
database only through the repository ports.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from robots_intel.infrastructure.persistence.types import TzDateTime

__all__ = [
    "AnalysisRunRow",
    "Base",
    "DiscoveredHostRow",
    "ExportRow",
    "JobRow",
    "OriginBotPolicyRow",
    "OriginFindingRow",
    "OriginGroupRow",
    "OriginRow",
    "OriginRuleRow",
    "ParseResultRow",
    "RawDocumentRow",
    "RedirectHopRow",
    "RejectedInputRow",
    "RetrievalAttemptRow",
    "RobotsResourceRow",
]

ID = String(40)
"""Identifiers are prefixed ULID-ish strings from the ``IdGenerator`` port."""

SHA256 = String(64)


class Base(DeclarativeBase):
    """Declarative base. Alembic autogenerate reads ``Base.metadata``."""

    type_annotation_map = {  # noqa: RUF012 - SQLAlchemy reads this as a plain dict
        datetime: TzDateTime,
        dict[str, Any]: JSON,
    }


# --------------------------------------------------------------------------- #
# Runs and inputs
# --------------------------------------------------------------------------- #


class AnalysisRunRow(Base):
    __tablename__ = "analysis_runs"

    run_id: Mapped[str] = mapped_column(ID, primary_key=True)
    state: Mapped[str] = mapped_column(String(32), index=True)
    created_at: Mapped[datetime] = mapped_column(index=True)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    origin_count: Mapped[int] = mapped_column(Integer, default=0)
    completed_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    options: Mapped[str] = mapped_column(Text)
    """The run's options as submitted, serialised, so a run can be explained or
    repeated exactly. Opaque to the schema by design: the options model belongs
    to the API version, not to the database."""

    note: Mapped[str | None] = mapped_column(Text)

    rejected_inputs: Mapped[list[RejectedInputRow]] = relationship(
        back_populates="run", cascade="all, delete-orphan", lazy="selectin"
    )


class RejectedInputRow(Base):
    """An input that could not be used.

    Kept with the run rather than dropped: a batch of 50,000 URLs with 40 bad
    rows must report those 40, and the operator must be able to trace each back
    to its source row.
    """

    __tablename__ = "rejected_inputs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("analysis_runs.run_id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON)
    notes: Mapped[list[str]] = mapped_column(JSON, default=list)

    run: Mapped[AnalysisRunRow] = relationship(back_populates="rejected_inputs")


# --------------------------------------------------------------------------- #
# Origins
# --------------------------------------------------------------------------- #


class OriginRow(Base):
    __tablename__ = "origins"
    __table_args__ = (
        UniqueConstraint("run_id", "origin_key", name="uq_origins_run_key"),
        Index("ix_origins_run_policy", "run_id", "policy_status"),
        Index("ix_origins_run_retrieval", "run_id", "retrieval_status"),
    )

    origin_id: Mapped[str] = mapped_column(ID, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("analysis_runs.run_id", ondelete="CASCADE"), index=True)
    origin_key: Mapped[str] = mapped_column(String(300))
    """``scheme://host[:port]`` — the deduplication key within a run."""

    scheme: Mapped[str] = mapped_column(String(8))
    host: Mapped[str] = mapped_column(String(255), index=True)
    port: Mapped[int | None] = mapped_column(Integer)
    display_host: Mapped[str] = mapped_column(String(255))
    """The Unicode form of an IDN host, for reports. ``host`` is the punycode."""

    provenance: Mapped[dict[str, Any]] = mapped_column(JSON)
    retrieval_status: Mapped[str | None] = mapped_column(String(32))
    policy_status: Mapped[str | None] = mapped_column(String(32))
    provider: Mapped[str | None] = mapped_column(String(32), index=True)
    discovery_status: Mapped[str] = mapped_column(String(32), default="not_requested")
    historical_status: Mapped[str] = mapped_column(String(32), default="not_requested")
    skipped_adapters: Mapped[list[list[str]] | None] = mapped_column(JSON, nullable=True)
    """``[[adapter, reason], ...]``: chosen rungs the ladder could not use (ADR 0029).
    ``NULL`` on an origin stored before this was recorded."""
    # ADR 0035: our own crawler's group match and the file's counts, stored beside the statuses
    # so a listing can show "retrieved" and "no match" side by side. ``agent_match`` ``NULL``
    # means "not recorded" (an origin stored before the migration, or not yet analysed).
    content_validity: Mapped[str | None] = mapped_column(String(48), nullable=True)
    agent_token: Mapped[str | None] = mapped_column(String(128), nullable=True)
    agent_match: Mapped[str | None] = mapped_column(String(16), nullable=True)
    agent_matched_token: Mapped[str | None] = mapped_column(String(128), nullable=True)
    agent_group_lines: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    agent_allow: Mapped[int | None] = mapped_column(Integer, nullable=True)
    agent_disallow: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_allow: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_disallow: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_sitemaps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_groups: Mapped[int | None] = mapped_column(Integer, nullable=True)


class DiscoveredHostRow(Base):
    """A host found through third-party evidence.

    ``evidence`` is mandatory: a host with no evidence would be a guess, and
    guessing subdomains is forbidden.
    """

    __tablename__ = "discovered_hosts"
    __table_args__ = (
        UniqueConstraint("origin_id", "host", "source", name="uq_discovered_host"),
        CheckConstraint("confidence >= 0.0 AND confidence <= 1.0", name="ck_discovered_confidence"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    origin_id: Mapped[str] = mapped_column(ForeignKey("origins.origin_id", ondelete="CASCADE"), index=True)
    host: Mapped[str] = mapped_column(String(255))
    source: Mapped[str] = mapped_column(String(32))
    evidence: Mapped[str] = mapped_column(Text)
    discovered_at: Mapped[datetime]
    confidence: Mapped[float] = mapped_column(Float)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)


class HistorySnapshotRow(Base):
    """One archived capture kept for an origin (Stage 7c, ADR 0017).

    ``raw_sha256`` points at the bytes in ``raw_documents`` and is empty when the
    capture could not be fetched, in which case ``error`` says why. ``payload``
    is the whole ``StoredSnapshot``; the columns beside it are for querying.
    """

    __tablename__ = "history_snapshots"
    __table_args__ = (
        UniqueConstraint("origin_id", "archive", "captured_at", "original_url", name="uq_history_snapshot"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    origin_id: Mapped[str] = mapped_column(ForeignKey("origins.origin_id", ondelete="CASCADE"), index=True)
    archive: Mapped[str] = mapped_column(String(32))
    captured_at: Mapped[datetime]
    original_url: Mapped[str] = mapped_column(String(2048))
    digest: Mapped[str] = mapped_column(String(64))
    raw_sha256: Mapped[str | None] = mapped_column(
        ForeignKey("raw_documents.sha256", ondelete="RESTRICT"), index=True
    )
    error: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)


class RobotsResourceRow(Base):
    """One robots.txt URL this system knows about, and why.

    ``kind`` decides whether it may be fetched. A ``non_standard_candidate``
    such as ``/shop/robots.txt`` is recorded when evidence mentions it, is never
    fetched by default, and is never authoritative.
    """

    __tablename__ = "robots_resources"
    __table_args__ = (UniqueConstraint("origin_id", "url", name="uq_resource_origin_url"),)

    resource_id: Mapped[str] = mapped_column(ID, primary_key=True)
    origin_id: Mapped[str] = mapped_column(ForeignKey("origins.origin_id", ondelete="CASCADE"), index=True)
    url: Mapped[str] = mapped_column(String(2048))
    kind: Mapped[str] = mapped_column(String(32), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)


# --------------------------------------------------------------------------- #
# Evidence
# --------------------------------------------------------------------------- #


class RawDocumentRow(Base):
    """Immutable raw bytes, addressed by their own SHA-256.

    Never updated and never deleted while any attempt references it. ``content``
    is capped at 512 KiB by the adapter contract; ``truncated`` says the response
    was longer and ``declared_length`` what the server claimed, so a report can
    show both.
    """

    __tablename__ = "raw_documents"

    sha256: Mapped[str] = mapped_column(SHA256, primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    byte_length: Mapped[int] = mapped_column(Integer)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    declared_length: Mapped[int | None] = mapped_column(Integer)
    first_seen_at: Mapped[datetime]


class RetrievalAttemptRow(Base):
    """One adapter attempt. Immutable once written.

    ``execution`` is the authoritative record: the whole ``AdapterExecution``
    the adapter produced, with ``body`` replaced by the ``raw_sha256``
    reference. The columns beside it are a projection for querying.
    """

    __tablename__ = "retrieval_attempts"
    __table_args__ = (
        UniqueConstraint("origin_id", "sequence", name="uq_attempt_origin_sequence"),
        Index("ix_attempts_origin_status", "origin_id", "status"),
        Index("ix_attempts_cache_lookup", "origin_key", "status", "finished_at"),
    )

    attempt_id: Mapped[str] = mapped_column(ID, primary_key=True)
    origin_id: Mapped[str] = mapped_column(ForeignKey("origins.origin_id", ondelete="CASCADE"), index=True)
    resource_id: Mapped[str | None] = mapped_column(
        ForeignKey("robots_resources.resource_id", ondelete="SET NULL")
    )
    origin_key: Mapped[str] = mapped_column(String(300))
    """Denormalised so the cross-run cache lookup is a single indexed read."""

    sequence: Mapped[int] = mapped_column(Integer)
    """Position in the adapter ladder, so the escalation path is auditable."""

    adapter: Mapped[str] = mapped_column(String(32), index=True)
    adapter_version: Mapped[str] = mapped_column(String(64))
    profile: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), index=True)
    http_status: Mapped[int | None] = mapped_column(Integer)
    requested_url: Mapped[str] = mapped_column(String(2048))
    final_url: Mapped[str] = mapped_column(String(2048))
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime] = mapped_column(index=True)
    total_ms: Mapped[float] = mapped_column(Float)
    redirect_count: Mapped[int] = mapped_column(Integer, default=0)
    raw_sha256: Mapped[str | None] = mapped_column(
        ForeignKey("raw_documents.sha256", ondelete="RESTRICT"), index=True
    )
    error_class: Mapped[str | None] = mapped_column(String(64))
    resource: Mapped[dict[str, Any]] = mapped_column(JSON)
    execution: Mapped[dict[str, Any]] = mapped_column(JSON)

    redirect_hops: Mapped[list[RedirectHopRow]] = relationship(
        back_populates="attempt", cascade="all, delete-orphan", lazy="selectin"
    )


class RedirectHopRow(Base):
    """A queryable projection of one hop of an attempt's redirect chain.

    ``policy_checked`` and ``ssrf_checked`` are stored rather than assumed, so
    "was every hop of every successful attempt checked?" is a query, not a code
    review. An unchecked hop is how DNS rebinding and scope escapes get in.
    """

    __tablename__ = "redirect_hops"
    __table_args__ = (UniqueConstraint("attempt_id", "hop_index", name="uq_hop_attempt_index"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    attempt_id: Mapped[str] = mapped_column(
        ForeignKey("retrieval_attempts.attempt_id", ondelete="CASCADE"), index=True
    )
    hop_index: Mapped[int] = mapped_column(Integer)
    url: Mapped[str] = mapped_column(String(2048))
    status: Mapped[int] = mapped_column(Integer)
    location: Mapped[str | None] = mapped_column(String(2048))
    resolved_ip: Mapped[str | None] = mapped_column(String(64))
    elapsed_ms: Mapped[float] = mapped_column(Float)
    policy_checked: Mapped[bool] = mapped_column(Boolean)
    ssrf_checked: Mapped[bool] = mapped_column(Boolean)

    attempt: Mapped[RetrievalAttemptRow] = relationship(back_populates="redirect_hops")


class ParseResultRow(Base):
    """A parse of one stored document by one parser version.

    Keyed by ``(raw_sha256, parser_version)``, so a parser fix produces a new row
    rather than overwriting the conclusion a report was built on, and
    ``documents_needing_reparse`` can find what the new version has not seen.

    The analysis is stored as one document. The normalised child tables in the
    architecture's ER model — groups, rules, directives, warnings, bot policies —
    arrive in Stage 8, when there is a parser to fill them and queries that need
    them (ADR 0007).
    """

    __tablename__ = "parse_results"
    __table_args__ = (Index("ix_parse_results_version", "parser_version"),)

    raw_sha256: Mapped[str] = mapped_column(
        ForeignKey("raw_documents.sha256", ondelete="CASCADE"), primary_key=True
    )
    parser_version: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime]
    document: Mapped[dict[str, Any]] = mapped_column(JSON)

    # Projections of the document, for listing and for spotting regressions
    # between parser versions without loading every analysis.
    line_count: Mapped[int] = mapped_column(Integer)
    group_count: Mapped[int] = mapped_column(Integer)
    warning_count: Mapped[int] = mapped_column(Integer)
    has_managed_section: Mapped[bool] = mapped_column(Boolean, default=False)


# --------------------------------------------------------------------------- #
# Analysis projections (Stage 9a; ADR 0007 §6, ADR 0020 §6, ADR 0021)
# --------------------------------------------------------------------------- #
#
# One row per group, rule, catalogued bot and finding of one origin's analysis.
# They are a *projection*: every value is recomputable from the stored bytes,
# the stored parse and the bot catalogue, and the JSON report remains built
# from the analysis itself. They exist so the API and the dashboard can query
# across origins ("which origins block GPTBot?") without reparsing every file.
# Written by ``SqlAnalysisRepository.put_origin_projection`` in the same
# transaction as the origin's evidence, and replaced, never patched.


class OriginGroupRow(Base):
    __tablename__ = "origin_groups"
    __table_args__ = (UniqueConstraint("origin_id", "group_index", name="uq_origin_groups_index"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    origin_id: Mapped[str] = mapped_column(ForeignKey("origins.origin_id", ondelete="CASCADE"), index=True)
    analysis_profile: Mapped[str] = mapped_column(String(32))
    group_index: Mapped[int] = mapped_column(Integer)
    start_line: Mapped[int] = mapped_column(Integer)
    tokens: Mapped[list[str]] = mapped_column(JSON)
    rule_count: Mapped[int] = mapped_column(Integer)
    crawl_delays: Mapped[list[Any]] = mapped_column(JSON)
    """``[line, value]`` pairs exactly as written; validation is the parser's, not the table's."""
    merged_from: Mapped[list[int]] = mapped_column(JSON)


class OriginRuleRow(Base):
    __tablename__ = "origin_rules"
    __table_args__ = (UniqueConstraint("origin_id", "line", name="uq_origin_rules_line"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    origin_id: Mapped[str] = mapped_column(ForeignKey("origins.origin_id", ondelete="CASCADE"), index=True)
    analysis_profile: Mapped[str] = mapped_column(String(32))
    """The parser profile the analysis was made under; another profile can judge a rule differently.
    Carried on every projection row so the projection reads back whole whichever rows exist."""
    line: Mapped[int] = mapped_column(Integer)
    allow: Mapped[bool] = mapped_column(Boolean)
    pattern: Mapped[str] = mapped_column(Text)
    normalized_pattern: Mapped[str] = mapped_column(Text)
    pattern_kind: Mapped[str] = mapped_column(String(16))
    specificity: Mapped[int] = mapped_column(Integer)
    applies_to: Mapped[list[str]] = mapped_column(JSON)
    meaning: Mapped[str] = mapped_column(Text)
    matching: Mapped[str] = mapped_column(Text)
    beaten_by_line: Mapped[int | None] = mapped_column(Integer)
    shadowed: Mapped[bool] = mapped_column(Boolean, default=False)
    redundant: Mapped[bool] = mapped_column(Boolean, default=False)
    unreachable: Mapped[bool] = mapped_column(Boolean, default=False)
    conflicts_with_lines: Mapped[list[int]] = mapped_column(JSON)
    explanation: Mapped[str] = mapped_column(Text)


class OriginBotPolicyRow(Base):
    __tablename__ = "origin_bot_policies"
    __table_args__ = (
        UniqueConstraint("origin_id", "token", name="uq_origin_bot_policies_token"),
        Index("ix_origin_bot_policies_token_verdict", "token", "verdict"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    origin_id: Mapped[str] = mapped_column(ForeignKey("origins.origin_id", ondelete="CASCADE"), index=True)
    token: Mapped[str] = mapped_column(String(64))
    operator: Mapped[str] = mapped_column(String(128))
    purpose: Mapped[str] = mapped_column(String(32))
    catalogue_verified: Mapped[bool] = mapped_column(Boolean)
    """Copied from the catalogue entry so a listing never presents an unverified entry as fact."""
    analysis_profile: Mapped[str] = mapped_column(String(32))
    profile: Mapped[str] = mapped_column(String(32))
    """The profile this bot's verdict was reached under (the bot's own, from the catalogue)."""
    verdict: Mapped[str] = mapped_column(String(32))
    selection_source: Mapped[str] = mapped_column(String(16))
    group_lines: Mapped[list[int]] = mapped_column(JSON)
    effective_crawl_delay: Mapped[float | None] = mapped_column(Float)
    named_in_file: Mapped[bool] = mapped_column(Boolean)
    content_signal_search: Mapped[str] = mapped_column(String(16))
    content_signal_ai_input: Mapped[str] = mapped_column(String(16))
    content_signal_ai_train: Mapped[str] = mapped_column(String(16))


class OriginFindingRow(Base):
    __tablename__ = "origin_findings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    origin_id: Mapped[str] = mapped_column(ForeignKey("origins.origin_id", ondelete="CASCADE"), index=True)
    analysis_profile: Mapped[str] = mapped_column(String(32))
    code: Mapped[str] = mapped_column(String(64), index=True)
    severity: Mapped[str] = mapped_column(String(16))
    line: Mapped[int | None] = mapped_column(Integer)
    lines: Mapped[list[int]] = mapped_column(JSON)
    message: Mapped[str] = mapped_column(Text)


# --------------------------------------------------------------------------- #
# Jobs and exports
# --------------------------------------------------------------------------- #


class JobRow(Base):
    """One unit of work, leased rather than locked.

    A worker claims a job by setting ``lease_owner`` and ``lease_expires_at``
    and keeps it alive with ``heartbeat_at``. If the worker dies the lease
    expires and the job is reclaimed; nothing is lost and nothing is done twice,
    because ``uq_job_idempotency`` makes re-enqueueing the same work a no-op
    (ADR 0004).
    """

    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("run_id", "origin_id", "resource_id", "job_type", name="uq_job_idempotency"),
        Index("ix_jobs_claimable", "state", "available_at"),
        Index("ix_jobs_lease", "state", "lease_expires_at"),
    )

    job_id: Mapped[str] = mapped_column(ID, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("analysis_runs.run_id", ondelete="CASCADE"), index=True)
    origin_id: Mapped[str] = mapped_column(String(40), default="")
    resource_id: Mapped[str] = mapped_column(String(40), default="")
    """Empty string rather than NULL: a unique constraint ignores NULL rows on
    both backends, which would silently defeat the idempotency key."""

    job_type: Mapped[str] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(32), index=True)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    available_at: Mapped[datetime] = mapped_column(index=True)
    lease_owner: Mapped[str | None] = mapped_column(String(64))
    lease_expires_at: Mapped[datetime | None]
    heartbeat_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[str] = mapped_column(Text, default="")
    """The job's input, serialised. Opaque to the schema, like a run's options."""

    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]


class ExportRow(Base):
    __tablename__ = "exports"

    export_id: Mapped[str] = mapped_column(ID, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("analysis_runs.run_id", ondelete="CASCADE"), index=True)
    report_format: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(index=True)
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(String(1024))
    options: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
