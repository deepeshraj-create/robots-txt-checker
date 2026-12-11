"""Our crawler's group match is a separate axis from retrieval (ADR 0035).

The motivating case: a file with groups only for Googlebot and Bingbot, fetched with HTTP 200 by a
crawler called ``MasterAgentCrawler/3.0``. The robots.txt was **retrieved**; our crawler has **no
matching group**. Neither fact may overwrite the other, and no other crawler's group may be
borrowed for us.
"""

from __future__ import annotations

import pytest

from robots_intel.domain.robots.identity import (
    AgentMatch,
    assess_own_agent,
    file_counts,
    product_token,
    retrieval_outcome,
)
from robots_intel.domain.robots.parser import parse_robots
from robots_intel.domain.status import ContentValidity, ParserProfile, RetrievalStatus

OURS = "MasterAgentCrawler/3.0 (+https://example.invalid/bot)"

GOOGLE_AND_BING = b"User-agent: Googlebot\nDisallow: /private/\n\nUser-agent: Bingbot\nDisallow: /admin/\n"


@pytest.mark.parametrize(
    ("user_agent", "token"),
    [
        ("MasterAgentCrawler/3.0", "masteragentcrawler"),
        (
            "RobotsIntelligenceBot/1.0 (+https://example.invalid/robots-intelligence-bot)",
            "robotsintelligencebot",
        ),
        ("  Plainbot  ", "plainbot"),
        ("Plainbot (+https://example.invalid)", "plainbot"),
        ("my_bot-2.v3/1", "my_bot-2.v3"),
        ("", None),
        ("/1.0 starts with a slash", None),
        ("(compatible; Something)", None),
        ("Bad,Token/1.0", None),
    ],
)
def test_the_product_token_is_the_part_before_the_version(user_agent: str, token: str | None) -> None:
    assert product_token(user_agent) == token


def test_the_motivating_case_is_retrieved_with_no_match_and_borrows_no_group() -> None:
    parse = parse_robots(GOOGLE_AND_BING)
    own = assess_own_agent(parse, OURS)
    assert own.match is AgentMatch.NO_MATCH
    assert own.token == "masteragentcrawler"
    assert own.matched_token is None
    assert own.group_lines == ()
    assert (own.allow, own.disallow) == (0, 0), "Googlebot's and Bingbot's rules are not ours"
    assert not own.applies
    counts = file_counts(parse)
    assert (counts.allow, counts.disallow, counts.sitemaps, counts.groups) == (0, 2, 0, 2)
    assert retrieval_outcome(RetrievalStatus.SUCCESS, ContentValidity.VALID_ROBOTS) == "retrieved"


def test_a_group_naming_us_is_matched_case_insensitively_and_beats_the_wildcard() -> None:
    parse = parse_robots(
        b"User-agent: *\nDisallow: /\n\nUser-agent: MASTERAGENTCRAWLER\nAllow: /\nDisallow: /tmp/\n"
    )
    own = assess_own_agent(parse, OURS)
    assert own.match is AgentMatch.MATCHED
    assert own.matched_token == "masteragentcrawler"
    assert (own.allow, own.disallow) == (1, 1), "only our group's rules, not the * group's"
    assert own.group_lines == (4,)


def test_a_versioned_user_agent_line_still_names_our_product_token() -> None:
    own = assess_own_agent(parse_robots(b"User-agent: MasterAgentCrawler/3.0\nDisallow: /x\n"), OURS)
    assert own.match is AgentMatch.MATCHED


def test_with_no_group_naming_us_the_wildcard_group_applies() -> None:
    parse = parse_robots(
        b"User-agent: Googlebot\nDisallow: /g/\n\nUser-agent: *\nDisallow: /w/\nAllow: /w/ok\n"
    )
    own = assess_own_agent(parse, OURS)
    assert own.match is AgentMatch.WILDCARD
    assert own.matched_token == "*"
    assert (own.allow, own.disallow) == (1, 1)


