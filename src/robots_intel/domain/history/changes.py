"""What changed between two robots.txt versions, and since when a bot's policy holds. Stage 7d.

Pure: it reads stored bytes and parses, and makes no request. ADR 0018.

Three things are computed, in increasing distance from the text:

* **rule changes** — the directives the file states, per user-agent token, as a
  set: ``(token, allow/disallow, normalised pattern)``. Reordering lines or
  moving a token between groups is not a change; adding, removing or editing a
  rule is.
* **bot changes** — for one bot token, the rules that *apply to it* (after
  group selection, so a new ``User-agent: GPTBot`` group that shadows ``*`` is a
  change for GPTBot even when no ``*`` rule moved), the verdict over the probe
  paths, which group applied, and the crawl delay.
* **the timeline** — per bot, runs of consecutive snapshots with the same
  verdict. A run's start is never one date: the change happened somewhere
  between the last snapshot that showed the old verdict and the first that
  showed the new one, and both dates are reported. Snapshots are a sample, so
  a change and its reversal between two samples is invisible (ADR 0018).

A snapshot whose bytes are missing or are not a robots.txt (an archived HTML
error page served with 200) has no parse. It is reported as unreadable and
never as a verdict: it neither starts nor ends a run.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from robots_intel.domain.robots.matcher import (
    GroupSource,
    first_crawl_delay,
    match_path,
    select_group,
    verdict_across,
)
from robots_intel.domain.robots.models import ParseResult, RobotsRule
from robots_intel.domain.robots.parser import parse_robots
from robots_intel.domain.robots.validation import classify_content
from robots_intel.domain.status import BotVerdict, ParserProfile

__all__ = [
    "BotChange",
    "BotState",
    "PolicyPeriod",
    "RuleLine",
    "SnapshotDiff",
    "TimelinePoint",
    "bot_state",
    "diff_versions",
    "parse_snapshot",
    "policy_timeline",
    "stated_rules",
]


@dataclass(frozen=True, slots=True, order=True)
class RuleLine:
    """One directive as the file states it for one token, in comparable form."""

    token: str
    directive: str
    """``allow`` or ``disallow``."""
    pattern: str
    """The normalised pattern, so ``/a%7e`` and ``/a~`` are one rule."""

    def describe(self) -> str:
        return f"{self.token}: {self.directive.capitalize()}: {self.pattern}"


def _line(token: str, rule: RobotsRule) -> RuleLine:
    return RuleLine(token, "allow" if rule.allow else "disallow", rule.normalized_pattern)


def parse_snapshot(
    content: bytes | None, *, truncated: bool = False, origin_host: str | None = None
) -> ParseResult | None:
    """The parse of an archived capture, or ``None`` when it is not a readable robots.txt.

    The same gate as a live retrieval: an empty body is a robots.txt with no
    rules, while markup, XML or binary is not a robots.txt at all, whatever
    status the archive recorded.
    """
    if content is None or not classify_content(content).parseable:
        return None
    return parse_robots(content, truncated=truncated, origin_host=origin_host)


def stated_rules(parse: ParseResult) -> frozenset[RuleLine]:
    """Every rule the file states, per token it names."""
    return frozenset(
        _line(token.lower(), rule) for group in parse.groups for token in group.tokens for rule in group.rules
    )


@dataclass(frozen=True, slots=True)
class BotState:
    """What one version of the file means for one bot."""

    token: str
    verdict: BotVerdict
    source: GroupSource
    """Which group applied: the bot's own (``named``), ``*``, or none."""
    rules: frozenset[RuleLine]
    """The rules that apply to the bot, labelled with the token that brought them in."""
    crawl_delay: float | None
    deciding: tuple[tuple[str, str | None], ...]
    """Per probe path, the rule that decided it, or ``None`` when no rule matched."""


def bot_state(
    parse: ParseResult | None,
    token: str,
    *,
    probe_paths: Sequence[str] = ("/",),
    profile: ParserProfile = ParserProfile.RFC9309,
) -> BotState:
    """The bot's policy under one version. ``None`` (unreadable) gives ``UNKNOWN``, never ``ALLOWED``."""
    wanted = token.strip().lower()
    if parse is None:
        return BotState(wanted, BotVerdict.UNKNOWN, GroupSource.NONE, frozenset(), None, ())
    selection = select_group(parse, token, profile=profile)
    label = selection.matched_token or wanted
    matches = []
    for probe in probe_paths:
        path, separator, query = probe.partition("?")
        matches.append(match_path(selection, path, query if separator else ""))
    deciding = tuple(
        (match.path, _line(label, match.deciding_rule).describe() if match.deciding_rule else None)
        for match in matches
    )
    return BotState(
        token=wanted,
        verdict=verdict_across(tuple(matches)),
        source=selection.source,
        rules=frozenset(_line(label, rule) for rule in selection.rules),
        crawl_delay=first_crawl_delay(selection),
        deciding=deciding,
    )


