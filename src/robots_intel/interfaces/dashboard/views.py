"""View models for the dashboard's pages (Stage 9d, ADR 0024).

Every page is built from the API's own response models
(:mod:`robots_intel.interfaces.api.presenters`), so the dashboard and the API
cannot say different things about one origin. This module only *selects and
arranges* what those models already hold; templates only print it. No verdict,
status or count is computed here that the application layer did not produce.

Untrusted text (robots.txt lines, headers, host names) is passed through as
plain strings and escaped by Jinja2's autoescape. The only markup decisions
made from it are CSS classes, chosen from a closed allow-list keyed by enum
values, so no third-party string ever becomes a class name or an attribute.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from robots_intel.domain.diagnostics.outcome import OutcomeGuidance, explain_outcome
from robots_intel.domain.status import ChallengeClass, DirectiveClass, RetrievalStatus, RunState, may_escalate
from robots_intel.interfaces.api.schemas import (
    AnalysisOut,
    AttemptOut,
    BotPolicyOut,
    DirectiveOut,
    GroupOut,
    HistoryDiffOut,
    HistorySnapshotOut,
    OriginOut,
    RuleOut,
)

__all__ = [
    "ACTIVE_STATES",
    "RETRIEVAL_CAUSES",
    "TABS",
    "AttemptRow",
    "DiscoveredOut",
    "OriginPage",
    "ResponseDetail",
    "RetrievalOverview",
    "RuleRow",
    "line_class",
    "tab_label",
]

RETRIEVAL_CAUSES: Final[dict[str, str]] = {
    RetrievalStatus.CLIENT_ERROR.value: "The server refused the robots.txt request (4xx).",
    RetrievalStatus.RATE_LIMITED.value: "The server asked us to slow down (429); it was not retried around.",
    RetrievalStatus.SERVER_ERROR.value: "The server failed (5xx); RFC 9309 treats all as disallowed.",
    RetrievalStatus.TIMEOUT.value: "No answer arrived in time.",
    RetrievalStatus.DNS_FAILURE.value: "The host name did not resolve.",
    RetrievalStatus.TLS_FAILURE.value: "The TLS handshake failed.",
    RetrievalStatus.CONNECTION_FAILURE.value: "No connection could be made.",
    RetrievalStatus.BLOCKED_BY_POLICY.value: "This platform's own safety policy refused the request.",
    RetrievalStatus.CHALLENGE_DETECTED.value: "A bot challenge came instead; it was not bypassed.",
    RetrievalStatus.ACCESS_DENIED.value: "Access was denied (for example a bare 403); not retried around.",
}
"""Plain-language causes for the statuses the overview's "Needs you" panel groups by.

Wording only: the status itself is always shown beside it, never replaced."""

TABS: Final[tuple[tuple[str, str], ...]] = (
    ("overview", "Overview"),
    ("groups", "User-Agent Groups"),
    ("allowed", "Allowed Paths"),
    ("disallowed", "Disallowed Paths"),
    ("bots", "Bot-Specific Policies"),
    ("sitemaps", "Sitemap Directives"),
    ("crawl-delay", "Crawl-Delay"),
    ("directives", "Other Directives"),
    ("comments", "Comments & Metadata"),
    ("raw", "Raw robots.txt"),
    ("retrieval", "Retrieval Diagnostics"),
    ("warnings", "Warnings"),
    ("additional", "Additional Origins"),
    ("history", "Historical Versions"),
    ("discovery", "Discovery Evidence"),
)
"""The brief's 15 per-origin tabs (§7.9), in its order. The key is also the template name."""

_TAB_LABELS: Final = dict(TABS)

ACTIVE_STATES: Final = frozenset({RunState.PENDING, RunState.RUNNING})

_LINE_CLASSES: Final = {
    DirectiveClass.STANDARD: "line-standard",
    DirectiveClass.EXTENSION: "line-extension",
    DirectiveClass.UNKNOWN: "line-unknown",
    DirectiveClass.INVALID: "line-invalid",
    DirectiveClass.COMMENT: "line-comment",
    DirectiveClass.BLANK: "line-blank",
}

_RULE_KEYS: Final = frozenset({"user-agent", "allow", "disallow", "sitemap", "crawl-delay"})


def tab_label(key: str) -> str | None:
    return _TAB_LABELS.get(key)


def line_class(classification: str) -> str:
    """A CSS class from the closed allow-list; anything unexpected is ``line-unknown``."""
    try:
        return _LINE_CLASSES[DirectiveClass(classification)]
    except ValueError:
        return "line-unknown"


@dataclass(frozen=True, slots=True)
class RuleRow:
    """One Allow or Disallow rule with the group that holds it."""

    group_index: int
    tokens: tuple[str, ...]
    rule: RuleOut


@dataclass(frozen=True, slots=True)
class DiscoveredOut:
    """One additional host and the line of evidence that named it (ADR 0015)."""

    host: str
    source: str
    evidence: str
    discovered_at: str
    confidence: float
    analysed: bool
    """At or above ``discovery.analyse_threshold``: eligible for analysis as an additional origin."""


