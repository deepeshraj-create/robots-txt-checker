"""API boundary models.

Pydantic v2 at every boundary. These are *not* the domain models: they are the
wire contract, versioned with the API, and the use cases map between them. That
separation is what lets the domain change shape without breaking clients.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from robots_intel.domain.robots.identity import AgentMatch
from robots_intel.domain.status import (
    AdapterName,
    BotVerdict,
    ChallengeClass,
    ContentValidity,
    DiscoveryStatus,
    EffectivePolicyStatus,
    HistoricalStatus,
    ProviderName,
    RetrievalStatus,
    RootCause,
    RunState,
    Severity,
    WarningCode,
)

__all__ = [
    "AdapterStatusOut",
    "AnalysisOut",
    "AttemptOut",
    "BotPolicyOut",
    "CreateRunIn",
    "DirectiveOut",
    "ExportOut",
    "ExportRequestIn",
    "FieldErrorOut",
    "HistorySnapshotOut",
    "InputValidationOut",
    "OriginOut",
    "Problem",
    "ProviderDiagnosisOut",
    "ReadyzOut",
    "RejectedInputOut",
    "RunOut",
    "RunPage",
    "WarningOut",
]

SCHEMA_VERSION = "1.0.0"


class ApiModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class FieldErrorOut(ApiModel):
    """One failing field of a request. Never carries the rejected value itself."""

    location: tuple[str, ...]
    message: str
    kind: str


class Problem(ApiModel):
    """RFC 9457 problem+json. Every error response uses this shape."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None
    code: str = Field(description="Stable machine-readable error code from the domain hierarchy.")
    request_id: str | None = None
    errors: tuple[FieldErrorOut, ...] = Field(default=(), description="Failing fields, for a 422.")


# --------------------------------------------------------------------------- #
# Inputs and runs
# --------------------------------------------------------------------------- #


class RunOptionsIn(ApiModel):
    discover_hosts: bool = False
    include_http_variant: bool = False
    include_www_variant: bool = False
    include_history: bool = False
    parser_profile: Literal["rfc9309", "google", "bing", "yandex", "legacy_1994"] = "rfc9309"
    probe_paths: tuple[str, ...] = ("/",)
    adapters: tuple[AdapterName, ...] | None = Field(
        default=None,
        description=(
            "Retrieval methods for this run, tried in this order; null uses the server's configured "
            "ladder: http, curl_cffi, playwright, camoufox, unless one is turned off (ADR 0036). "
            "A later method is tried only when the earlier one got no answer (timeout, "
            "connection or TLS failure), never after a challenge or a refusal (ADR 0009, ADR 0029)."
        ),
    )
    ignore_cache: bool = False


class CreateRunIn(ApiModel):
    urls: Annotated[tuple[str, ...], Field(min_length=1, max_length=50_000)]
    options: RunOptionsIn = RunOptionsIn()
    note: str | None = None


class RejectedInputOut(ApiModel):
    original: str
    source: str
    row: int | None = None
    code: str
    reason: str


class InputValidationOut(ApiModel):
    """What a submitted list would become, without starting a run."""

    accepted_origins: tuple[str, ...]
    duplicate_count: int
    rejected: tuple[RejectedInputOut, ...]


class RunOut(ApiModel):
    run_id: str
    state: RunState
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    origin_count: int
    completed_count: int
    failed_count: int
    rejected: tuple[RejectedInputOut, ...] = ()
    note: str | None = None
    adapters: tuple[AdapterName, ...] | None = Field(
        default=None,
        description="The retrieval methods this run chose, in order; null for a run stored before "
        "they were recorded (ADR 0029).",
    )


class RunPage(ApiModel):
    items: tuple[RunOut, ...]
    next_cursor: str | None = None


# --------------------------------------------------------------------------- #
# Origins, attempts, diagnosis
# --------------------------------------------------------------------------- #


class SkippedAdapterOut(ApiModel):
    adapter: AdapterName
    reason: str


class OriginOut(ApiModel):
    origin_id: str
    origin: str
    robots_url: str
    display_host: str
    retrieval_status: RetrievalStatus | None = None
    policy_status: EffectivePolicyStatus | None = None
    content_validity: ContentValidity | None = None
    provider: ProviderName | None = None
    discovery_status: DiscoveryStatus = DiscoveryStatus.NOT_REQUESTED
    historical_status: HistoricalStatus = HistoricalStatus.NOT_REQUESTED
    source: str
    skipped_adapters: tuple[SkippedAdapterOut, ...] = Field(
        default=(),
        description="Chosen methods that were not used for this origin, and why. A skipped method "
        "sent nothing; it is never an attempt and never a success (ADR 0029).",
    )
    retrieval_outcome: str = Field(
        default="pending",
        description="retrieved, empty, or the retrieval status itself (not_found, challenge_detected...). "
        "Derived from retrieval_status and content_validity; never from the User-Agent match.",
    )
    agent: OriginAgentOut | None = Field(
        default=None, description="Our crawler's group match and the file's counts (ADR 0035)."
    )


