"""Group selection, path matching, and the effective policy.

Three decisions live here, and they are separate on purpose.

**Which group applies to a crawler** (RFC 9309 section 2.2.1). Exact,
case-insensitive comparison of the product token; the union of every group that
names it; otherwise the ``*`` groups; otherwise nothing is disallowed. Real
crawlers add fallbacks on top of that — ``Googlebot-News`` reads the
``Googlebot`` group when it has none of its own — so the rule set is per
profile, declaratively, rather than one hard-coded reading the legacy system
described in prose and never implemented (``docs/AUDIT.md`` R-07).

**Which rule wins** (RFC 9309 section 2.2.2). The longest matching pattern, and
on an equal length ``Allow`` wins. The deciding rule is carried by identity, so
two rules that normalise to the same text are still distinguishable; the legacy
matcher looked the winner up by value and reported the wrong line
(``docs/AUDIT.md`` R-06).

**What a crawler must assume when there are no rules to apply** (RFC 9309
section 2.3.1) — see :func:`effective_policy`, which is where this system is
deliberately more conservative than the RFC's "MAY".

Matching is linear-time by construction. The legacy parser compiled each rule
into a regex with ``.*`` per ``*``, which backtracks catastrophically on a
pattern like ``/*a*b*c*d*e*f*`` (``docs/AUDIT.md`` R-01). There is no regex
here: a pattern is split on ``*`` once and the literal pieces are found in
order with ``str.find``, which cannot backtrack.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum, unique
from typing import Final

from robots_intel.domain.errors import ParserProfileError
from robots_intel.domain.robots.models import ParseResult, RobotsRule, RuleMatch, UserAgentGroup
from robots_intel.domain.status import (
    BotVerdict,
    EffectivePolicyStatus,
    ParserProfile,
    RetrievalStatus,
)
from robots_intel.domain.urls.normalization import percent_encoded_target

__all__ = [
    "PROFILES",
    "GroupSelection",
    "GroupSource",
    "ProfileBehaviour",
    "behaviour_for",
    "effective_policy",
    "first_crawl_delay",
    "match_path",
    "matches_pattern",
    "select_group",
    "verdict_across",
]


@unique
class GroupSource(StrEnum):
    """Why these rules were chosen for this crawler.

    Reported, because "nothing is disallowed" means two very different things
    depending on whether the file named the crawler and allowed it, or never
    mentioned it and has no ``*`` group at all.
    """

    NAMED = "named"
    WILDCARD = "wildcard"
    NONE = "none"


@dataclass(frozen=True, slots=True)
class ProfileBehaviour:
    """One crawler family's documented reading of a robots.txt.

    Declarative so that adding a profile is a data change plus a test, and so
    that the differences between crawlers are visible in one place instead of
    distributed across branches.
    """

    profile: ParserProfile
    longest_match: bool
    """``True`` for RFC 9309 longest-match precedence; ``False`` for the 1994
    draft's first-match-wins."""
    allow_wins_ties: bool
    supports_wildcards: bool
    """``False`` for the 1994 draft, where ``*`` in a path is a literal
    character and only prefix matching exists."""
    fallbacks: dict[str, tuple[str, ...]] = field(default_factory=dict)
    """Token to the tokens it falls back to, in order, when it has no group of
    its own."""


_GOOGLE_FALLBACKS: Final[dict[str, tuple[str, ...]]] = {
    "googlebot-news": ("googlebot",),
    "googlebot-image": ("googlebot",),
    "googlebot-video": ("googlebot",),
    "googlebot-mobile": ("googlebot",),
    "storebot-google": ("googlebot",),
    "googleother": ("googlebot",),
    "adsbot-google-mobile": ("adsbot-google",),
}
"""Google's documented specialised-crawler fallback.

``Googlebot-News`` uses its own group when the file has one and the
``Googlebot`` group when it does not. ``Google-Extended`` and ``AdsBot-Google``
are deliberately **absent**: Google documents that neither falls back to
``Googlebot``, so a file that disallows ``Googlebot`` does not thereby disallow
them, and inventing a fallback would report a restriction that is not there.
"""

