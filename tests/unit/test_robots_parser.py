"""The lossless parser.

The round-trip property is the load-bearing test: every line of the input must
come back byte for byte. ``docs/AUDIT.md`` R-03 records what the legacy parser
dropped — lines without a colon, comments, unknown directives, and an empty
``Disallow:`` — which is precisely the set of things an operator gets wrong and
needs told about.
"""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from robots_intel.domain.robots import decoding
from robots_intel.domain.robots.directives import MISSPELLINGS, suggest_key
from robots_intel.domain.robots.models import MAX_ROBOTS_BYTES
from robots_intel.domain.robots.parser import (
    PARSER_VERSION,
    parse_robots,
    parse_robots_text,
    split_lines,
    to_text,
)
from robots_intel.domain.status import (
    ContentSignalValue,
    DirectiveClass,
    DirectiveStanding,
    EolStyle,
    Severity,
    WarningCode,
)


def codes(text: str, **kwargs: object) -> list[WarningCode]:
    result = parse_robots_text(text, **kwargs)  # type: ignore[arg-type]
    return [warning.code for warning in result.warnings]


# --------------------------------------------------------------------------- #
# losslessness
# --------------------------------------------------------------------------- #

SAMPLES = [
    "",
    "\n",
    "User-agent: *\nDisallow: /admin\n",
    "User-agent: *\r\nDisallow: /admin\r\n",
    "User-agent: *\rDisallow: /admin\r",
    "User-agent: *\nDisallow: /a\r\nAllow: /b\rSitemap: https://e.test/s.xml",
    "# just a comment",
    "   \n\t\n",
    "this line has no colon\n",
    "Disallow:\n",
    "User-agent:*#inline comment\n",
    "﻿User-agent: *\n",
    "Disalow: /typo\n",
    "User-agent: *\nDisallow: /café\n",
]


@pytest.mark.parametrize("document", SAMPLES, ids=range(len(SAMPLES)))
def test_the_document_round_trips_exactly(document: str) -> None:
    assert to_text(parse_robots_text(document)) == document


@given(
    st.lists(
        st.text(
            # The hypothesis stubs type blacklist_categories as a Literal union,
            # which a plain tuple of str does not satisfy.
            alphabet=st.characters(
                blacklist_categories=("Cs",),  # type: ignore[arg-type]
                blacklist_characters="\r\n",
            ),
            max_size=40,
        ),
        max_size=20,
    ),
    st.sampled_from(["\n", "\r\n", "\r"]),
    st.booleans(),
)
def test_any_document_round_trips(lines: list[str], terminator: str, final: bool) -> None:
    document = terminator.join(lines) + (terminator if final and lines else "")
    assert to_text(parse_robots_text(document)) == document


@given(st.text(max_size=300))
def test_arbitrary_text_round_trips(document: str) -> None:
    assert to_text(parse_robots_text(document)) == document


def test_every_line_becomes_a_directive() -> None:
    document = "# one\n\nUser-agent: *\nnot a directive\nDisallow: /x\n"
    result = parse_robots_text(document)
    assert result.line_count == 5
    assert [directive.classification for directive in result.directives] == [
        DirectiveClass.COMMENT,
        DirectiveClass.BLANK,
        DirectiveClass.STANDARD,
        DirectiveClass.INVALID,
        DirectiveClass.STANDARD,
    ]


def test_split_lines_keeps_each_terminator() -> None:
    assert split_lines("a\nb\r\nc\rd") == [("a", "\n"), ("b", "\r\n"), ("c", "\r"), ("d", "")]


def test_split_lines_does_not_break_on_a_form_feed() -> None:
    """``str.splitlines()`` would. No real crawler does."""
    assert split_lines("a\x0cb\n") == [("a\x0cb", "\n")]


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        ("a\nb\n", EolStyle.LF),
        ("a\r\nb\r\n", EolStyle.CRLF),
        ("a\rb\r", EolStyle.CR),
        ("a\nb\r\n", EolStyle.MIXED),
        ("a", EolStyle.NONE),
    ],
)
def test_the_line_ending_style_is_reported(document: str, expected: EolStyle) -> None:
    assert parse_robots_text(document).encoding.eol_style is expected


