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

from robots_intel.domain.status import DirectiveClass, RunState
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
    "TABS",
    "DiscoveredOut",
    "OriginPage",
    "RuleRow",
    "line_class",
    "tab_label",
]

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