_BING_FALLBACKS: Final[dict[str, tuple[str, ...]]] = {
    "bingbot": ("msnbot",),
    "adidxbot": ("bingbot", "msnbot"),
    "bingpreview": ("bingbot", "msnbot"),
}
"""Bing documents that bingbot honours directives addressed to the retired
``msnbot`` name, so a file written before 2012 still governs it."""

_YANDEX_FALLBACKS: Final[dict[str, tuple[str, ...]]] = {
    "yandexbot": ("yandex",),
    "yandexnews": ("yandexbot", "yandex"),
    "yandeximages": ("yandexbot", "yandex"),
    "yandexmetrika": ("yandex",),
}
"""Yandex documents that every one of their robots honours a ``Yandex`` group."""

PROFILES: Final[dict[ParserProfile, ProfileBehaviour]] = {
    ParserProfile.RFC9309: ProfileBehaviour(
        profile=ParserProfile.RFC9309,
        longest_match=True,
        allow_wins_ties=True,
        supports_wildcards=True,
    ),
    ParserProfile.GOOGLE: ProfileBehaviour(
        profile=ParserProfile.GOOGLE,
        longest_match=True,
        allow_wins_ties=True,
        supports_wildcards=True,
        fallbacks=_GOOGLE_FALLBACKS,
    ),
    ParserProfile.BING: ProfileBehaviour(
        profile=ParserProfile.BING,
        longest_match=True,
        allow_wins_ties=True,
        supports_wildcards=True,
        fallbacks=_BING_FALLBACKS,
    ),
    ParserProfile.YANDEX: ProfileBehaviour(
        profile=ParserProfile.YANDEX,
        longest_match=True,
        allow_wins_ties=True,
        supports_wildcards=True,
        fallbacks=_YANDEX_FALLBACKS,
    ),
    ParserProfile.LEGACY_1994: ProfileBehaviour(
        profile=ParserProfile.LEGACY_1994,
        longest_match=False,
        allow_wins_ties=False,
        supports_wildcards=False,
    ),
}


@dataclass(frozen=True, slots=True)
class GroupSelection:
    """The rules that apply to one crawler, and where they came from."""

    token: str
    source: GroupSource
    groups: tuple[UserAgentGroup, ...]
    rules: tuple[RobotsRule, ...]
    matched_token: str | None
    """The token the file actually named, which may be a fallback rather than
    the crawler's own name."""
    profile: ParserProfile

    @property
    def group_lines(self) -> tuple[int, ...]:
        return tuple(group.start_line for group in self.groups)

    @property
    def multiple_groups(self) -> bool:
        """Did more than one group name this crawler?

        Worth reporting on its own: it is almost always an accident, and the
        union of two groups written months apart is rarely what either author
        intended.
        """
        return len(self.groups) > 1

    @property
    def crawl_delays(self) -> tuple[tuple[int, str], ...]:
        return tuple(delay for group in self.groups for delay in group.crawl_delays)


def behaviour_for(profile: ParserProfile) -> ProfileBehaviour:
    """The profile's rules. Raises rather than falling back to RFC 9309.

    A silent fallback would report a Yandex verdict as an RFC 9309 one, which
    is a wrong answer presented with full confidence.
    """
    try:
        return PROFILES[profile]
    except KeyError as error:
        raise ParserProfileError(str(profile)) from error


def select_group(
    result: ParseResult,
    token: str,
    *,
    profile: ParserProfile = ParserProfile.RFC9309,
) -> GroupSelection:
    """Choose the rules that apply to ``token``.

    Order: the groups naming the token exactly, then the profile's fallback
    tokens in order, then the ``*`` groups, then nothing. Comparison is
    case-insensitive on the token as written in the file; ``*`` is never matched
    as a name, so a crawler literally called ``*`` does not exist.
    """
    behaviour = behaviour_for(profile)
    wanted = token.strip().lower()

    for candidate in (wanted, *behaviour.fallbacks.get(wanted, ())):
        if candidate == "*":
            break
        groups = _groups_naming(result, candidate)
        if groups:
            return _selection(wanted, GroupSource.NAMED, groups, candidate, profile)

    wildcard = _groups_naming(result, "*")
    if wildcard:
        return _selection(wanted, GroupSource.WILDCARD, wildcard, "*", profile)
    return _selection(wanted, GroupSource.NONE, (), None, profile)