# --------------------------------------------------------------------------- #
# groups
# --------------------------------------------------------------------------- #


def test_consecutive_user_agent_lines_share_one_group() -> None:
    result = parse_robots_text("User-agent: a\nUser-agent: b\nDisallow: /x\n")
    assert len(result.groups) == 1
    assert result.groups[0].tokens == ("a", "b")
    assert len(result.groups[0].rules) == 1


def test_a_directive_closes_the_agent_list_so_a_later_user_agent_starts_a_group() -> None:
    result = parse_robots_text("User-agent: a\nDisallow: /x\nUser-agent: b\nDisallow: /y\n")
    assert [group.tokens for group in result.groups] == [("a",), ("b",)]


def test_a_comment_does_not_close_the_agent_list() -> None:
    result = parse_robots_text("User-agent: a\n# note\n\nUser-agent: b\nDisallow: /x\n")
    assert len(result.groups) == 1
    assert result.groups[0].tokens == ("a", "b")


def test_a_user_agent_value_is_split_on_a_slash() -> None:
    """``Googlebot/2.1`` names the token ``googlebot``."""
    assert parse_robots_text("User-agent: Googlebot/2.1\nDisallow: /\n").groups[0].tokens == ("googlebot",)


def test_a_user_agent_token_is_lower_cased() -> None:
    assert parse_robots_text("User-agent: GoogleBot\nDisallow: /\n").groups[0].tokens == ("googlebot",)


def test_useragent_without_a_hyphen_is_accepted_rather_than_flagged() -> None:
    """Google's parser tolerates it, so a warning here would be noise."""
    result = parse_robots_text("useragent: *\nDisallow: /x\n")
    assert result.groups[0].tokens == ("*",)
    assert result.directives[0].key == "user-agent"
    assert WarningCode.MISSPELLED_DIRECTIVE not in [warning.code for warning in result.warnings]


def test_groups_sharing_a_token_are_recorded_rather_than_merged() -> None:
    """RFC 9309 section 2.2.1 unions them per crawler; that is selection's job.

    Merging at parse time would throw away where each rule was written.
    """
    result = parse_robots_text("User-agent: bot\nDisallow: /a\n\nUser-agent: bot\nDisallow: /b\n")
    assert len(result.groups) == 2
    assert result.groups[0].merged_from == (1,)
    assert result.groups[1].merged_from == (0,)
    assert WarningCode.DUPLICATE_GROUP_MERGED in [warning.code for warning in result.warnings]


def test_a_rule_before_any_user_agent_belongs_to_no_group() -> None:
    result = parse_robots_text("Disallow: /x\nUser-agent: *\nDisallow: /y\n")
    assert len(result.rules_outside_group) == 1
    assert result.rules_outside_group[0].pattern == "/x"
    assert len(result.groups[0].rules) == 1
    assert WarningCode.RULE_BEFORE_ANY_USER_AGENT in [w.code for w in result.warnings]


# --------------------------------------------------------------------------- #
# rules
# --------------------------------------------------------------------------- #


def test_an_empty_disallow_is_kept_as_a_directive() -> None:
    """The legacy parser dropped it entirely (``docs/AUDIT.md`` R-03)."""
    result = parse_robots_text("User-agent: *\nDisallow:\n")
    rule = result.groups[0].rules[0]
    assert rule.empty_value is True
    assert rule.pattern == ""
    assert WarningCode.EMPTY_DISALLOW in [warning.code for warning in result.warnings]