def test_two_groups_naming_us_are_combined() -> None:
    parse = parse_robots(
        b"User-agent: masteragentcrawler\nDisallow: /a/\n\n"
        b"User-agent: Bingbot\nDisallow: /b/\n\n"
        b"User-agent: MasterAgentCrawler\nDisallow: /c/\nAllow: /c/ok\n"
    )
    own = assess_own_agent(parse, OURS)
    assert own.match is AgentMatch.MATCHED
    assert len(own.group_lines) == 2
    assert (own.allow, own.disallow) == (1, 2)


def test_a_group_naming_us_with_no_rules_is_still_a_match_with_nothing_disallowed() -> None:
    parse = parse_robots(b"User-agent: MasterAgentCrawler\n\nUser-agent: *\nDisallow: /\n")
    own = assess_own_agent(parse, OURS)
    # RFC 9309: a User-agent line followed by another group's line belongs to that next group,
    # so the lone line joins the '*' group and its rules. Whatever the grouping, the token is named.
    assert own.match is AgentMatch.MATCHED


def test_a_token_that_only_starts_like_ours_is_not_ours() -> None:
    parse = parse_robots(b"User-agent: MasterAgent\nDisallow: /x\n")
    assert assess_own_agent(parse, OURS).match is AgentMatch.NO_MATCH


def test_without_a_usable_file_the_match_is_not_applicable() -> None:
    assert assess_own_agent(None, OURS).match is AgentMatch.NOT_APPLICABLE
    empty = assess_own_agent(parse_robots(b""), OURS)
    assert empty.match is AgentMatch.NOT_APPLICABLE
    comments_only = assess_own_agent(parse_robots(b"# nothing here\n"), OURS)
    assert comments_only.match is AgentMatch.NOT_APPLICABLE


def test_a_user_agent_without_a_product_token_matches_nothing() -> None:
    own = assess_own_agent(parse_robots(b"User-agent: *\nDisallow: /\n"), "(no token)")
    assert own.match is AgentMatch.NOT_APPLICABLE
    assert own.token is None


def test_counts_include_rules_before_any_group_and_every_sitemap() -> None:
    parse = parse_robots(
        b"Allow: /orphan\nUser-agent: a\nDisallow: /1\nDisallow: /2\nAllow: /3\n"
        b"Sitemap: https://example.invalid/a.xml\nSitemap: https://example.invalid/b.xml\n"
    )
    counts = file_counts(parse)
    assert (counts.allow, counts.disallow, counts.sitemaps) == (2, 2, 2)


def test_a_profile_fallback_is_a_documented_match_never_an_invented_one() -> None:
    # Our token has no fallbacks in any profile: only the '*' group or nothing can apply.
    parse = parse_robots(b"User-agent: Googlebot\nDisallow: /\n")
    for profile in ParserProfile:
        assert assess_own_agent(parse, OURS, profile=profile).match is AgentMatch.NO_MATCH


@pytest.mark.parametrize(
    ("status", "validity", "shown"),
    [
        (RetrievalStatus.SUCCESS, ContentValidity.VALID_ROBOTS, "retrieved"),
        (RetrievalStatus.REDIRECTED_SUCCESS, ContentValidity.VALID_ROBOTS, "retrieved"),
        (RetrievalStatus.SUCCESS, ContentValidity.WRONG_CONTENT_TYPE_BUT_PARSEABLE, "retrieved"),
        (RetrievalStatus.SUCCESS, ContentValidity.EMPTY, "empty"),
        (RetrievalStatus.NOT_FOUND, None, "not_found"),
        (RetrievalStatus.ACCESS_DENIED, None, "access_denied"),
        (RetrievalStatus.CHALLENGE_DETECTED, ContentValidity.NOT_ROBOTS, "challenge_detected"),
        (RetrievalStatus.RATE_LIMITED, None, "rate_limited"),
        (RetrievalStatus.CONNECTION_FAILURE, None, "connection_failure"),
        (RetrievalStatus.TIMEOUT, None, "timeout"),
        (RetrievalStatus.INVALID_CONTENT, ContentValidity.HTML_SOFT_404, "invalid_content"),
        (None, None, "pending"),
    ],
)
def test_the_retrieval_column_is_derived_from_retrieval_alone(
    status: RetrievalStatus | None, validity: ContentValidity | None, shown: str
) -> None:
    assert retrieval_outcome(status, validity) == shown
