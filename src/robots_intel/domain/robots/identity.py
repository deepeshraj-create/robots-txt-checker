"""Which group of a robots.txt applies to *our own* crawler, kept apart from retrieval.

Three facts about one origin that must never be folded into each other:

1. whether the robots.txt was retrieved (``RetrievalStatus`` and ``ContentValidity``);
2. whether the file has a group for our configured identity (:class:`AgentMatch`);
3. which rules that group gives us (:class:`OwnAgentAssessment` counts and lines).

A file that names only ``Googlebot`` and ``Bingbot`` was still *retrieved*: the site answered
and served its rules. That our crawler is not named is a fact about the file's content
(``no_match``), not a refusal, and it never turns a retrieval into "blocked". Under RFC 9309
section 2.2.1 a crawler with no matching group and no ``*`` group has no rules at all.

Matching is :func:`robots_intel.domain.robots.matcher.select_group`: the product token,
case-insensitively, then the profile's fallbacks, then ``*``. Our token is read from the
configured User-Agent (the part before ``/``). This module never invents a match and never
borrows another crawler's group: a ``Googlebot`` group does not apply to us.

Pure: no I/O. Recomputed from stored bytes like every other analysis.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from robots_intel.domain.robots.matcher import GroupSource, select_group
from robots_intel.domain.robots.models import ParseResult
from robots_intel.domain.status import ContentValidity, ParserProfile, RetrievalStatus

__all__ = [
    "AgentMatch",
    "FileCounts",
    "OwnAgentAssessment",
    "RetrievalOutcome",
    "RuleSummary",
    "assess_own_agent",
    "file_counts",
    "product_token",
    "retrieval_outcome",
]

_TOKEN: Final = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.")
"""The parser's product-token alphabet (``parser._TOKEN_CHARACTERS``), so both sides agree."""


class AgentMatch(StrEnum):
    """Does the file have a group for our crawler? Never a statement about access to the file."""

    MATCHED = "matched"
    """A group names our product token (or a documented fallback of the chosen profile)."""
    WILDCARD = "wildcard"
    """No group names us; the ``*`` group applies."""
    NO_MATCH = "no_match"
    """Neither a group naming us nor a ``*`` group: no rule in the file applies to us."""
    NOT_APPLICABLE = "not_applicable"
    """There is no usable file to match against: not retrieved, unreadable, 404 or empty."""


class RetrievalOutcome(StrEnum):
    """The retrieval column a person reads: the retrieval status, with an empty file told apart.

    A display derivation of two stored axes (``RetrievalStatus`` and ``ContentValidity``); it is
    never stored in their place. Only a successful answer whose body was empty becomes ``empty``;
    every other status is passed through under its own name.
    """

    RETRIEVED = "retrieved"
    EMPTY = "empty"


@dataclass(frozen=True, slots=True)
class FileCounts:
    """Directive counts over the **whole file**, whoever they apply to."""

    allow: int
    disallow: int
    sitemaps: int
    groups: int


@dataclass(frozen=True, slots=True)
class OwnAgentAssessment:
    """The group that applies to our crawler, and how many of its rules allow or disallow."""

    token: str | None
    """Our product token, lower-cased; ``None`` when the configured User-Agent has none."""
    match: AgentMatch
    matched_token: str | None
    """The token the file actually named (``*`` for the wildcard group)."""
    group_lines: tuple[int, ...]
    allow: int
    disallow: int

    @property
    def applies(self) -> bool:
        return self.match in {AgentMatch.MATCHED, AgentMatch.WILDCARD}


@dataclass(frozen=True, slots=True)
class RuleSummary:
    """What a listing shows about one origin's file, stored beside its statuses (ADR 0035).

    ``counts`` is ``None`` when there was no usable file. ``own`` is always present: without a
    file its match is ``not_applicable``.
    """

    content_validity: ContentValidity | None
    own: OwnAgentAssessment
    counts: FileCounts | None


_SUCCESS: Final = frozenset({RetrievalStatus.SUCCESS, RetrievalStatus.REDIRECTED_SUCCESS})


def product_token(user_agent: str) -> str | None:
    """The product token of a User-Agent: ``RobotsIntelligenceBot/1.0 (+url)`` -> ``robotsintelligencebot``.

    The leading run of token characters, ended by ``/``, a space or the end. ``None`` when the
    string does not start with one, so a malformed identity is reported as "no token" rather
    than matched under a guessed name.
    """
    head = user_agent.strip()
    end = 0
    while end < len(head) and head[end] in _TOKEN:
        end += 1
    if end == 0 or (end < len(head) and head[end] not in "/ \t"):
        return None
    return head[:end].lower()


def retrieval_outcome(status: RetrievalStatus | str | None, validity: ContentValidity | str | None) -> str:
    """``retrieved``, ``empty``, or the retrieval status itself (``not_found``, ``challenge_detected``…).

    ``pending`` when nothing has been retrieved yet.
    """
    if status is None:
        return "pending"
    value = RetrievalStatus(status)
    if value in _SUCCESS:
        if validity is not None and ContentValidity(validity) is ContentValidity.EMPTY:
            return RetrievalOutcome.EMPTY.value
        return RetrievalOutcome.RETRIEVED.value
    return value.value


def file_counts(parse: ParseResult) -> FileCounts:
    """Allow, Disallow and Sitemap lines anywhere in the file, including rules before any group."""
    allow = sum(1 for directive in parse.directives if directive.key == "allow")
    disallow = sum(1 for directive in parse.directives if directive.key == "disallow")
    return FileCounts(allow=allow, disallow=disallow, sitemaps=len(parse.sitemaps), groups=len(parse.groups))


def _empty(parse: ParseResult) -> bool:
    """No directive at all: an empty body, or only blank lines and comments. Nothing to match."""
    return all(directive.key is None for directive in parse.directives)


def assess_own_agent(
    parse: ParseResult | None,
    user_agent: str,
    *,
    profile: ParserProfile = ParserProfile.RFC9309,
) -> OwnAgentAssessment:
    """Which group applies to the configured identity, if any. ``parse`` is ``None`` without a usable file."""
    token = product_token(user_agent)
    if parse is None or _empty(parse) or token is None:
        return OwnAgentAssessment(
            token=token,
            match=AgentMatch.NOT_APPLICABLE,
            matched_token=None,
            group_lines=(),
            allow=0,
            disallow=0,
        )
    selection = select_group(parse, token, profile=profile)
    match = {
        GroupSource.NAMED: AgentMatch.MATCHED,
        GroupSource.WILDCARD: AgentMatch.WILDCARD,
        GroupSource.NONE: AgentMatch.NO_MATCH,
    }[selection.source]
    return OwnAgentAssessment(
        token=token,
        match=match,
        matched_token=selection.matched_token,
        group_lines=selection.group_lines,
        allow=sum(1 for rule in selection.rules if rule.allow),
        disallow=sum(1 for rule in selection.rules if not rule.allow),
    )