@pytest.mark.parametrize(
    ("pattern", "normalized", "wildcard", "anchored"),
    [
        ("/admin", "/admin", False, False),
        ("/*.pdf$", "/*.pdf$", True, True),
        ("/café", "/caf%C3%A9", False, False),
        ("/a%2fb", "/a%2Fb", False, False),
        ("/%7Euser", "/~user", False, False),
        ("/a b", "/a%20b", False, False),
        ("$", "$", False, True),
        ("/*", "/*", True, False),
    ],
)
def test_a_pattern_is_normalised_once_for_report_and_matching(
    pattern: str, normalized: str, wildcard: bool, anchored: bool
) -> None:
    rule = parse_robots_text(f"User-agent: *\nDisallow: {pattern}\n").groups[0].rules[0]
    assert rule.pattern == pattern
    assert rule.normalized_pattern == normalized
    assert rule.has_wildcard is wildcard
    assert rule.is_anchored is anchored
    assert rule.specificity == len(normalized)


def test_the_end_anchor_survives_normalisation() -> None:
    """``$`` is the anchor, not a character in the path, so it is not encoded."""
    rule = parse_robots_text("User-agent: *\nDisallow: /café$\n").groups[0].rules[0]
    assert rule.normalized_pattern == "/caf%C3%A9$"


def test_a_path_without_a_leading_slash_is_read_with_one_and_reported() -> None:
    result = parse_robots_text("User-agent: *\nDisallow: admin\n")
    assert result.groups[0].rules[0].normalized_pattern == "/admin"
    assert WarningCode.PATH_MISSING_LEADING_SLASH in [warning.code for warning in result.warnings]


def test_a_pattern_starting_with_a_wildcard_keeps_its_shape() -> None:
    result = parse_robots_text("User-agent: *\nDisallow: */private\n")
    assert result.groups[0].rules[0].normalized_pattern == "*/private"
    assert WarningCode.PATH_MISSING_LEADING_SLASH not in [w.code for w in result.warnings]


def test_a_full_url_in_a_path_field_is_reported_as_an_error() -> None:
    assert WarningCode.FULL_URL_IN_PATH_FIELD in codes("User-agent: *\nDisallow: https://example.com/admin\n")


def test_the_same_path_allowed_and_disallowed_in_one_group_is_reported() -> None:
    result = parse_robots_text("User-agent: *\nDisallow: /x\nAllow: /x\n")
    warning = next(w for w in result.warnings if w.code is WarningCode.CONFLICTING_ALLOW_DISALLOW)
    assert warning.lines == (2, 3)
    assert "Allow wins" in warning.message


# --------------------------------------------------------------------------- #
# crawl-delay
# --------------------------------------------------------------------------- #


def test_every_crawl_delay_is_recorded_not_just_the_first() -> None:
    """``docs/AUDIT.md`` R-04: the legacy parser kept only the first."""
    result = parse_robots_text("User-agent: *\nCrawl-delay: 1\nCrawl-delay: 10\n")
    assert result.groups[0].crawl_delays == ((2, "1"), (3, "10"))
    assert WarningCode.CRAWL_DELAY_DUPLICATE in [warning.code for warning in result.warnings]


@pytest.mark.parametrize("value", ["abc", "-1", "", "1,5", "ten"])
def test_a_non_numeric_crawl_delay_is_reported(value: str) -> None:
    assert WarningCode.CRAWL_DELAY_NOT_NUMERIC in codes(f"User-agent: *\nCrawl-delay: {value}\n")


@pytest.mark.parametrize("value", ["0", "1", "2.5", "10"])
def test_a_numeric_crawl_delay_is_accepted(value: str) -> None:
    assert WarningCode.CRAWL_DELAY_NOT_NUMERIC not in codes(f"User-agent: *\nCrawl-delay: {value}\n")


def test_a_crawl_delay_before_any_group_is_reported() -> None:
    assert WarningCode.CRAWL_DELAY_OUTSIDE_GROUP in codes("Crawl-delay: 5\nUser-agent: *\n")


# --------------------------------------------------------------------------- #
# sitemaps: parsed, reported, never fetched
# --------------------------------------------------------------------------- #


def test_a_sitemap_is_recorded_with_its_host() -> None:
    result = parse_robots_text("Sitemap: https://example.test/sitemap.xml\n", origin_host="example.test")
    sitemap = result.sitemaps[0]
    assert sitemap.url == "https://example.test/sitemap.xml"
    assert sitemap.is_absolute is True
    assert sitemap.host == "example.test"
    assert sitemap.cross_host is False


