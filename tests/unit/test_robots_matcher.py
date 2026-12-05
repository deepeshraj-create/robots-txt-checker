"""Group selection, path matching, parser profiles and the effective policy.

Three findings from the audit are pinned here:

* **R-01**, the ReDoS risk. The legacy matcher compiled each rule into a regex
  with ``.*`` per ``*``, which backtracks catastrophically. The adversarial
  pattern test below has a hard time bound.
* **R-06**, the deciding rule looked up by value. The winner is carried by
  identity, so two rules that normalise identically still report their own
  line.
* **R-07**, crawler-specific fallbacks described in prose and never
  implemented. Each profile's documented behaviour has a test.
"""

from __future__ import annotations

import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from robots_intel.domain.errors import ParserProfileError
from robots_intel.domain.robots.matcher import (
    PROFILES,
    GroupSource,
    behaviour_for,
    effective_policy,
    match_path,
    matches_pattern,
    select_group,
)
from robots_intel.domain.robots.parser import parse_robots_text
from robots_intel.domain.status import (
    EffectivePolicyStatus,
    ParserProfile,
    RetrievalStatus,
)


def decide(document: str, token: str, path: str, **kwargs: object) -> bool:
    profile = kwargs.get("profile", ParserProfile.RFC9309)
    assert isinstance(profile, ParserProfile)
    parsed = parse_robots_text(document)
    selection = select_group(parsed, token, profile=profile)
    head, separator, query = path.partition("?")
    return match_path(selection, head, query if separator else "").allowed


# --------------------------------------------------------------------------- #
# the pattern matcher
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("pattern", "target", "expected"),
    [
        # prefix matching
        ("/admin", "/admin", True),
        ("/admin", "/admin/users", True),
        ("/admin", "/administrator", True),
        ("/admin", "/public", False),
        ("/", "/anything", True),
        ("/", "/", True),
        # case sensitivity: paths are compared exactly
        ("/Admin", "/admin", False),
        ("/admin", "/Admin", False),
        # wildcards
        ("/*.pdf", "/doc.pdf", True),
        ("/*.pdf", "/a/b/doc.pdf", True),
        ("/*.pdf", "/doc.pdf.html", True),
        ("/a*b", "/ab", True),
        ("/a*b", "/axxxb", True),
        ("/a*b", "/ax", False),
        ("/*", "/anything", True),
        ("/*", "/", True),
        ("*", "/anything", True),
        # end anchor
        ("/*.pdf$", "/doc.pdf", True),
        ("/*.pdf$", "/doc.pdf.html", False),
        ("/admin$", "/admin", True),
        ("/admin$", "/admin/", False),
        ("/$", "/", True),
        ("/$", "/x", False),
        ("$", "/", False),
        ("$", "/x", False),
        # several wildcards
        ("/a*b*c", "/axbyc", True),
        ("/a*b*c", "/abc", True),
        ("/a*b*c", "/acb", False),
        ("/a*b*c$", "/axbyc", True),
        ("/a*b*c$", "/axbycd", False),
        # a wildcard may match nothing
        ("/a*", "/a", True),
        ("/*a", "/a", True),
        ("/**a", "/a", True),
    ],
)
def test_the_pattern_matcher(pattern: str, target: str, expected: bool) -> None:
    assert matches_pattern(pattern, target) is expected


@pytest.mark.parametrize(
    ("pattern", "target", "expected"),
    [
        ("/a*b", "/a*b", True),
        ("/a*b", "/axxb", False),
        ("/admin", "/admin/x", True),
        ("/admin$", "/admin", True),
    ],
)
def test_the_1994_draft_treats_a_star_as_an_ordinary_character(
    pattern: str, target: str, expected: bool
) -> None:
    assert matches_pattern(pattern, target, wildcards=False) is expected


