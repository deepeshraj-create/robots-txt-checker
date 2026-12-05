"""Per-rule analysis: what each rule means, and whether it can ever decide anything. Stage 8.

Brief §7.5 "Per-rule analysis". Pure: it reads a :class:`ParseResult` and
returns one :class:`RuleAnalysis` per ``Allow``/``Disallow`` line, plus warnings.
ADR 0020.

A rule that can never decide a path is reported, never silently dropped, and
for one of three reasons:

* **shadowed** — every path it matches is also matched by a rule of the
  *opposite* kind that beats it, so its intent never takes effect;
* **redundant** — the same, but the rule that beats it is of the *same* kind,
  so deleting it changes nothing;
* **unreachable** — it can match no path at all (a pattern that does not start
  with ``/`` or ``*``, since every URL path does), or it sits before any
  ``User-agent`` line and so applies to no crawler.

"Every path it matches is also matched" is decided by :func:`covers`, which is
**sound and incomplete**: when it says yes, it is true for every path; it says
no for some pairs where a full containment check would say yes (a covering
pattern with a ``*`` in the middle). A rule it misses is reported as live,
which is the safe direction — a rule wrongly reported dead would invite an
operator to delete a rule that matters.

Whether one rule beats another follows the profile's precedence exactly as
:func:`robots_intel.domain.robots.matcher.match_path` applies it: longest
pattern, ``Allow`` on a tie, the earlier line on a further tie; or first match
for ``legacy_1994``. For a longest-match profile the result does not depend on
the path, which is what makes "beats it wherever both match" decidable.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from robots_intel.domain.robots.matcher import ProfileBehaviour, behaviour_for
from robots_intel.domain.robots.models import AnalysisWarning, ParseResult, RobotsRule, RuleAnalysis
from robots_intel.domain.status import ParserProfile, Severity, WarningCode

__all__ = [
    "RulesReport",
    "analyse_rules",
    "can_match_any_path",
    "covers",
    "describe_matching",
    "pattern_kind",
]


@dataclass(frozen=True, slots=True)
class RulesReport:
    analyses: tuple[RuleAnalysis, ...]
    """One per rule, in file order. Empty ``Disallow:`` lines are included (they allow everything)."""
    warnings: tuple[AnalysisWarning, ...]
    """``shadowed_rule``, ``redundant_rule`` and ``unreachable_rule``, one per affected rule."""

    def for_line(self, line: int) -> RuleAnalysis | None:
        return next((a for a in self.analyses if a.rule.line == line), None)


def pattern_kind(rule: RobotsRule) -> str:
    """``anchored`` (ends in ``$``), ``wildcard`` (contains ``*``) or ``prefix``."""
    if rule.is_anchored:
        return "anchored"
    if rule.has_wildcard:
        return "wildcard"
    return "prefix"


def describe_matching(rule: RobotsRule, *, wildcards: bool = True) -> str:
    """Which URL paths the pattern matches, in words."""
    pattern = rule.normalized_pattern
    if rule.empty_value:
        return "no path (an empty value)"
    if not can_match_any_path(rule, wildcards=wildcards):
        return f"no path: {pattern!r} does not start with '/', and every URL path does"
    if not wildcards:
        return f"every path that starts with {pattern!r} ('*' and '$' are ordinary characters here)"
    return _describe_wildcard_pattern(rule)


def _describe_wildcard_pattern(rule: RobotsRule) -> str:
    pattern = rule.normalized_pattern
    body = pattern[:-1] if rule.is_anchored else pattern
    if not rule.is_anchored and body.rstrip("*") in ("", "/"):
        return "every path on the site"
    if rule.is_anchored and "*" not in body:
        return f"exactly the path {body!r} and nothing longer"
    if "*" not in body:
        return f"every path that starts with {body!r}"
    ending = ", ending exactly there" if rule.is_anchored else ""
    return f"every path that fits {body!r}, where '*' stands for any run of characters{ending}"


def can_match_any_path(rule: RobotsRule, *, wildcards: bool = True) -> bool:
    """Could this pattern match at least one URL path? Paths always start with ``/``."""
    if rule.empty_value or not rule.normalized_pattern:
        return False
    first = rule.normalized_pattern[0]
    return first == "/" or (wildcards and first == "*")


def _literal_prefix(rule: RobotsRule, *, wildcards: bool) -> str:
    """The fixed text every path the rule matches must start with."""
    body = rule.normalized_pattern[:-1] if rule.is_anchored and wildcards else rule.normalized_pattern
    if wildcards:
        return body.split("*", 1)[0]
    return body


def covers(outer: RobotsRule, inner: RobotsRule, *, wildcards: bool = True) -> bool:
    """Does ``outer`` match every path ``inner`` matches? Sound, deliberately incomplete.

    True when ``outer`` is a plain prefix (a trailing ``*`` is a no-op, RFC 9309
    and Google alike) of the fixed text every ``inner`` path starts with, or
    when the two patterns are the same. An anchored or mid-wildcard ``outer``
    covers only an identical pattern.
    """
    if not can_match_any_path(outer, wildcards=wildcards) or not can_match_any_path(
        inner, wildcards=wildcards
    ):
        return False
    if outer.normalized_pattern == inner.normalized_pattern:
        return True
    if wildcards:
        if outer.is_anchored:
            return False
        stem = outer.normalized_pattern.rstrip("*")
        if "*" in stem:
            return False
        if stem == "":
            return True
    else:
        stem = outer.normalized_pattern
    return _literal_prefix(inner, wildcards=wildcards).startswith(stem)


def _beats(winner: RobotsRule, loser: RobotsRule, behaviour: ProfileBehaviour, order: dict[int, int]) -> bool:
    """Does ``winner`` decide wherever both match? Mirrors ``matcher._better`` / first match."""
    earlier = order[id(winner)] < order[id(loser)]
    if not behaviour.longest_match:
        return earlier
    if winner.specificity != loser.specificity:
        return winner.specificity > loser.specificity
    if behaviour.allow_wins_ties and winner.allow != loser.allow:
        return winner.allow
    return earlier


class _CoverIndex:
    """The rules of one group, indexed by what :func:`covers` compares. Stage 8 performance fix.

    ``covers(outer, inner)`` is true only when the two patterns are identical, or
    when ``outer``'s stem (its pattern without trailing ``*``; the whole pattern
    without wildcards) is a prefix of ``inner``'s literal prefix. So the rules
    that can cover ``inner`` are the identical-pattern bucket plus, for each
    distinct stem length, the bucket of that prefix of ``inner``'s literal
    prefix. Within a bucket rules are in file order; the first that beats is
    the bucket's answer and the earliest across buckets is the answer, which is
    exactly what scanning every rule in file order returned. Cost per rule is
    bounded by the number of distinct stem lengths, not the number of rules.
    """

    __slots__ = ("_by_pattern", "_by_stem", "_same_text", "_stem_lengths", "_wildcards")

    def __init__(self, rules: Sequence[RobotsRule], *, wildcards: bool) -> None:
        self._wildcards = wildcards
        self._by_pattern: dict[str, list[RobotsRule]] = {}
        self._by_stem: dict[str, list[RobotsRule]] = {}
        self._same_text: dict[tuple[str, bool], list[RobotsRule]] = {}
        seen: dict[tuple[str, bool], int] = {}
        for rule in rules:
            if not rule.empty_value:
                self._same_text.setdefault((rule.normalized_pattern, rule.allow), []).append(rule)
            if not can_match_any_path(rule, wildcards=wildcards):
                continue
            # A later copy of the same (pattern, kind) can beat a rule only where an earlier
            # copy also does (they differ only in line order), so two copies are enough: the
            # second stands in when the first is the rule being analysed. Without this cap
            # a file of repeated lines is quadratic again.
            key = (rule.normalized_pattern, rule.allow)
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > 2:  # noqa: PLR2004 - "the first copy, and one in case it is the rule itself"
                continue
            self._by_pattern.setdefault(rule.normalized_pattern, []).append(rule)
            stem = self._stem(rule)
            if stem is not None:
                self._by_stem.setdefault(stem, []).append(rule)
        self._stem_lengths = sorted({len(stem) for stem in self._by_stem})

    def _stem(self, rule: RobotsRule) -> str | None:
        if not self._wildcards:
            return rule.normalized_pattern
        if rule.is_anchored:
            return None
        stem = rule.normalized_pattern.rstrip("*")
        return None if "*" in stem else stem

    def conflicts(self, rule: RobotsRule) -> tuple[RobotsRule, ...]:
        """Non-empty rules of the opposite kind with the identical pattern, in file order."""
        return tuple(self._same_text.get((rule.normalized_pattern, not rule.allow), ()))

    def first_beating(
        self, rule: RobotsRule, behaviour: ProfileBehaviour, order: dict[int, int]
    ) -> RobotsRule | None:
        """The earliest rule that covers ``rule`` and beats it, as a scan in file order finds it."""
        prefix = _literal_prefix(rule, wildcards=self._wildcards)
        buckets = [self._by_pattern.get(rule.normalized_pattern, [])]
        for length in self._stem_lengths:
            if length > len(prefix):
                break
            buckets.append(self._by_stem.get(prefix[:length], []))
        best: RobotsRule | None = None
        for bucket in buckets:
            for other in bucket:
                if best is not None and order[id(other)] >= order[id(best)]:
                    break
                if other is not rule and _beats(other, rule, behaviour, order):
                    best = other
                    break
        return best


def _label(rule: RobotsRule) -> str:
    return f"line {rule.line} ({'Allow' if rule.allow else 'Disallow'}: {rule.pattern})"


def analyse_rules(parse: ParseResult, *, profile: ParserProfile = ParserProfile.RFC9309) -> RulesReport:
    """Every rule in the file, analysed within its own group under ``profile``."""
    behaviour = behaviour_for(profile)
    wildcards = behaviour.supports_wildcards
    analyses: list[RuleAnalysis] = []
    warnings: list[AnalysisWarning] = []

    for group in parse.groups:
        order = {id(rule): index for index, rule in enumerate(group.rules)}
        index = _CoverIndex(group.rules, wildcards=wildcards)
        for rule in group.rules:
            analysis = _analyse(rule, group.tokens, behaviour, order, index)
            analyses.append(analysis)
            warnings.extend(_warnings_for(analysis))

    for rule in parse.rules_outside_group:
        analysis = RuleAnalysis(
            rule=rule,
            meaning=_meaning(rule, wildcards=wildcards),
            matching=pattern_kind(rule),
            applies_to=(),
            unreachable=True,
            explanation="It comes before any User-agent line, so it belongs to no group and applies "
            "to no crawler (RFC 9309 section 2.2).",
        )
        analyses.append(analysis)
        warnings.extend(_warnings_for(analysis))

    analyses.sort(key=lambda a: a.rule.line)
    warnings.sort(key=lambda w: w.line or 0)
    return RulesReport(tuple(analyses), tuple(warnings))


def _meaning(rule: RobotsRule, *, wildcards: bool) -> str:
    if rule.empty_value:
        return (
            "Allows everything: an empty Disallow disallows nothing."
            if not rule.allow
            else "Matches nothing: an empty Allow has no path."
        )
    verb = "Allows" if rule.allow else "Blocks"
    return f"{verb} {describe_matching(rule, wildcards=wildcards)}."


def _analyse(
    rule: RobotsRule,
    tokens: tuple[str, ...],
    behaviour: ProfileBehaviour,
    order: dict[int, int],
    index: _CoverIndex,
) -> RuleAnalysis:
    wildcards = behaviour.supports_wildcards
    meaning = _meaning(rule, wildcards=wildcards)
    conflicts = index.conflicts(rule)
    base = RuleAnalysis(
        rule=rule, meaning=meaning, matching=pattern_kind(rule), applies_to=tokens, conflicts_with=conflicts
    )
    if rule.empty_value:
        return replace(base, explanation="It takes part in no match; it is reported, not dropped.")
    if not can_match_any_path(rule, wildcards=wildcards):
        return replace(
            base,
            unreachable=True,
            explanation="It can never match: URL paths always start with '/'. Did you mean "
            f"'/{rule.normalized_pattern}'?",
        )
    beaten_by = index.first_beating(rule, behaviour, order)
    if beaten_by is None:
        return replace(
            base,
            explanation="It decides at least the paths it matches where no longer or tie-winning "
            "rule also matches.",
        )
    same_kind = beaten_by.allow == rule.allow
    why = (
        "it comes first, and this profile uses the first matching rule"
        if not behaviour.longest_match
        else "it is longer"
        if beaten_by.specificity > rule.specificity
        else "Allow wins a tie of equal length"
        if beaten_by.allow != rule.allow
        else "it comes first among identical rules"
    )
    if same_kind:
        explanation = (
            f"Redundant: {_label(beaten_by)} matches every path this rule matches and wins ({why}), "
            "with the same effect. Removing this line changes nothing."
        )
    else:
        explanation = (
            f"Shadowed: {_label(beaten_by)} matches every path this rule matches and wins ({why}), "
            "with the opposite effect. This rule never takes effect."
        )
    return replace(
        base,
        beaten_by=beaten_by,
        shadowed=not same_kind,
        redundant=same_kind,
        explanation=explanation,
    )


def _warnings_for(analysis: RuleAnalysis) -> tuple[AnalysisWarning, ...]:
    line = analysis.rule.line
    if analysis.unreachable:
        return (
            AnalysisWarning(
                WarningCode.UNREACHABLE_RULE,
                Severity.WARNING,
                f"{_label(analysis.rule)}: {analysis.explanation}",
                line,
            ),
        )
    if analysis.beaten_by is None:
        return ()
    lines = (line, analysis.beaten_by.line)
    if analysis.shadowed:
        return (
            AnalysisWarning(
                WarningCode.SHADOWED_RULE, Severity.WARNING, analysis.explanation, line, tuple(sorted(lines))
            ),
        )
    return (
        AnalysisWarning(
            WarningCode.REDUNDANT_RULE, Severity.INFO, analysis.explanation, line, tuple(sorted(lines))
        ),
    )