@dataclass(frozen=True, slots=True)
class BotChange:
    token: str
    before: BotState
    after: BotState

    @property
    def added(self) -> tuple[RuleLine, ...]:
        return tuple(sorted(self.after.rules - self.before.rules))

    @property
    def removed(self) -> tuple[RuleLine, ...]:
        return tuple(sorted(self.before.rules - self.after.rules))

    @property
    def verdict_changed(self) -> bool:
        return self.before.verdict is not self.after.verdict

    @property
    def changed(self) -> bool:
        return (
            self.verdict_changed
            or self.before.rules != self.after.rules
            or self.before.source is not self.after.source
            or self.before.crawl_delay != self.after.crawl_delay
        )

    def describe(self) -> str:
        parts = []
        if self.verdict_changed:
            parts.append(f"{self.before.verdict} -> {self.after.verdict}")
        if self.before.source is not self.after.source:
            parts.append(f"group {self.before.source} -> {self.after.source}")
        parts.extend(f"+ {rule.describe()}" for rule in self.added)
        parts.extend(f"- {rule.describe()}" for rule in self.removed)
        if self.before.crawl_delay != self.after.crawl_delay:
            parts.append(f"crawl-delay {self.before.crawl_delay} -> {self.after.crawl_delay}")
        return f"{self.token}: " + "; ".join(parts) if parts else f"{self.token}: unchanged"


@dataclass(frozen=True, slots=True)
class SnapshotDiff:
    """Two versions of one origin's robots.txt, compared."""

    from_time: datetime
    to_time: datetime
    added_rules: tuple[RuleLine, ...]
    removed_rules: tuple[RuleLine, ...]
    bots: tuple[BotChange, ...]
    """Only the bots whose policy changed in some way."""
    readable: tuple[bool, bool]
    """Whether each side was a readable robots.txt. A diff against an unreadable side is not a rule change."""

    @property
    def changed_bots(self) -> tuple[str, ...]:
        return tuple(change.token for change in self.bots)

    @property
    def identical(self) -> bool:
        return not self.added_rules and not self.removed_rules and not self.bots and all(self.readable)


def diff_versions(
    before: ParseResult | None,
    after: ParseResult | None,
    *,
    from_time: datetime,
    to_time: datetime,
    tokens: Sequence[str],
    probe_paths: Sequence[str] = ("/",),
    profile: ParserProfile = ParserProfile.RFC9309,
) -> SnapshotDiff:
    """The rule-level and per-bot differences between two versions.

    When either side is unreadable there are no rule changes to state (the
    rules of an unreadable file are unknown, not empty); the bots' verdicts
    still show the change to or from ``unknown``.
    """
    if before is not None and after is not None:
        old, new = stated_rules(before), stated_rules(after)
        added, removed = tuple(sorted(new - old)), tuple(sorted(old - new))
    else:
        added = removed = ()
    changes = []
    for token in dict.fromkeys(t.strip().lower() for t in tokens):
        change = BotChange(
            token,
            bot_state(before, token, probe_paths=probe_paths, profile=profile),
            bot_state(after, token, probe_paths=probe_paths, profile=profile),
        )
        if change.changed:
            changes.append(change)
    return SnapshotDiff(
        from_time, to_time, added, removed, tuple(changes), (before is not None, after is not None)
    )


@dataclass(frozen=True, slots=True)
class TimelinePoint:
    """One dated version: an archived snapshot, or the live result appended by the caller."""

    timestamp: datetime
    parse: ParseResult | None
    label: str
    """Where it came from, e.g. ``wayback`` or ``live``."""


@dataclass(frozen=True, slots=True)
class PolicyPeriod:
    """A run of snapshots in which one bot's verdict did not change."""

    token: str
    verdict: BotVerdict
    first_seen: datetime
    last_seen: datetime
    changed_after: datetime | None
    """The last snapshot showing the previous verdict: the change happened after this and no later
    than ``first_seen``. ``None`` for the first period, whose start is unknown."""
    snapshots: int
    deciding: tuple[tuple[str, str | None], ...]

    def describe(self) -> str:
        since = self.first_seen.strftime("%Y-%m")
        if self.changed_after is None:
            window = f"seen from {self.first_seen.date()}; nothing earlier was readable"
        else:
            window = f"changed between {self.changed_after.date()} and {self.first_seen.date()}"
        return f"{self.token} {self.verdict} since {since} ({window}; last seen {self.last_seen.date()})"


def policy_timeline(
    points: Sequence[TimelinePoint],
    token: str,
    *,
    probe_paths: Sequence[str] = ("/",),
    profile: ParserProfile = ParserProfile.RFC9309,
) -> tuple[PolicyPeriod, ...]:
    """The bot's verdict over time, as periods, oldest first. Unreadable points are skipped."""
    periods: list[PolicyPeriod] = []
    for point in sorted(points, key=lambda p: p.timestamp):
        if point.parse is None:
            continue
        state = bot_state(point.parse, token, probe_paths=probe_paths, profile=profile)
        if periods and periods[-1].verdict is state.verdict:
            last = periods[-1]
            periods[-1] = PolicyPeriod(
                last.token,
                last.verdict,
                last.first_seen,
                point.timestamp,
                last.changed_after,
                last.snapshots + 1,
                last.deciding,
            )
            continue
        changed_after = periods[-1].last_seen if periods else None
        periods.append(
            PolicyPeriod(
                state.token, state.verdict, point.timestamp, point.timestamp, changed_after, 1, state.deciding
            )
        )
    return tuple(periods)