def test_a_cross_host_sitemap_is_reported() -> None:
    result = parse_robots_text("Sitemap: https://cdn.example.net/s.xml\n", origin_host="example.test")
    assert result.sitemaps[0].cross_host is True
    assert WarningCode.SITEMAP_CROSS_HOST in [warning.code for warning in result.warnings]


def test_a_sitemap_host_is_not_compared_when_the_origin_is_unknown() -> None:
    """A reparse from the evidence store has no origin in hand.

    A missing host must not invent a cross-host warning.
    """
    result = parse_robots_text("Sitemap: https://cdn.example.net/s.xml\n")
    assert result.sitemaps[0].cross_host is False
    assert WarningCode.SITEMAP_CROSS_HOST not in [warning.code for warning in result.warnings]


@pytest.mark.parametrize("value", ["/sitemap.xml", "sitemap.xml", "ftp://e.test/s.xml", ""])
def test_a_sitemap_that_is_not_an_absolute_http_url_is_reported(value: str) -> None:
    assert WarningCode.SITEMAP_NOT_ABSOLUTE_URL in codes(f"Sitemap: {value}\n")


def test_a_sitemap_is_file_scoped_and_not_attached_to_a_group() -> None:
    result = parse_robots_text("User-agent: *\nSitemap: https://e.test/s.xml\nDisallow: /x\n")
    assert len(result.sitemaps) == 1
    assert [d.key for d in result.groups[0].directives] == ["user-agent", "disallow"]


def test_a_blanket_disallow_next_to_a_sitemap_is_reported_as_a_contradiction() -> None:
    assert WarningCode.BLANKET_DISALLOW_WITH_SITEMAPS in codes(
        "User-agent: *\nDisallow: /\nSitemap: https://e.test/s.xml\n"
    )


def test_a_blanket_disallow_with_an_allow_is_not_a_contradiction() -> None:
    assert WarningCode.BLANKET_DISALLOW_WITH_SITEMAPS not in codes(
        "User-agent: *\nDisallow: /\nAllow: /public\nSitemap: https://e.test/s.xml\n"
    )


# --------------------------------------------------------------------------- #
# malformed lines
# --------------------------------------------------------------------------- #


def test_a_line_without_a_colon_is_kept_and_reported() -> None:
    result = parse_robots_text("User-agent: *\nDisallow /admin\n")
    assert result.directives[1].classification is DirectiveClass.INVALID
    assert result.directives[1].value == "Disallow /admin"
    assert WarningCode.NOT_A_NAME_VALUE_LINE in [warning.code for warning in result.warnings]


FULL_WIDTH_COLON = chr(0xFF1A)
"""U+FF1A, what an IME produces when a colon is typed in a CJK layout.

Built from its code point rather than written out: an invisible or look-alike
character pasted into a source file is unreadable in review, and the linter is
right to refuse it. The code point is the fact the test is about.
"""

ZERO_WIDTH_SPACE = chr(0x200B)
"""U+200B, which arrives when a robots.txt is edited through a CMS."""


def test_a_full_width_colon_is_called_out_by_name() -> None:
    result = parse_robots_text(f"Disallow{FULL_WIDTH_COLON} /admin\n")
    warning = next(w for w in result.warnings if w.code is WarningCode.FULL_WIDTH_COLON)
    assert "U+FF1A" in warning.message


def test_a_zero_width_character_is_reported() -> None:
    assert WarningCode.ZERO_WIDTH_CHARACTER in codes(f"User-agent: *\nDisa{ZERO_WIDTH_SPACE}llow: /x\n")


def test_an_empty_user_agent_is_an_error() -> None:
    result = parse_robots_text("User-agent:\nDisallow: /x\n")
    assert WarningCode.USER_AGENT_EMPTY in [warning.code for warning in result.warnings]
    assert result.groups[0].tokens == ()