ADVERSARIAL = [
    "/" + "*a" * 30,
    "/*a*b*c*d*e*f*g*h*i*j*k*l*m*n*o*p*q*r*s*t*u*v*w*x*y*z",
    "/" + "a*" * 50,
    "/*" * 100,
    "/" + "*" * 500,
    "/a" + "*a" * 40 + "$",
]
TARGETS = ["/" + "a" * 3000, "/" + "ab" * 1500, "/" + "a" * 2999 + "b", "/"]
TIME_BOUND_SECONDS = 0.5


@pytest.mark.parametrize("pattern", ADVERSARIAL)
@pytest.mark.parametrize("target", TARGETS)
def test_an_adversarial_pattern_stays_inside_a_time_bound(pattern: str, target: str) -> None:
    """``docs/AUDIT.md`` R-01.

    A regex with ``.*`` per ``*`` takes exponential time on these. The matcher
    here splits on ``*`` once and scans forward with ``str.find``, which cannot
    backtrack, so each of these is microseconds. The bound is loose on purpose:
    it is asserting that the behaviour is not exponential, not timing the
    machine.
    """
    started = time.perf_counter()
    matches_pattern(pattern, target)
    elapsed = time.perf_counter() - started
    assert elapsed < TIME_BOUND_SECONDS, f"{pattern!r} against {len(target)} chars took {elapsed:.3f}s"


@given(
    st.text(alphabet="/ab*$", max_size=25),
    st.text(alphabet="/ab", max_size=60),
)
@settings(max_examples=300)
def test_the_matcher_never_raises_on_any_pattern_and_target(pattern: str, target: str) -> None:
    assert isinstance(matches_pattern(pattern, target), bool)


# --------------------------------------------------------------------------- #
# precedence
# --------------------------------------------------------------------------- #

PRECEDENCE = """\
User-agent: *
Disallow: /admin
Allow: /admin/public
Disallow: /admin/public/secret
"""


@pytest.mark.parametrize(
    ("path", "allowed", "line"),
    [
        ("/admin", False, 2),
        ("/admin/users", False, 2),
        ("/admin/public", True, 3),
        ("/admin/public/x", True, 3),
        ("/admin/public/secret", False, 4),
        ("/admin/public/secret/x", False, 4),
        ("/elsewhere", True, None),
    ],
)
def test_the_longest_matching_rule_wins(path: str, allowed: bool, line: int | None) -> None:
    selection = select_group(parse_robots_text(PRECEDENCE), "anybot")
    match = match_path(selection, path)
    assert match.allowed is allowed
    assert (match.deciding_rule.line if match.deciding_rule else None) == line


def test_allow_wins_an_equal_length_tie() -> None:
    """RFC 9309 section 2.2.2, and every real crawler."""
    selection = select_group(parse_robots_text("User-agent: *\nDisallow: /x\nAllow: /x\n"), "bot")
    match = match_path(selection, "/x")
    assert match.allowed is True
    assert match.deciding_rule is not None
    assert match.deciding_rule.allow is True


def test_allow_wins_the_tie_whichever_order_the_rules_appear_in() -> None:
    selection = select_group(parse_robots_text("User-agent: *\nAllow: /x\nDisallow: /x\n"), "bot")
    assert match_path(selection, "/x").allowed is True


def test_no_matching_rule_means_allowed_with_no_deciding_rule() -> None:
    """``None`` matters: a report can then say no rule mentions the path,
    rather than implying a rule permitted it."""
    selection = select_group(parse_robots_text("User-agent: *\nDisallow: /admin\n"), "bot")
    match = match_path(selection, "/public")
    assert match.allowed is True
    assert match.deciding_rule is None


def test_an_empty_disallow_matches_nothing() -> None:
    selection = select_group(parse_robots_text("User-agent: *\nDisallow:\n"), "bot")
    match = match_path(selection, "/anything")
    assert match.allowed is True
    assert match.deciding_rule is None


