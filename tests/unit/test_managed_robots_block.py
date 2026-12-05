"""Telling a provider's prepended robots.txt block from the owner's own file.

A new build rather than a port: the legacy agent has nothing like it
(``docs/PROGRESS.md`` open issue 6), so there is no behaviour to regress
against and no CF id to tag. What there is instead is a clear statement of what
is proven here and what is not:

* the split is ordinary text handling, and these tests prove it, including that
  rejoining the halves reproduces the input byte for byte;
* the *marker strings* are unproven. No run has reached a managed origin and
  the legacy capture corpus contains none, so a detection is INDICATED at most
  and a non-detection is no evidence either way.

The refusal worth reading twice:
``test_an_unterminated_block_is_reported_and_not_located``. A start marker with
no end marker leaves the file whole, because a guessed boundary would credit
the site owner's own rules to their CDN.
"""

from __future__ import annotations

import pytest

from robots_intel.domain.diagnostics.managed_robots import (
    END_MARKERS,
    MARKERS_ARE_UNVERIFIED,
    START_MARKERS,
    split_managed_block,
)
from robots_intel.domain.robots.parser import parse_robots
from robots_intel.domain.status import Confidence, ProviderName

OWNER = "User-agent: *\nDisallow: /admin\nSitemap: https://example.test/sitemap.xml\n"

MANAGED_BLOCK = (
    "# Cloudflare-generated robots.txt rules\n"
    "User-agent: AIExampleBot\n"
    "Disallow: /\n"
    "# End of Cloudflare-generated robots.txt rules\n"
)


def test_a_file_with_no_managed_block_is_left_alone() -> None:
    result = split_managed_block(OWNER)

    assert result.detected is False
    assert result.is_split is False
    assert result.origin_authored == OWNER
    assert result.managed == ""
    assert result.provider is ProviderName.NONE
    assert result.findings == ()


def test_a_delimited_block_is_split_from_the_owners_own_file() -> None:
    result = split_managed_block(MANAGED_BLOCK + OWNER)

    assert result.is_split is True
    assert result.provider is ProviderName.CLOUDFLARE
    assert result.managed == MANAGED_BLOCK
    assert result.origin_authored == OWNER
    assert result.start_line == 1
    assert result.end_line == 4


def test_a_block_in_the_middle_of_a_file_is_lifted_out() -> None:
    """Prepended is the documented shape, not a guarantee about where it lands."""
    text = "User-agent: *\nDisallow: /admin\n" + MANAGED_BLOCK + "Sitemap: https://e.test/s.xml\n"
    result = split_managed_block(text)

    assert result.is_split is True
    assert result.managed == MANAGED_BLOCK
    assert result.origin_authored == "User-agent: *\nDisallow: /admin\nSitemap: https://e.test/s.xml\n"
    assert result.start_line == 3


@pytest.mark.parametrize("marker", START_MARKERS)
def test_every_start_marker_is_recognised(marker: str) -> None:
    text = f"# {marker}\nUser-agent: X\nDisallow: /\n# {END_MARKERS[0]}\n" + OWNER
    result = split_managed_block(text)

    assert result.detected is True
    assert result.is_split is True


@pytest.mark.parametrize("marker", END_MARKERS)
def test_every_end_marker_closes_a_block(marker: str) -> None:
    text = f"# {START_MARKERS[0]}\nUser-agent: X\nDisallow: /\n# {marker}\n" + OWNER
    assert split_managed_block(text).is_split is True


def test_the_markers_are_matched_case_insensitively() -> None:
    text = (
        "# CLOUDFLARE-GENERATED ROBOTS.TXT RULES\n"
        "User-agent: X\n"
        "# END OF CLOUDFLARE-GENERATED ROBOTS.TXT RULES\n"
    )
    assert split_managed_block(text).is_split is True


# --------------------------------------------------------------------------- #
# The two refusals
# --------------------------------------------------------------------------- #


def test_a_marker_outside_a_comment_is_a_directive_and_not_a_marker() -> None:
    """A ``User-agent`` line containing the marker text is a rule. Treating it
    as a marker would silently drop a real rule from the analysis."""
    text = "User-agent: cloudflare-generated robots.txt\nDisallow: /\n"
    result = split_managed_block(text)

    assert result.detected is False
    assert result.origin_authored == text


def test_an_unterminated_block_is_reported_and_not_located() -> None:
    """The refusal this module exists to make.

    A start marker with no end marker could be bounded by guessing — at the
    next blank line, or the next group. Every guess risks attributing the
    owner's own rules to their CDN, which is a worse error than not splitting.
    """
    text = f"# {START_MARKERS[0]}\nUser-agent: AIExampleBot\nDisallow: /\n" + OWNER
    result = split_managed_block(text)

    assert result.detected is True
    assert result.delimited is False
    assert result.is_split is False
    assert result.managed == ""
    assert result.origin_authored == text, "the file is reported whole"
    assert result.end_line is None

    finding = result.findings[0]
    assert finding.code == "managed_block_not_delimited"
    assert "guessed boundary" in finding.summary
    assert finding.confidence is Confidence.POSSIBLE


# --------------------------------------------------------------------------- #
# Honesty about the markers
# --------------------------------------------------------------------------- #


def test_a_detection_is_never_confirmed() -> None:
    """The markers have not been seen live by this system, so the strongest
    verdict available is INDICATED."""
    assert "not been seen on a live managed origin" in MARKERS_ARE_UNVERIFIED

    for finding in split_managed_block(MANAGED_BLOCK + OWNER).findings:
        assert finding.confidence is not Confidence.CONFIRMED


def test_the_split_says_both_halves_still_apply() -> None:
    """A crawler must obey the union. The split answers a different question —
    which half is the site owner's statement about their own site."""
    finding = split_managed_block(MANAGED_BLOCK + OWNER).findings[0]

    assert "Both still apply to a crawler" in finding.summary


# --------------------------------------------------------------------------- #
# The halves are real robots.txt
# --------------------------------------------------------------------------- #


def test_rejoining_the_halves_reproduces_the_input() -> None:
    """The same property ``domain/robots/parser`` holds itself to: nothing is
    lost, so a split can be undone."""
    text = MANAGED_BLOCK + OWNER
    result = split_managed_block(text)

    assert result.managed + result.origin_authored == text


@pytest.mark.parametrize(
    "newline",
    ["\n", "\r\n", "\r"],
)
def test_line_endings_survive_the_split(newline: str) -> None:
    text = (MANAGED_BLOCK + OWNER).replace("\n", newline)
    result = split_managed_block(text)

    assert result.managed + result.origin_authored == text


def test_each_half_parses_on_its_own() -> None:
    """The point of returning text rather than directives: either half can go
    through the real parser, which knows nothing about this module."""
    result = split_managed_block(MANAGED_BLOCK + OWNER)

    managed = parse_robots(result.managed.encode())
    origin = parse_robots(result.origin_authored.encode())

    assert [group.tokens for group in managed.groups] == [("aiexamplebot",)]
    assert [group.tokens for group in origin.groups] == [("*",)]
    assert origin.sitemaps
    assert not managed.sitemaps


def test_the_owners_file_is_what_a_reader_asked_about() -> None:
    """The whole reason for the split, stated as an assertion: the managed
    block disallows everything, and the owner's own file does not."""
    result = split_managed_block(MANAGED_BLOCK + OWNER)

    managed = parse_robots(result.managed.encode())
    origin = parse_robots(result.origin_authored.encode())

    assert any(rule.pattern == "/" for group in managed.groups for rule in group.rules)
    assert all(rule.pattern != "/" for group in origin.groups for rule in group.rules)
