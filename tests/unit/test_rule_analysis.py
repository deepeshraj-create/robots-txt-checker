"""Stage 8: per-rule analysis (brief §7.5), checked against the matcher itself.

The load-bearing tests are the two properties at the end: whatever
``covers`` says is true for every generated path, and a rule reported as
shadowed, redundant or unreachable is never the rule ``match_path`` picks.
"""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from robots_intel.domain.robots.matcher import match_path, matches_pattern, select_group
from robots_intel.domain.robots.parser import parse_robots_text
from robots_intel.domain.robots.rules import (
    RulesReport,
    analyse_rules,
    can_match_any_path,
    covers,
    describe_matching,
    pattern_kind,
)
from robots_intel.domain.status import ParserProfile, Severity, WarningCode


def report(text: str, profile: ParserProfile = ParserProfile.RFC9309) -> RulesReport:
    return analyse_rules(parse_robots_text(text), profile=profile)


def test_each_rule_gets_its_meaning_kind_and_bots() -> None:
    text = "User-agent: GPTBot\nUser-agent: CCBot\nDisallow: /private\nAllow: /*.css$\nDisallow: /\n"
    result = report(text)
    private, css, everything = result.analyses
    assert private.matching == "prefix"
    assert private.meaning == "Blocks every path that starts with '/private'."
    assert private.applies_to == ("gptbot", "ccbot")
    assert css.matching == "anchored"
    assert "ending exactly there" in css.meaning
    assert everything.meaning == "Blocks every path on the site."
    assert result.warnings == ()


def test_a_longer_disallow_is_not_shadowed_by_a_shorter_allow() -> None:
    """RFC 9309 5.2: the longest match wins, so both rules are live."""
    result = report("User-agent: foobot\nAllow: /example/page/\nDisallow: /example/page/disallowed.gif\n")
    assert all(a.beaten_by is None for a in result.analyses)


def test_an_identical_allow_shadows_the_disallow() -> None:
    result = report("User-agent: *\nDisallow: /folder\nAllow: /folder\n")
    disallow, allow = result.analyses
    assert disallow.shadowed
    assert disallow.beaten_by is allow.rule
    assert disallow.conflicts_with == (allow.rule,)
    assert "Allow wins a tie" in disallow.explanation
    (warning,) = result.warnings
    assert warning.code is WarningCode.SHADOWED_RULE
    assert warning.lines == (2, 3)


def test_a_rule_inside_a_wider_rule_of_the_same_kind_is_redundant_only_when_it_loses() -> None:
    # Under longest match the longer rule wins, so neither is redundant.
    assert all(a.beaten_by is None for a in report("User-agent: *\nDisallow: /a\nDisallow: /a/b\n").analyses)
    # A repeated rule is: the first copy wins.
    first, second = report("User-agent: *\nDisallow: /a\nDisallow: /a\n").analyses
    assert first.beaten_by is None
    assert second.redundant
    assert second.beaten_by is first.rule
    (warning,) = report("User-agent: *\nDisallow: /a\nDisallow: /a\n").warnings
    assert (warning.code, warning.severity) == (WarningCode.REDUNDANT_RULE, Severity.INFO)


def test_under_first_match_an_earlier_wider_rule_shadows_a_later_one() -> None:
    text = "User-agent: *\nDisallow: /\nAllow: /public\n"
    assert all(a.beaten_by is None for a in report(text).analyses)
    _, allow = report(text, ParserProfile.LEGACY_1994).analyses
    assert allow.shadowed
    assert "first matching rule" in allow.explanation


def test_a_path_missing_its_slash_is_normalised_by_the_parser_and_stays_live() -> None:
    """The parser warns (``path_missing_leading_slash``) and matches it as ``/admin``."""
    result = report("User-agent: *\nDisallow: admin\n")
    (analysis,) = result.analyses
    assert analysis.rule.normalized_pattern == "/admin"
    assert not analysis.unreachable
    assert result.warnings == ()