def test_the_deciding_rule_is_carried_by_identity_not_by_text() -> None:
    """``docs/AUDIT.md`` R-06.

    Two rules normalise to the same pattern. The legacy matcher re-found the
    winner by value and reported the first one's line; here the winning rule
    object is returned, so a rule written twice is still distinguishable.
    """
    document = "User-agent: *\nDisallow: /a%2fb\nAllow: /a%2Fb\n"
    parsed = parse_robots_text(document)
    rules = parsed.groups[0].rules
    assert rules[0].normalized_pattern == rules[1].normalized_pattern
    match = match_path(select_group(parsed, "bot"), "/a%2Fb")
    assert match.deciding_rule is rules[1]
    assert match.deciding_rule.line == 3


def test_a_path_and_a_rule_are_normalised_the_same_way() -> None:
    """``docs/AUDIT.md`` R-05: one normalisation, used by both."""
    selection = select_group(parse_robots_text("User-agent: *\nDisallow: /café\n"), "bot")
    assert match_path(selection, "/café").allowed is False
    assert match_path(selection, "/caf%C3%A9").allowed is False


def test_the_query_string_takes_part_in_matching() -> None:
    selection = select_group(parse_robots_text("User-agent: *\nDisallow: /*?sort=\n"), "bot")
    assert match_path(selection, "/list", "sort=asc").allowed is False
    assert match_path(selection, "/list").allowed is True


def test_the_match_records_the_normalised_target() -> None:
    selection = select_group(parse_robots_text("User-agent: *\nDisallow: /x\n"), "bot")
    match = match_path(selection, "/café", "q=a b")
    assert match.normalized_path == "/caf%C3%A9?q=a%20b"
    assert match.path == "/café?q=a b"


# --------------------------------------------------------------------------- #
# group selection
# --------------------------------------------------------------------------- #

GROUPS = """\
User-agent: *
Disallow: /everyone

User-agent: Googlebot
Disallow: /google

User-agent: bingbot
Disallow: /bing
"""


def test_a_named_group_wins_and_the_wildcard_does_not_apply() -> None:
    selection = select_group(parse_robots_text(GROUPS), "Googlebot")
    assert selection.source is GroupSource.NAMED
    assert selection.matched_token == "googlebot"
    assert [rule.pattern for rule in selection.rules] == ["/google"]
    assert match_path(selection, "/everyone").allowed is True


def test_an_unnamed_crawler_falls_back_to_the_wildcard() -> None:
    selection = select_group(parse_robots_text(GROUPS), "SomeOtherBot")
    assert selection.source is GroupSource.WILDCARD
    assert selection.matched_token == "*"
    assert match_path(selection, "/everyone").allowed is False


def test_token_comparison_is_case_insensitive() -> None:
    for token in ("googlebot", "GOOGLEBOT", "GoogleBot"):
        assert select_group(parse_robots_text(GROUPS), token).source is GroupSource.NAMED


def test_with_no_wildcard_group_an_unnamed_crawler_has_no_rules() -> None:
    selection = select_group(parse_robots_text("User-agent: Googlebot\nDisallow: /\n"), "OtherBot")
    assert selection.source is GroupSource.NONE
    assert selection.rules == ()
    assert match_path(selection, "/anything").allowed is True


def test_a_crawler_named_star_is_not_a_name() -> None:
    """``*`` is the wildcard, never a product token."""
    selection = select_group(parse_robots_text(GROUPS), "*")
    assert selection.source is GroupSource.WILDCARD


def test_every_group_naming_a_token_is_unioned() -> None:
    """RFC 9309 section 2.2.1: a crawler obeys the union of its groups."""
    document = "User-agent: bot\nDisallow: /a\n\nUser-agent: bot\nDisallow: /b\n"
    selection = select_group(parse_robots_text(document), "bot")
    assert [rule.pattern for rule in selection.rules] == ["/a", "/b"]
    assert selection.multiple_groups is True
    assert selection.group_lines == (1, 4)
    assert match_path(selection, "/a").allowed is False
    assert match_path(selection, "/b").allowed is False