@dataclass(frozen=True, slots=True)
class ResponseDetail:
    """What one attempt's response said, as stored: headers (cookie values already redacted
    by the adapter) and the error text, for the Retrieval Diagnostics tab."""

    sequence: int
    headers: tuple[tuple[str, str], ...]
    error_detail: str | None


_CAPTCHA_CLASSES: Final = frozenset({ChallengeClass.INTERACTIVE_CAPTCHA, ChallengeClass.TURNSTILE})


@dataclass(frozen=True, slots=True)
class AttemptRow:
    """One attempt, with why the ladder invoked it. Derived from the order, never stored."""

    attempt: AttemptOut
    reason: str


@dataclass(frozen=True, slots=True)
class RetrievalOverview:
    """The retrieval at a glance: automatic, which method answered, how long, and what it means."""

    automatic: bool
    attempted: tuple[str, ...]
    successful_adapter: str | None
    total_ms: float
    final_status: str
    guidance: OutcomeGuidance


def invocation_reasons(attempts: tuple[AttemptOut, ...]) -> tuple[AttemptRow, ...]:
    """Why each method ran: the first is the first configured method; each later one ran only
    because the one before it got no answer (``may_escalate``). Anything else would be a ladder
    bug, and is said plainly rather than explained away."""
    rows: list[AttemptRow] = []
    for index, attempt in enumerate(attempts):
        if index == 0:
            reason = "First configured method."
        else:
            before = attempts[index - 1]
            if may_escalate(before.status):
                reason = (
                    f"Fallback: {before.adapter.value} got no answer ({before.status.value}), "
                    "which permits the next method."
                )
            else:
                reason = (
                    f"Unexpected: {before.adapter.value} ended with {before.status.value}, "
                    "which permits no fallback."
                )
        rows.append(AttemptRow(attempt=attempt, reason=reason))
    return tuple(rows)


@dataclass(frozen=True, slots=True)
class OriginPage:
    """Everything the 15 tabs print, selected from the API models."""

    origin: OriginOut
    analysis: AnalysisOut
    attempts: tuple[AttemptOut, ...]
    snapshots: tuple[HistorySnapshotOut, ...]
    discovered: tuple[DiscoveredOut, ...]
    live_sha256: str | None
    run_id: str
    diff: HistoryDiffOut | None = None
    diff_error: str | None = None
    catalogue_note: str = ""
    responses: tuple[ResponseDetail, ...] = ()

    @property
    def last_attempt(self) -> AttemptOut | None:
        return self.attempts[-1] if self.attempts else None

    @property
    def attempt_rows(self) -> tuple[AttemptRow, ...]:
        return invocation_reasons(self.attempts)

    @property
    def overview(self) -> RetrievalOverview:
        """The final outcome, explained. No attempt at all means no method could run."""
        last = self.last_attempt
        diagnosis = self.analysis.diagnosis
        captcha = diagnosis is not None and diagnosis.challenge_class in _CAPTCHA_CLASSES
        guidance = explain_outcome(last.status if last else None, captcha=captcha)
        return RetrievalOverview(
            automatic=True,
            attempted=tuple(a.adapter.value for a in self.attempts),
            successful_adapter=last.adapter.value if last is not None and guidance.is_success else None,
            total_ms=sum(a.total_ms for a in self.attempts),
            final_status=last.status.value if last else "adapter_unavailable",
            guidance=guidance,
        )

    # Selections ---------------------------------------------------------- #

    def rules(self, *, allow: bool) -> tuple[RuleRow, ...]:
        return tuple(
            RuleRow(group_index=g.index, tokens=g.tokens, rule=r)
            for g in self.analysis.groups
            for r in g.rules
            if r.allow is allow
        )

    @property
    def allowed(self) -> tuple[RuleRow, ...]:
        return self.rules(allow=True)

    @property
    def disallowed(self) -> tuple[RuleRow, ...]:
        return self.rules(allow=False)

    @property
    def delay_groups(self) -> tuple[GroupOut, ...]:
        return tuple(g for g in self.analysis.groups if g.crawl_delay is not None)

    @property
    def delay_bots(self) -> tuple[BotPolicyOut, ...]:
        return tuple(b for b in self.analysis.bots if b.effective_crawl_delay is not None)

    @property
    def other_directives(self) -> tuple[DirectiveOut, ...]:
        """Lines that are neither a record rule nor a comment or blank line."""
        skip = {DirectiveClass.COMMENT.value, DirectiveClass.BLANK.value}
        return tuple(
            d
            for d in self.analysis.directives
            if d.classification not in skip and (d.key or "").lower() not in _RULE_KEYS
        )

    @property
    def commented(self) -> tuple[DirectiveOut, ...]:
        return tuple(d for d in self.analysis.directives if d.comment is not None)

    @property
    def additional(self) -> tuple[DiscoveredOut, ...]:
        return tuple(d for d in self.discovered if d.analysed)

    @property
    def versions(self) -> tuple[tuple[str, str], ...]:
        """``(sha256, label)`` of every stored version this origin can be diffed between."""
        found: list[tuple[str, str]] = [
            (s.raw_sha256, f"{s.archive} {s.timestamp.isoformat()}")
            for s in self.snapshots
            if s.raw_sha256 is not None
        ]
        if self.live_sha256 is not None:
            found.append((self.live_sha256, "live (this run)"))
        return tuple(found)
