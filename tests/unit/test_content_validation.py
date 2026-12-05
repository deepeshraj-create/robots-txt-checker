"""Was this actually a robots.txt?

The test that matters most here is the HTML soft 404. A styled "page not found"
served with status 200 parses to a file with no groups and no rules, which is
indistinguishable from a permissive robots.txt. Reporting one as the other is
the single most dangerous thing this system could get wrong, so the
classification runs before the parse and ``parseable`` is false for markup.
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from robots_intel.domain.robots.validation import (
    HTML_MARKERS,
    ROBOTS_KEYS,
    classify_content,
    parse_content_type,
)
from robots_intel.domain.status import ContentValidity

ROBOTS = b"User-agent: *\nDisallow: /admin\n"
HOMEPAGE = b"<!DOCTYPE html>\n<html><head><title>Example</title></head><body>hi</body></html>"


# --------------------------------------------------------------------------- #
# content type parsing
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("header", "media", "charset"),
    [
        ("text/plain", "text/plain", None),
        ("text/plain; charset=utf-8", "text/plain", "utf-8"),
        ("TEXT/PLAIN; CharSet=UTF-8", "text/plain", "UTF-8"),
        ('text/plain; charset="utf-8"', "text/plain", "utf-8"),
        ("text/plain;charset=windows-1251;foo=bar", "text/plain", "windows-1251"),
        ("text/html; charset=", "text/html", None),
        ("", None, None),
        (None, None, None),
        (";;;", None, None),
    ],
)
def test_the_content_type_is_split_into_media_type_and_charset(
    header: str | None, media: str | None, charset: str | None
) -> None:
    assert parse_content_type(header) == (media, charset)


@given(st.text(max_size=80))
def test_parsing_a_content_type_never_raises(header: str) -> None:
    """A header is whatever a server sent."""
    assert isinstance(parse_content_type(header), tuple)


# --------------------------------------------------------------------------- #
# the classifications
# --------------------------------------------------------------------------- #


def test_a_real_robots_txt_is_valid() -> None:
    result = classify_content(ROBOTS, "text/plain; charset=utf-8")
    assert result.validity is ContentValidity.VALID_ROBOTS
    assert result.parseable is True
    assert result.declared_charset == "utf-8"


@pytest.mark.parametrize("body", [b"", b"\n", b"   \n\t\n", b"\r\n"])
def test_an_empty_body_is_empty_and_parseable(body: bytes) -> None:
    """An empty robots.txt is valid and means "no rules".

    It must not be reported as an error, and it must not be reported as a
    restriction either.
    """
    result = classify_content(body, "text/plain")
    assert result.validity is ContentValidity.EMPTY
    assert result.parseable is True


@pytest.mark.parametrize("marker", [marker.decode("ascii") for marker in HTML_MARKERS])
def test_every_markup_marker_is_recognised(marker: str) -> None:
    result = classify_content(f"{marker} rest of the document".encode(), "text/html")
    assert result.validity is ContentValidity.HTML_SOFT_404
    assert result.looks_like_html is True
    assert result.parseable is False


def test_an_html_page_is_not_parsed_even_when_served_as_text_plain() -> None:
    """The body outranks the header. A header is a claim; the body is evidence."""
    result = classify_content(HOMEPAGE, "text/plain; charset=utf-8")
    assert result.validity is ContentValidity.HTML_SOFT_404
    assert result.parseable is False


def test_the_soft_404_notes_say_why_it_is_not_parsed() -> None:
    result = classify_content(HOMEPAGE, "text/html")
    joined = " ".join(result.notes)
    assert "permissive robots.txt" in joined


def test_leading_whitespace_does_not_hide_markup() -> None:
    assert classify_content(b"\n\n   <!DOCTYPE html>\n<html>", "text/html").validity is (
        ContentValidity.HTML_SOFT_404
    )


def test_sitemap_xml_served_as_robots_is_recognised_and_never_parsed() -> None:
    """The brief forbids touching sitemap XML at all.

    Recognising it is how the document gets discarded rather than parsed.
    """
    body = b'<?xml version="1.0"?><urlset><url><loc>https://e.test/a</loc></url></urlset>'
    result = classify_content(body, "application/xml")
    assert result.validity is ContentValidity.HTML_SOFT_404
    assert result.parseable is False


@pytest.mark.parametrize(
    "body",
    [
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR",
        b"GIF89a\x00\x01\x00\x01",
        b"%PDF-1.4\n\x00\x01\x02\x03\x04\x05\x06\x07",
        bytes(range(1, 9)) * 10,
    ],
)
def test_binary_content_is_recognised(body: bytes) -> None:
    result = classify_content(body, "application/octet-stream")
    assert result.validity is ContentValidity.BINARY
    assert result.parseable is False


def test_a_tab_or_newline_does_not_make_a_file_binary() -> None:
    """Tab, LF, CR, VT and FF appear in real, if untidy, text files."""
    result = classify_content(b"User-agent:\t*\r\nDisallow:\x0b/x\x0c\n", "text/plain")
    assert result.validity is not ContentValidity.BINARY


@pytest.mark.parametrize(
    "content_type",
    [
        "application/octet-stream",
        "text/x-robots",
        "binary/octet-stream",
        "application/robots+txt",
    ],
)
def test_a_tolerated_wrong_content_type_is_still_parsed(content_type: str) -> None:
    """Google's documented behaviour: the content type is not trusted, the body is."""
    result = classify_content(ROBOTS, content_type)
    assert result.validity is ContentValidity.WRONG_CONTENT_TYPE_BUT_PARSEABLE
    assert result.parseable is True
    assert "crawlers trust the body" in " ".join(result.notes)