def match_path(
    selection: GroupSelection,
    path: str,
    query: str = "",
) -> RuleMatch:
    """Decide whether ``path`` is allowed, and by which rule.

    ``path`` and ``query`` go through the same normalisation as the rule
    patterns — one regime for both, which is the whole point of
    ``percent_encoded_target`` and the fix for ``docs/AUDIT.md`` R-05.

    With no matching rule the path is allowed: RFC 9309 section 2.2.2 says a
    crawler may access anything no rule disallows. ``deciding_rule`` is then
    ``None``, so a report can say "no rule mentions this path" rather than
    implying a rule permitted it.
    """
    behaviour = behaviour_for(selection.profile)
    target = percent_encoded_target(path, query)
    winner = _winning_rule(selection.rules, target, behaviour)
    return RuleMatch(
        path=path if not query else f"{path}?{query}",
        normalized_path=target,
        allowed=winner is None or winner.allow,
        deciding_rule=winner,
        profile=selection.profile,
    )


def verdict_across(matches: tuple[RuleMatch, ...]) -> BotVerdict:
    """The verdict across the probe paths.

    With no probe paths there is nothing to report, so the answer is ``UNKNOWN``
    rather than ``ALLOWED``: an empty test proves nothing, and saying otherwise
    would turn "we did not check" into "you may crawl".
    """
    if not matches:
        return BotVerdict.UNKNOWN
    allowed = sum(1 for match in matches if match.allowed)
    if allowed == len(matches):
        return BotVerdict.ALLOWED
    if allowed == 0:
        return BotVerdict.FULLY_BLOCKED
    return BotVerdict.PARTIALLY_BLOCKED


def first_crawl_delay(selection: GroupSelection) -> float | None:
    """The first numeric ``Crawl-delay`` in the selected groups.

    The first rather than the smallest or the last: no specification says which
    of several wins, so the file's own order is the only defensible choice, and
    the parser has already warned that there is more than one.
    """
    for _line, raw in selection.crawl_delays:
        try:
            value = float(raw)
        except ValueError:
            continue
        if value >= 0:
            return value
    return None


def matches_pattern(pattern: str, target: str, *, wildcards: bool = True) -> bool:
    """Does ``pattern`` match ``target``?

    A robots pattern matches a **prefix** of the path unless it ends with
    ``$``, in which case it must match the whole path. ``*`` matches any
    sequence of characters, including none.

    Linear and non-backtracking: the pattern is split on ``*`` once and each
    literal piece is located with ``str.find``, left to right. A pathological
    pattern costs time proportional to the product of the two lengths and
    nothing worse, which is the property ``docs/AUDIT.md`` R-01 asks for.
    """
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern

    if not wildcards:
        # The 1994 draft has no wildcards: ``*`` is an ordinary character and
        # matching is a plain prefix test.
        return target == body if anchored else target.startswith(body)

    pieces = body.split("*")
    if not target.startswith(pieces[0]):
        return False
    position = len(pieces[0])

    for piece in pieces[1:-1]:
        found = target.find(piece, position)
        if found < 0:
            return False
        position = found + len(piece)

    if len(pieces) == 1:
        return position == len(target) if anchored else True

    last = pieces[-1]
    if not anchored:
        return target.find(last, position) >= 0
    # Anchored: the final piece must sit flush against the end, and there must
    # be room for it after everything already matched.
    return len(target) - len(last) >= position and target.endswith(last)