def test_crawl_delays_from_every_selected_group_are_collected() -> None:
    document = "User-agent: bot\nCrawl-delay: 5\n\nUser-agent: bot\nCrawl-delay: 9\n"
    selection = select_group(parse_robots_text(document), "bot")
    assert selection.crawl_delays == ((2, "5"), (5, "9"))


# --------------------------------------------------------------------------- #
# parser profiles — docs/AUDIT.md R-07
# --------------------------------------------------------------------------- #

SPECIALISED = "User-agent: Googlebot\nDisallow: /g\n\nUser-agent: *\nDisallow: /all\n"


def test_a_google_specialised_crawler_falls_back_to_the_googlebot_group() -> None:
    selection = select_group(parse_robots_text(SPECIALISED), "Googlebot-News", profile=ParserProfile.GOOGLE)
    assert selection.source is GroupSource.NAMED
    assert selection.matched_token == "googlebot"
    assert match_path(selection, "/g").allowed is False
    assert match_path(selection, "/all").allowed is True


def test_its_own_group_beats_the_googlebot_fallback() -> None:
    document = "User-agent: Googlebot-News\nDisallow: /n\n\nUser-agent: Googlebot\nDisallow: /g\n"
    selection = select_group(parse_robots_text(document), "Googlebot-News", profile=ParserProfile.GOOGLE)
    assert selection.matched_token == "googlebot-news"
    assert [rule.pattern for rule in selection.rules] == ["/n"]


def test_under_rfc9309_there_is_no_specialised_fallback() -> None:
    """The RFC has none. Applying Google's would report a restriction the
    specification does not impose."""
    selection = select_group(parse_robots_text(SPECIALISED), "Googlebot-News", profile=ParserProfile.RFC9309)
    assert selection.source is GroupSource.WILDCARD


@pytest.mark.parametrize("token", ["google-extended", "adsbot-google"])
def test_the_crawlers_google_documents_as_not_falling_back_do_not(token: str) -> None:
    """Google states that neither reads the ``Googlebot`` group.

    Inventing a fallback would report a restriction that is not there.
    """
    selection = select_group(parse_robots_text(SPECIALISED), token, profile=ParserProfile.GOOGLE)
    assert selection.source is GroupSource.WILDCARD


def test_bingbot_honours_a_legacy_msnbot_group() -> None:
    document = "User-agent: msnbot\nDisallow: /m\n\nUser-agent: *\nDisallow: /all\n"
    selection = select_group(parse_robots_text(document), "bingbot", profile=ParserProfile.BING)
    assert selection.matched_token == "msnbot"
    assert match_path(selection, "/m").allowed is False


def test_a_yandex_robot_honours_the_yandex_group() -> None:
    document = "User-agent: Yandex\nDisallow: /y\n\nUser-agent: *\nDisallow: /all\n"
    selection = select_group(parse_robots_text(document), "YandexBot", profile=ParserProfile.YANDEX)
    assert selection.matched_token == "yandex"
    assert match_path(selection, "/y").allowed is False


def test_the_1994_profile_takes_the_first_match_not_the_longest() -> None:
    document = "User-agent: *\nDisallow: /admin\nAllow: /admin/public\n"
    assert decide(document, "bot", "/admin/public", profile=ParserProfile.LEGACY_1994) is False
    assert decide(document, "bot", "/admin/public", profile=ParserProfile.RFC9309) is True


def test_every_profile_in_the_enum_has_a_behaviour() -> None:
    """A missing profile would otherwise surface as a ``KeyError`` mid-run."""
    assert set(PROFILES) == set(ParserProfile)


def test_an_unimplemented_profile_raises_rather_than_silently_using_rfc9309() -> None:
    """A silent fallback would present a Yandex verdict as an RFC 9309 one."""
    with pytest.raises(ParserProfileError):
        behaviour_for("not-a-profile")  # type: ignore[arg-type]