def test_an_unexpected_content_type_with_real_directives_is_still_parsed() -> None:
    result = classify_content(ROBOTS, "application/json")
    assert result.validity is ContentValidity.WRONG_CONTENT_TYPE_BUT_PARSEABLE
    assert result.parseable is True


def test_an_unexpected_content_type_with_no_directives_is_not_robots() -> None:
    result = classify_content(b"just some prose about nothing at all\n", "application/json")
    assert result.validity is ContentValidity.NOT_ROBOTS
    assert result.parseable is False


def test_plain_text_with_no_directive_is_not_robots() -> None:
    """A text file with no ``User-agent``, ``Allow``, ``Disallow`` or ``Sitemap``
    line is not evidence of a robots.txt."""
    result = classify_content(b"Not Found\n", "text/plain")
    assert result.validity is ContentValidity.NOT_ROBOTS
    assert result.parseable is False


def test_a_robots_txt_with_no_content_type_at_all_is_parsed() -> None:
    result = classify_content(ROBOTS, None)
    assert result.validity is ContentValidity.VALID_ROBOTS
    assert result.parseable is True


@pytest.mark.parametrize("key", list(ROBOTS_KEYS))
def test_any_robots_key_is_evidence_of_a_robots_txt(key: str) -> None:
    result = classify_content(f"# a comment\n  {key} value\n".encode(), None)
    assert result.validity is ContentValidity.VALID_ROBOTS


def test_a_comment_only_file_is_not_robots_without_a_directive() -> None:
    """Honest rather than generous: a file of comments has no rules, and
    claiming it is a robots.txt would license reporting it as permissive."""
    result = classify_content(b"# this is a comment and nothing else\n", "text/plain")
    assert result.validity is ContentValidity.NOT_ROBOTS


@given(st.binary(max_size=400), st.one_of(st.none(), st.text(max_size=40)))
def test_classification_never_raises(body: bytes, content_type: str | None) -> None:
    result = classify_content(body, content_type)
    assert isinstance(result.validity, ContentValidity)
    assert isinstance(result.parseable, bool)