class OriginAgentOut(ApiModel):
    """Our crawler's group match and the file's counts for one origin (ADR 0035).

    Independent of ``retrieval_status``: an origin can be ``retrieved`` with ``no_match``.
    Absent (``null``) on origins stored before it was recorded.
    """

    match: AgentMatch
    allow: int = Field(description="Allow rules that apply to our crawler.")
    disallow: int = Field(description="Disallow rules that apply to our crawler.")
    file_allow: int | None = Field(
        default=None, description="Allow lines in the whole file; null without a file."
    )
    file_disallow: int | None = Field(
        default=None, description="Disallow lines in the whole file; null without a file."
    )
    file_sitemaps: int | None = Field(
        default=None, description="Sitemap declarations in the file (listed, never fetched)."
    )


class OriginPage(ApiModel):
    items: tuple[OriginOut, ...]
    next_cursor: str | None = None


class RedirectHopOut(ApiModel):
    index: int
    url: str
    status: int
    location: str | None = None
    resolved_ip: str | None = None
    elapsed_ms: float


class AttemptOut(ApiModel):
    """One adapter attempt. Cookie values are never present in ``headers``."""

    attempt_id: str
    sequence: int
    adapter: AdapterName
    adapter_version: str
    profile: str
    requested_url: str
    final_url: str
    status: RetrievalStatus
    http_status: int | None = None
    started_at: datetime
    finished_at: datetime
    total_ms: float
    resolved_ips: tuple[str, ...] = ()
    redirect_chain: tuple[RedirectHopOut, ...] = ()
    raw_sha256: str | None = None
    raw_truncated: bool = False
    error_class: str | None = None
    aborted_requests: tuple[str, ...] = ()


class FindingOut(ApiModel):
    module: str
    code: str
    severity: Severity
    confidence: str
    basis: str
    summary: str
    evidence: str
    remediation: str | None = None


class ProviderDiagnosisOut(ApiModel):
    """Diagnosis, not a bypass. Reports evidence and classification only."""

    provider: ProviderName
    confidence: str
    challenge_class: ChallengeClass = ChallengeClass.NONE
    error_code: str | None = None
    root_cause: RootCause = RootCause.UNKNOWN
    root_cause_score: float = 0.0
    explanation: str = ""
    findings: tuple[FindingOut, ...] = ()
    ip_range_version: str | None = None


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #


class DirectiveOut(ApiModel):
    """Every line of the file, including blanks, comments and invalid syntax."""

    line: int
    raw: str
    key: str | None = None
    value: str = ""
    comment: str | None = None
    classification: str
    standing: str
    suggested_key: str | None = None


class RuleOut(ApiModel):
    line: int
    allow: bool
    pattern: str
    normalized_pattern: str
    specificity: int
    meaning: str
    applies_to: tuple[str, ...] = ()
    beaten_by_line: int | None = None
    shadowed: bool = False
    redundant: bool = False
    unreachable: bool = False


class GroupOut(ApiModel):
    index: int
    start_line: int
    tokens: tuple[str, ...]
    rules: tuple[RuleOut, ...]
    crawl_delay: str | None = None
    merged_from: tuple[int, ...] = ()


class WarningOut(ApiModel):
    code: WarningCode
    severity: Severity
    message: str
    line: int | None = None
    lines: tuple[int, ...] = ()


class BotPolicyOut(ApiModel):
    """A verdict is only meaningful next to ``policy_status``.

    ``ALLOWED`` under ``full_allow`` (a 404) means something very different from
    ``ALLOWED`` under ``rules_apply``, so the two always travel together.
    """

    token: str
    name: str
    operator: str
    purpose: str
    verified: bool
    verdict: BotVerdict
    policy_status: EffectivePolicyStatus
    named_in_file: bool
    group_source: Literal["named", "wildcard", "none"]
    group_lines: tuple[int, ...] = ()
    explanation: str = ""
    effective_crawl_delay: float | None = None
    crawl_delay_honoured: bool = False
    profile_used: str = "rfc9309"
    profile_disagreements: tuple[str, ...] = ()