def test_the_profile_used_travels_on_the_match() -> None:
    selection = select_group(parse_robots_text(GROUPS), "bot", profile=ParserProfile.BING)
    assert match_path(selection, "/x").profile is ParserProfile.BING


# --------------------------------------------------------------------------- #
# the effective policy — RFC 9309 section 2.3.1
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("status", "http_status", "expected"),
    [
        (RetrievalStatus.SUCCESS, 200, EffectivePolicyStatus.RULES_APPLY),
        (RetrievalStatus.REDIRECTED_SUCCESS, 200, EffectivePolicyStatus.RULES_APPLY),
        # 404/410: there is genuinely no robots.txt, so the whole site is open.
        (RetrievalStatus.NOT_FOUND, 404, EffectivePolicyStatus.FULL_ALLOW),
        (RetrievalStatus.CLIENT_ERROR, 400, EffectivePolicyStatus.FULL_ALLOW),
        (RetrievalStatus.CLIENT_ERROR, 418, EffectivePolicyStatus.FULL_ALLOW),
        # unreachable: section 2.3.1.4 says complete disallow.
        (RetrievalStatus.SERVER_ERROR, 500, EffectivePolicyStatus.FULL_DISALLOW),
        (RetrievalStatus.SERVER_ERROR, 503, EffectivePolicyStatus.FULL_DISALLOW),
        (RetrievalStatus.TIMEOUT, None, EffectivePolicyStatus.FULL_DISALLOW),
        (RetrievalStatus.CONNECTION_FAILURE, None, EffectivePolicyStatus.FULL_DISALLOW),
        (RetrievalStatus.DNS_FAILURE, None, EffectivePolicyStatus.FULL_DISALLOW),
        (RetrievalStatus.TLS_FAILURE, None, EffectivePolicyStatus.FULL_DISALLOW),
        # refusals are never permission.
        (RetrievalStatus.CHALLENGE_DETECTED, 403, EffectivePolicyStatus.UNKNOWN),
        (RetrievalStatus.ACCESS_DENIED, 403, EffectivePolicyStatus.UNKNOWN),
        (RetrievalStatus.RATE_LIMITED, 429, EffectivePolicyStatus.UNKNOWN),
        (RetrievalStatus.BLOCKED_BY_POLICY, None, EffectivePolicyStatus.UNKNOWN),
        (RetrievalStatus.INVALID_CONTENT, 200, EffectivePolicyStatus.UNKNOWN),
        (RetrievalStatus.TOO_MANY_REDIRECTS, 301, EffectivePolicyStatus.UNKNOWN),
        (RetrievalStatus.OVERSIZE, 200, EffectivePolicyStatus.UNKNOWN),
    ],
)
def test_the_effective_policy_follows_rfc_9309_section_2_3_1(
    status: RetrievalStatus, http_status: int | None, expected: EffectivePolicyStatus
) -> None:
    assert effective_policy(status, http_status) is expected


@pytest.mark.parametrize("http_status", [401, 403, 407, 429, 451])
def test_a_4xx_that_declines_to_answer_is_never_full_allow(http_status: int) -> None:
    """A deliberate narrowing of the RFC's "MAY".

    Reading a 403 as "no robots.txt exists, crawl everything" is the exact
    failure the brief forbids: an unreadable robots.txt is never permission.
    """
    assert effective_policy(RetrievalStatus.CLIENT_ERROR, http_status) is EffectivePolicyStatus.UNKNOWN


def test_a_client_error_with_no_status_code_is_unknown() -> None:
    assert effective_policy(RetrievalStatus.CLIENT_ERROR, None) is EffectivePolicyStatus.UNKNOWN


def test_every_retrieval_status_maps_to_a_policy() -> None:
    """A new status must not quietly fall through to a wrong default."""
    for status in RetrievalStatus:
        assert isinstance(effective_policy(status, None), EffectivePolicyStatus)