def test_a_rule_before_any_user_agent_applies_to_no_crawler() -> None:
    result = report("Disallow: /x\nUser-agent: *\nDisallow: /y\n")
    orphan = result.for_line(1)
    assert orphan is not None
    assert orphan.unreachable
    assert orphan.applies_to == ()
    assert result.for_line(99) is None


def test_an_empty_disallow_is_reported_and_takes_no_part() -> None:
    (analysis,) = report("User-agent: *\nDisallow:\n").analyses
    assert analysis.meaning.startswith("Allows everything")
    assert not analysis.shadowed
    assert not analysis.redundant
    assert not analysis.unreachable


def test_wildcard_star_prefix_is_reachable_and_a_mid_wildcard_outer_covers_nothing_else() -> None:
    text = "User-agent: a\nDisallow: *.gif$\nUser-agent: b\nDisallow: /a*b\n"
    star, mid = (group.rules[0] for group in parse_robots_text(text).groups)
    assert can_match_any_path(star)
    assert not covers(mid, star)
    assert covers(mid, mid)


@pytest.mark.parametrize(
    ("pattern", "kind", "words"),
    [
        ("/", "prefix", "every path on the site"),
        ("/*", "wildcard", "every path on the site"),
        ("/$", "anchored", "exactly the path '/'"),
        ("/fish*.php", "wildcard", "where '*' stands for any run of characters"),
    ],
)
def test_pattern_descriptions(pattern: str, kind: str, words: str) -> None:
    rule = parse_robots_text(f"User-agent: *\nDisallow: {pattern}\n").groups[0].rules[0]
    assert pattern_kind(rule) == kind
    assert words in describe_matching(rule)


def test_legacy_profile_describes_star_as_literal() -> None:
    rule = parse_robots_text("User-agent: *\nDisallow: /a*\n").groups[0].rules[0]
    assert "ordinary characters" in describe_matching(rule, wildcards=False)
    (analysis,) = report("User-agent: *\nDisallow: *x\n", ParserProfile.LEGACY_1994).analyses
    assert analysis.unreachable


# --------------------------------------------------------------------------- #
# properties: the analysis agrees with the matcher
# --------------------------------------------------------------------------- #

_PIECES = st.sampled_from(["/", "a", "b", "/a", "/b", "*", ".", "x"])
patterns = st.builds(
    lambda parts, anchor: "".join(parts) + ("$" if anchor else ""),
    st.lists(_PIECES, min_size=1, max_size=4),
    st.booleans(),
)
paths = st.builds(
    lambda parts: "/" + "".join(parts), st.lists(st.sampled_from(["a", "b", "/", ".", "x"]), max_size=6)
)


@settings(max_examples=400, deadline=None)
@given(patterns, patterns, st.lists(paths, min_size=1, max_size=15), st.booleans())
def test_covers_is_sound(outer: str, inner: str, targets: list[str], wildcards: bool) -> None:
    groups = parse_robots_text(f"User-agent: a\nDisallow: {outer}\nUser-agent: b\nDisallow: {inner}\n").groups
    first, second = groups[0].rules[0], groups[1].rules[0]
    if covers(first, second, wildcards=wildcards):
        for target in targets:
            if matches_pattern(second.normalized_pattern, target, wildcards=wildcards):
                assert matches_pattern(first.normalized_pattern, target, wildcards=wildcards)


@settings(max_examples=300, deadline=None)
@given(
    st.lists(st.tuples(st.booleans(), patterns), min_size=1, max_size=6),
    st.lists(paths, min_size=1, max_size=20),
    st.sampled_from(list(ParserProfile)),
)
def test_a_rule_reported_dead_never_decides(
    rules: list[tuple[bool, str]], targets: list[str], profile: ParserProfile
) -> None:
    text = "User-agent: bot\n" + "".join(f"{'Allow' if allow else 'Disallow'}: {p}\n" for allow, p in rules)
    parse = parse_robots_text(text)
    analyses = analyse_rules(parse, profile=profile).analyses
    dead = {a.rule.line for a in analyses if a.beaten_by or a.unreachable}
    selection = select_group(parse, "bot", profile=profile)
    for target in targets:
        decided = match_path(selection, target).deciding_rule
        assert decided is None or decided.line not in dead