def effective_policy(
    status: RetrievalStatus,
    http_status: int | None = None,
) -> EffectivePolicyStatus:
    """What a compliant crawler must assume, given how the retrieval went.

    RFC 9309 section 2.3.1, with one deliberate narrowing. The RFC says that on
    a 4xx a crawler **MAY** behave as if no robots.txt existed, which would make
    a 401, a 403 and a 429 all read as permission to crawl the entire site. This
    system does not do that:

    * a **401 or 403** is the origin declining to tell us its rules, and is
      reported as ``UNKNOWN``;
    * a **429**, a challenge or any other refusal is ``UNKNOWN`` for the same
      reason, and the taxonomy says so explicitly;
    * a **404 or 410**, which really does mean "there is no robots.txt here",
      is ``FULL_ALLOW``.

    "MAY" is permission, not obligation, so being conservative here is
    compliant. The brief's rule — an unreadable robots.txt is never reported as
    permission to crawl — is the one that decides it, and the difference from
    the legacy system (which collapsed every failure into ``UNKNOWN``, losing
    both ``FULL_ALLOW`` and ``FULL_DISALLOW``) is recorded in ADR 0008.
    """
    if status in (RetrievalStatus.SUCCESS, RetrievalStatus.REDIRECTED_SUCCESS):
        return EffectivePolicyStatus.RULES_APPLY
    if status is RetrievalStatus.NOT_FOUND:
        return EffectivePolicyStatus.FULL_ALLOW
    if status in (
        RetrievalStatus.SERVER_ERROR,
        RetrievalStatus.TIMEOUT,
        RetrievalStatus.CONNECTION_FAILURE,
        RetrievalStatus.DNS_FAILURE,
        RetrievalStatus.TLS_FAILURE,
    ):
        # Section 2.3.1.4: unreachable means complete disallow.
        return EffectivePolicyStatus.FULL_DISALLOW
    if status is RetrievalStatus.CLIENT_ERROR:
        return _policy_for_client_error(http_status)
    return EffectivePolicyStatus.UNKNOWN


def _policy_for_client_error(http_status: int | None) -> EffectivePolicyStatus:
    if http_status is None:
        return EffectivePolicyStatus.UNKNOWN
    if http_status in _DECLINED_STATUSES:
        return EffectivePolicyStatus.UNKNOWN
    if _CLIENT_ERROR_FLOOR <= http_status < _SERVER_ERROR_FLOOR:
        return EffectivePolicyStatus.FULL_ALLOW
    return EffectivePolicyStatus.UNKNOWN


_CLIENT_ERROR_FLOOR: Final = 400
_SERVER_ERROR_FLOOR: Final = 500
_DECLINED_STATUSES: Final = frozenset({401, 403, 407, 429, 451})
"""4xx codes that are a refusal to answer rather than an absent file.

401 and 407 demand credentials, 403 declines, 429 throttles, 451 is a legal
block. None of them says "there is no robots.txt", so none of them may become
``FULL_ALLOW``.
"""


# --------------------------------------------------------------------------- #


def _groups_naming(result: ParseResult, token: str) -> tuple[UserAgentGroup, ...]:
    return tuple(group for group in result.groups if token in group.tokens)


def _selection(
    token: str,
    source: GroupSource,
    groups: tuple[UserAgentGroup, ...],
    matched: str | None,
    profile: ParserProfile,
) -> GroupSelection:
    return GroupSelection(
        token=token,
        source=source,
        groups=groups,
        rules=tuple(rule for group in groups for rule in group.rules),
        matched_token=matched,
        profile=profile,
    )


def _winning_rule(
    rules: tuple[RobotsRule, ...],
    target: str,
    behaviour: ProfileBehaviour,
) -> RobotsRule | None:
    """The rule that decides ``target``, or ``None`` if none matches.

    An empty-valued rule is skipped: an empty ``Disallow:`` means "nothing is
    disallowed", so it must match no path. It is still recorded as a directive
    and reported — it just does not participate here.
    """
    winner: RobotsRule | None = None
    for rule in rules:
        if rule.empty_value:
            continue
        if not matches_pattern(rule.normalized_pattern, target, wildcards=behaviour.supports_wildcards):
            continue
        if not behaviour.longest_match:
            # First match wins, so the first one found is the answer.
            return rule
        winner = _better(winner, rule, allow_wins_ties=behaviour.allow_wins_ties)
    return winner


def _better(
    current: RobotsRule | None,
    candidate: RobotsRule,
    *,
    allow_wins_ties: bool,
) -> RobotsRule:
    """Longest pattern wins; on an equal length, ``Allow`` wins.

    Ties beyond that keep the rule found first, so the reported line number is
    the earlier one in the file — which is the one an operator will look at.
    """
    if current is None:
        return candidate
    if candidate.specificity > current.specificity:
        return candidate
    tied = candidate.specificity == current.specificity
    if tied and allow_wins_ties and candidate.allow and not current.allow:
        return candidate
    return current