class SitemapOut(ApiModel):
    """Declarations are parsed and reported. They are never fetched."""

    line: int
    url: str
    is_absolute: bool
    cross_host: bool


class EncodingOut(ApiModel):
    encoding: str
    confidence: float
    had_bom: bool
    declared_charset: str | None = None
    lossy: bool
    eol_style: str
    byte_length: int
    truncated: bool


class OwnAgentRuleOut(ApiModel):
    line: int
    allow: bool
    pattern: str


class OwnAgentOut(ApiModel):
    """Which group of this file applies to our configured crawler identity (ADR 0035).

    The match is never a statement about access to robots.txt: that is ``retrieval_status``.
    """

    user_agent: str = Field(description="The configured User-Agent this run retrieved with.")
    token: str | None = Field(description="Its product token, lower-cased; null if it has none.")
    match: AgentMatch
    matched_token: str | None = Field(default=None, description="The token the file named, or '*'.")
    group_lines: tuple[int, ...] = ()
    rules: tuple[OwnAgentRuleOut, ...] = Field(default=(), description="The rules that apply to us.")
    allow: int = 0
    disallow: int = 0
    file_allow: int | None = None
    file_disallow: int | None = None
    file_sitemaps: int | None = None
    explanation: str


class AnalysisOut(ApiModel):
    schema_version: str = SCHEMA_VERSION
    origin_id: str
    origin: str
    parser_version: str
    policy_status: EffectivePolicyStatus
    content_validity: ContentValidity | None = Field(
        default=None, description="None when no response body was received to judge."
    )
    encoding: EncodingOut | None = None
    headline: str = ""
    summary_points: tuple[str, ...] = ()
    directives: tuple[DirectiveOut, ...] = ()
    groups: tuple[GroupOut, ...] = ()
    sitemaps: tuple[SitemapOut, ...] = ()
    bots: tuple[BotPolicyOut, ...] = ()
    warnings: tuple[WarningOut, ...] = ()
    diagnosis: ProviderDiagnosisOut | None = None
    cloudflare_managed_lines: tuple[int, ...] = ()
    own_agent: OwnAgentOut | None = Field(
        default=None, description="The group that applies to our own crawler, and why (ADR 0035)."
    )
    limits_note: str = (
        "robots.txt is the site owner's published crawling policy. It does not reveal any "
        "bot-protection service's own bot-detection decisions."
    )


# --------------------------------------------------------------------------- #
# History, exports, adapters, health
# --------------------------------------------------------------------------- #


class HistorySnapshotOut(ApiModel):
    """One stored archive capture of the origin's root robots.txt (ADR 0017).

    ``raw_sha256`` is ``None`` when the bytes could not be fetched; ``error``
    then says why. Pass two SHA-256 values to ``/history/diff``.
    """

    archive: str
    timestamp: datetime
    original_url: str
    archive_url: str
    status: int
    digest: str
    raw_sha256: str | None = None
    truncated: bool = False
    error: str | None = None


class HistoryDiffOut(ApiModel):
    """Rule-level and per-bot differences between two versions (ADR 0018).

    An unreadable side (``readable`` false) has unknown rules, not empty ones,
    so it gives no rule changes; its bots show ``unknown``.
    """

    from_timestamp: datetime
    to_timestamp: datetime
    readable: tuple[bool, bool] = (True, True)
    added_rules: tuple[str, ...] = ()
    removed_rules: tuple[str, ...] = ()
    changed_bots: tuple[str, ...] = ()
    bots: tuple[str, ...] = ()
    """One line per changed bot: verdict, group, rules and crawl-delay changes."""


class ExportRequestIn(ApiModel):
    report_format: Literal["json", "csv", "xlsx", "txt"]
    include_history: bool = False
    include_diagnostics: bool = True


class ExportOut(ApiModel):
    export_id: str
    run_id: str
    report_format: str
    created_at: datetime
    size_bytes: int | None = None
    download_url: str


class AdapterStatusOut(ApiModel):
    adapter: AdapterName
    installed: bool
    usable: bool
    version: str | None = None
    browser_present: bool | None = None
    healthy: bool | None = None
    latency_ms: float | None = None
    profile: str | None = None
    reason: str | None = None
    install_hint: str | None = None


class ReadyzOut(ApiModel):
    ready: bool
    database: bool
    migrations_at_head: bool
    job_worker: bool
    warnings: tuple[str, ...] = ()
