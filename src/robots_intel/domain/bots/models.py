"""The bot catalogue and per-bot verdicts.

The catalogue is a data file (``bots.yaml``), not code, so a new product token is
a data change and never a release. Loading it is infrastructure's job; this
module defines what an entry means.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from robots_intel.domain.robots.models import ContentSignals, RuleMatch
from robots_intel.domain.status import BotPurpose, BotVerdict, ParserProfile

__all__ = ["BotCatalogue", "BotDefinition", "BotPolicy", "GroupSelectionReport"]


@dataclass(frozen=True, slots=True)
class BotDefinition:
    """One catalogue entry.

    ``verified`` is false when the operator or documentation could not be
    confirmed; such an entry is reported as ``unverified`` rather than quietly
    presented as fact.
    """

    token: str
    name: str
    operator: str
    purpose: BotPurpose
    documentation_url: str | None
    last_verified: date | None
    profile: ParserProfile = ParserProfile.RFC9309
    verified: bool = True
    aliases: tuple[str, ...] = field(default_factory=tuple)
    notes: str = ""
    honours_crawl_delay: bool | None = None
    """``True`` or ``False`` only where the operator documents it; ``None`` when undocumented."""

    @property
    def match_token(self) -> str:
        """The lower-case product token used for group matching."""
        return self.token.lower()


@dataclass(frozen=True, slots=True)
class BotCatalogue:
    """The loaded catalogue, indexed by product token."""

    entries: tuple[BotDefinition, ...]
    source: str
    version: str

    def by_token(self, token: str) -> BotDefinition | None:
        wanted = token.lower()
        for entry in self.entries:
            if entry.match_token == wanted or wanted in (alias.lower() for alias in entry.aliases):
                return entry
        return None

    @property
    def unverified(self) -> tuple[BotDefinition, ...]:
        return tuple(entry for entry in self.entries if not entry.verified)


@dataclass(frozen=True, slots=True)
class GroupSelectionReport:
    """Which group applies to a bot, and why, in report form.

    The report projection of :class:`robots_intel.domain.robots.matcher.GroupSelection`,
    which is the type that does the selecting and carries the live groups and
    rules. This one carries the prose and the line numbers a reader needs and
    nothing else, so a serialised report never depends on the matcher's
    internals.

    ``source`` is ``"named"`` when the file names the bot (its own group wins and
    the ``*`` group does not apply to it), ``"wildcard"`` when it falls back to
    ``User-agent: *``, and ``"none"`` when neither exists, in which case nothing
    in the file restricts it.
    """

    source: str
    group_indexes: tuple[int, ...]
    group_lines: tuple[int, ...]
    tokens_matched: tuple[str, ...]
    merged: bool
    explanation: str


@dataclass(frozen=True, slots=True)
class BotPolicy:
    """What one robots.txt means for one bot.

    A verdict is only meaningful next to the ``EffectivePolicyStatus`` of the
    retrieval that produced it: ``ALLOWED`` under ``full_allow`` (a 404) says
    something very different from ``ALLOWED`` under ``rules_apply``. The API and
    the dashboard always present the two together.
    """

    bot: BotDefinition
    selection: GroupSelectionReport
    verdict: BotVerdict
    probe_results: tuple[RuleMatch, ...]
    effective_crawl_delay: float | None
    crawl_delay_honoured_by_bot: bool
    content_signals: ContentSignals
    named_in_file: bool
    profile_used: ParserProfile
    profile_disagreements: tuple[str, ...] = field(default_factory=tuple)
    """Where another parser profile would reach a different verdict.

    Reported so the operator knows the answer depends on whose rules are applied.
    """