@pytest.mark.parametrize(
    "value",
    ["Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "googlebot, bingbot", "all bots please"],
)
def test_a_user_agent_that_is_not_a_product_token_is_reported(value: str) -> None:
    assert WarningCode.USER_AGENT_NOT_A_TOKEN in codes(f"User-agent: {value}\nDisallow: /x\n")


@pytest.mark.parametrize("value", ["*", "Googlebot", "Googlebot-News", "MJ12bot", "GPTBot", "ia_archiver"])
def test_a_real_product_token_is_not_reported(value: str) -> None:
    assert WarningCode.USER_AGENT_NOT_A_TOKEN not in codes(f"User-agent: {value}\nDisallow: /x\n")


# --------------------------------------------------------------------------- #
# the directive registry
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("typo", sorted(MISSPELLINGS))
def test_every_known_misspelling_is_reported_and_never_corrected(typo: str) -> None:
    result = parse_robots_text(f"User-agent: *\n{typo}: /admin\n")
    directive = result.directives[1]
    assert directive.key == typo
    assert directive.standing is DirectiveStanding.MISSPELLING
    assert directive.suggested_key == MISSPELLINGS[typo]
    assert WarningCode.MISSPELLED_DIRECTIVE in [warning.code for warning in result.warnings]
    # The rule must NOT be in force: a real crawler ignores the line.
    assert result.groups[0].rules == ()


def test_a_misspelling_warning_says_the_rule_is_not_in_force() -> None:
    result = parse_robots_text("User-agent: *\nDisalow: /admin\n")
    warning = next(w for w in result.warnings if w.code is WarningCode.MISSPELLED_DIRECTIVE)
    assert warning.severity is Severity.ERROR
    assert "not in force" in warning.message


@pytest.mark.parametrize(
    ("key", "expected"),
    [("disallow", None), ("disalow", "disallow"), ("disallwo", "disallow"), ("sitemapp", "sitemap")],
)
def test_a_single_edit_away_from_a_known_key_is_suggested(key: str, expected: str | None) -> None:
    assert suggest_key(key) == expected


def test_allow_and_disallow_never_suggest_each_other() -> None:
    """At two edits they start to, and a wrong guess about an access rule is
    worse than no guess."""
    assert suggest_key("allow") is None
    assert suggest_key("disallow") is None


@pytest.mark.parametrize("key", ["noindex", "nofollow", "noarchive", "request-rate", "visit-time"])
def test_a_directive_no_crawler_honours_is_reported_as_unsupported(key: str) -> None:
    assert WarningCode.UNSUPPORTED_DIRECTIVE in codes(f"User-agent: *\n{key}: /x\n")


def test_noindex_says_it_does_not_protect_anything() -> None:
    result = parse_robots_text("User-agent: *\nNoindex: /secret\n")
    warning = next(w for w in result.warnings if w.code is WarningCode.UNSUPPORTED_DIRECTIVE)
    assert "2019" in warning.message


@pytest.mark.parametrize("key", ["crawl-delay", "host", "clean-param", "content-signal"])
def test_a_widely_honoured_extension_is_not_reported_as_unsupported(key: str) -> None:
    assert WarningCode.UNSUPPORTED_DIRECTIVE not in codes(f"User-agent: *\n{key}: 1\n")


def test_a_key_nobody_knows_is_reported_as_unknown() -> None:
    result = parse_robots_text("User-agent: *\nFlurble: /x\n")
    assert result.directives[1].standing is DirectiveStanding.UNKNOWN
    assert WarningCode.UNKNOWN_DIRECTIVE in [warning.code for warning in result.warnings]


def test_a_second_host_directive_is_reported() -> None:
    assert WarningCode.DUPLICATE_HOST_DIRECTIVE in codes("Host: example.com\nHost: www.example.com\n")


# --------------------------------------------------------------------------- #
# content signals
# --------------------------------------------------------------------------- #


def test_content_signal_preferences_are_parsed() -> None:
    result = parse_robots_text("User-agent: *\nContent-Signal: search=yes, ai-train=no\n")
    assert result.content_signals.search is ContentSignalValue.YES
    assert result.content_signals.ai_train is ContentSignalValue.NO


def test_an_unlisted_preference_is_unset_and_not_a_refusal() -> None:
    """``UNSET`` is not ``NO``.

    Reporting absence as refusal would invent a restriction the operator never
    expressed.
    """
    result = parse_robots_text("User-agent: *\nContent-Signal: search=yes\n")
    assert result.content_signals.ai_train is ContentSignalValue.UNSET
    assert result.content_signals.ai_input is ContentSignalValue.UNSET


def test_a_malformed_content_signal_part_is_ignored_without_crashing() -> None:
    result = parse_robots_text("Content-Signal: nonsense, search=maybe, ai-input=no\n")
    assert result.content_signals.search is ContentSignalValue.UNSET
    assert result.content_signals.ai_input is ContentSignalValue.NO


def test_the_raw_content_signal_values_are_kept() -> None:
    result = parse_robots_text("Content-Signal: search=yes\nContent-Signal: ai-train=no\n")
    assert result.content_signals.raw_values == ("search=yes", "ai-train=no")


# --------------------------------------------------------------------------- #
# comments
# --------------------------------------------------------------------------- #


def test_an_inline_comment_is_kept_separately_from_the_value() -> None:
    result = parse_robots_text("Disallow: /admin # internal only\n")
    directive = result.directives[0]
    assert directive.value == "/admin"
    assert directive.comment == " internal only"
    assert to_text(result) == "Disallow: /admin # internal only\n"


def test_a_comment_only_line_is_classified_as_a_comment() -> None:
    result = parse_robots_text("# hello\n")
    assert result.directives[0].classification is DirectiveClass.COMMENT
    assert result.directives[0].comment == " hello"


def test_a_file_that_is_almost_all_comments_is_reported() -> None:
    document = "".join(f"# line {index}\n" for index in range(25)) + "User-agent: *\n"
    assert WarningCode.EXCESSIVE_COMMENTS in codes(document)


def test_a_file_with_a_few_comments_is_not_reported() -> None:
    assert WarningCode.EXCESSIVE_COMMENTS not in codes("# note\nUser-agent: *\nDisallow: /x\n")


# --------------------------------------------------------------------------- #
# bytes, encoding and the RFC 9309 parse limit
# --------------------------------------------------------------------------- #


def test_the_parser_version_is_on_every_result() -> None:
    assert parse_robots_text("").parser_version == PARSER_VERSION


def test_utf8_bytes_are_decoded_cleanly() -> None:
    result = parse_robots(b"User-agent: *\nDisallow: /caf\xc3\xa9\n")
    assert result.encoding.encoding == "utf-8"
    assert result.encoding.lossy is False
    assert result.groups[0].rules[0].pattern == "/café"


def test_a_utf8_bom_is_detected_and_does_not_break_the_first_directive() -> None:
    result = parse_robots(b"\xef\xbb\xbfUser-agent: *\nDisallow: /x\n")
    assert result.encoding.had_bom is True
    assert result.groups[0].tokens == ("*",)


def test_a_declared_charset_is_used_when_the_bytes_are_not_utf8() -> None:
    body = "User-agent: *\nDisallow: /приват\n".encode("windows-1251")
    result = parse_robots(body, declared_charset="windows-1251")
    assert result.encoding.encoding == "windows-1251"
    assert result.encoding.lossy is False
    assert result.groups[0].rules[0].pattern == "/приват"


def test_utf8_bytes_beat_a_contradicting_single_byte_declaration() -> None:
    """ISO-8859-1 decodes any byte string at all.

    Obeying the header first meant a genuinely UTF-8 file was read as mojibake
    with no mismatch reported, because the declaration had been honoured.
    """
    result = parse_robots("User-agent: *\nDisallow: /café\n".encode(), declared_charset="iso-8859-1")
    assert result.encoding.encoding == "utf-8"
    assert result.groups[0].rules[0].pattern == "/café"


def test_an_ascii_body_keeps_its_declared_charset_and_raises_no_mismatch() -> None:
    """Every ASCII-compatible charset gives the same text for ASCII bytes.

    Calling it utf-8 and warning about a mismatch would be noise, and noise in
    a warning list is what teaches an operator to stop reading it.
    """
    result = parse_robots(b"User-agent: *\nDisallow: /x\n", declared_charset="iso-8859-1")
    assert result.encoding.encoding == "iso-8859-1"
    assert result.encoding.mismatched_declaration is False
    assert WarningCode.ENCODING_MISMATCH not in [warning.code for warning in result.warnings]


def test_a_junk_charset_declaration_does_not_stop_the_parse() -> None:
    result = parse_robots(b"User-agent: *\n", declared_charset="utf-8-but-not-really")
    assert result.encoding.encoding == "utf-8"


def test_a_declared_charset_contradicting_the_bytes_is_reported() -> None:
    result = parse_robots("User-agent: *\nDisallow: /café\n".encode(), declared_charset="iso-8859-1")
    assert result.encoding.mismatched_declaration is True
    assert WarningCode.ENCODING_MISMATCH in [warning.code for warning in result.warnings]


def test_non_utf8_bytes_are_decoded_by_detection_and_the_rules_survive() -> None:
    """The detector gets the next say after strict UTF-8 fails.

    Whichever legacy encoding it picks, the directives must still parse: a file
    that is windows-1251 or Shift-JIS is a file real crawlers read.
    """
    result = parse_robots(b"User-agent: *\nDisallow: /\xff\xfe\xfd\xfc\x81\x8d\n")
    assert result.encoding.encoding != "utf-8"
    assert result.groups[0].tokens == ("*",)
    assert len(result.groups[0].rules) == 1


def test_latin1_is_the_last_resort_when_nothing_can_be_detected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercises the fallback by making detection fail.

    The only way to reach it deterministically: charset-normalizer finds
    *something* plausible for almost any byte string, which is the right
    behaviour and also why the last resort needs forcing to be tested.
    """
    monkeypatch.setattr(decoding, "_detect", lambda _body: None)
    result = parse_robots(b"User-agent: *\nDisallow: /\xff\xfe\x81\n")
    assert result.encoding.encoding == "latin-1"
    assert result.encoding.confidence == 0.0
    assert WarningCode.INVALID_UTF8 in [warning.code for warning in result.warnings]
    # latin-1 maps every byte, so nothing is lost and the bytes are recoverable.
    assert result.directives[1].value.encode("latin-1") == b"/\xff\xfe\x81"


def test_a_truncated_body_is_reported() -> None:
    result = parse_robots(b"User-agent: *\nDisallow: /x\n", truncated=True)
    assert result.encoding.truncated is True
    assert WarningCode.OVERSIZE_TRUNCATED in [warning.code for warning in result.warnings]


def test_bytes_past_the_rfc_parse_limit_are_not_parsed_and_are_reported() -> None:
    """RFC 9309 section 2.5: a crawler must parse at least the first 500 KiB.

    A rule after the limit is not enforced by anyone, so it must not be
    reported as if it were.
    """
    filler = b"# padding padding padding padding padding padding padding\n"
    body = b"User-agent: *\n" + filler * (MAX_ROBOTS_BYTES // len(filler) + 10)
    body += b"Disallow: /after-the-limit\n"
    result = parse_robots(body)
    patterns = [rule.pattern for group in result.groups for rule in group.rules]
    assert "/after-the-limit" not in patterns
    assert WarningCode.CONTENT_AFTER_LIMIT in [warning.code for warning in result.warnings]


def test_the_byte_length_is_the_whole_response_not_the_parsed_part() -> None:
    body = b"#" + b"a" * 2000 + b"\n"
    result = parse_robots(body, parse_limit=100)
    assert result.encoding.byte_length == len(body)


@settings(deadline=None)  # the first example pays the import and decoder warm-up; see PROGRESS issue 25
@given(st.binary(max_size=400))
def test_the_parser_never_raises_on_arbitrary_bytes(raw: bytes) -> None:
    """A robots.txt body is whatever a server sent.

    A parser that raises on malformed input would turn one bad origin into a
    failed run.
    """
    result = parse_robots(raw)
    assert result.parser_version == PARSER_VERSION
