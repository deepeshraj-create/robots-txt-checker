"""Gate 8: the matcher agrees with a naïve reference implementation (brief §7.5).

The reference is written to be obviously right, not fast: a backtracking
recursion over the pattern for one pattern, and "check every rule, keep the
best" for a decision. The production matcher is linear and non-backtracking
(``matches_pattern``); these properties say the two never differ.

Also the two RFC 9309 encoding regressions the official fixtures found in Stage 8
(``test_official_examples.py``): a literal ``*``/``$`` in a URL, and ``:``/``/`` in
a query.
"""

from __future__ import annotations

from functools import cache

from hypothesis import example, given, settings
from hypothesis import strategies as st

from robots_intel.domain.robots.matcher import match_path, matches_pattern, select_group
from robots_intel.domain.robots.models import RobotsRule
from robots_intel.domain.robots.parser import parse_robots_text
from robots_intel.domain.status import ParserProfile
from robots_intel.domain.urls.normalization import normalize_rule_pattern, percent_encoded_target


def reference_matches(pattern: str, target: str) -> bool:
    """Backtracking reference: ``*`` is any run, a final ``$`` anchors, otherwise a prefix match."""
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern

    @cache
    def walk(i: int, j: int) -> bool:
        if i == len(body):
            return j == len(target) if anchored else True
        if body[i] == "*":
            return any(walk(i + 1, k) for k in range(j, len(target) + 1))
        return j < len(target) and target[j] == body[i] and walk(i + 1, j + 1)

    return walk(0, 0)


def reference_decision(rules: tuple[RobotsRule, ...], target: str) -> bool:
    """Every rule checked; longest wins; Allow wins a tie; no match allows."""
    best: RobotsRule | None = None
    for rule in rules:
        if rule.empty_value or not reference_matches(rule.normalized_pattern, target):
            continue
        if (
            best is None
            or rule.specificity > best.specificity
            or (rule.specificity == best.specificity and rule.allow and not best.allow)
        ):
            best = rule
    return best is None or best.allow


ALPHABET = st.sampled_from(["/", "a", "b", ".", "*"])
patterns = st.builds(
    lambda parts, anchor: "/" + "".join(parts) + ("$" if anchor else ""),
    st.lists(ALPHABET, max_size=6),
    st.booleans(),
)
targets = st.builds(
    lambda parts: "/" + "".join(parts), st.lists(st.sampled_from(["/", "a", "b", "."]), max_size=8)
)


@settings(max_examples=1500, deadline=None)
@given(patterns, targets)
def test_matches_pattern_agrees_with_the_reference(pattern: str, target: str) -> None:
    assert matches_pattern(pattern, target) is reference_matches(pattern, target)


@settings(max_examples=500, deadline=None)
@given(st.lists(st.tuples(st.booleans(), patterns), min_size=1, max_size=6), st.lists(targets, max_size=10))
def test_match_path_agrees_with_the_reference_decision(
    rules: list[tuple[bool, str]], paths: list[str]
) -> None:
    text = "User-agent: bot\n" + "".join(f"{'Allow' if allow else 'Disallow'}: {p}\n" for allow, p in rules)
    selection = select_group(parse_robots_text(text), "bot", profile=ParserProfile.RFC9309)
    for path in paths:
        target = percent_encoded_target(path, "")
        assert match_path(selection, path).allowed is reference_decision(selection.rules, target)


@settings(max_examples=500, deadline=None)
@given(st.text(alphabet=st.characters(codec="utf-8", exclude_characters="\r\n#"), max_size=20))
@example("$?")
def test_a_rule_written_as_a_literal_path_matches_that_path(text: str) -> None:
    """Whatever the spelling, a rule that is exactly a path (no ``*``, no final ``$``) matches it.

    The final ``$`` is stripped *after* the query is cut off. Found 2026-12-06: in the
    other order, ``"$?"`` became the path ``/$``, an anchored pattern that matches only
    ``/`` — the matcher was right and the generated precondition was wrong.
    """
    path = "/" + text.replace("*", "").split("?", 1)[0].rstrip("$")
    rule = normalize_rule_pattern(path)
    assert matches_pattern(rule, percent_encoded_target(path, ""))


# --------------------------------------------------------------------------- #
# Stage 8 regressions
# --------------------------------------------------------------------------- #


def test_a_literal_star_or_dollar_in_a_url_is_matched_only_by_an_encoded_rule() -> None:
    """RFC 9309 Figure 6. Before Stage 8 the URL kept ``*`` literal and the rule ``%2A`` never matched."""
    assert percent_encoded_target("/a*b$c", "") == "/a%2Ab%24c"
    assert normalize_rule_pattern("/a%2Ab") == "/a%2Ab"
    assert normalize_rule_pattern("/a*b") == "/a*b"  # still a wildcard
    assert normalize_rule_pattern("/a$b") == "/a%24b"  # a mid-pattern $ is literal
    assert normalize_rule_pattern("/a$") == "/a$"  # a final $ is the anchor


def test_colon_and_slash_in_a_query_compare_encoded_on_both_sides() -> None:
    """RFC 9309 Figure 4. A rule and a URL spelling the query either way now agree."""
    assert percent_encoded_target("/r", "u=https://x.y") == "/r?u=https%3A%2F%2Fx.y"
    assert normalize_rule_pattern("/r?u=https://") == "/r?u=https%3A%2F%2F"
    assert normalize_rule_pattern("/r?u=https%3a%2f%2f") == "/r?u=https%3A%2F%2F"
    assert normalize_rule_pattern("/*?sort=") == "/*?sort="
