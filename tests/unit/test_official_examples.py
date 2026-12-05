"""Gate 8: the official RFC 9309 and Google matching examples, as fixtures (brief §7.5).

Sources, read on 2026-12-05 (through a web-fetch of each page; the examples are
transcribed here, outcomes paraphrased by the page are stated as the page states them):

* RFC 9309, https://www.rfc-editor.org/rfc/rfc9309.html — section 2.2.2 (Figure 4,
  percent-encoding), section 2.2.3 (Figure 6), section 5.1 "Simple Example" and
  section 5.2 "Longest Match".
* Google Search Central, "How Google interprets the robots.txt specification",
  https://developers.google.com/search/docs/crawling-indexing/robots/robots_txt —
  "URL matching based on path values" and "Order of precedence for rules".

Known transcription notes: RFC 5.2's prose names the URI ``/example/page/disallow.gif``
while its rule reads ``disallowed.gif``; the rule's own path is used here, which is what
the example is about (the longer ``Disallow`` wins). Google's ``/``, ``/*`` and ``/$``
rows give descriptions but no example paths; paths here illustrate those descriptions.
"""

from __future__ import annotations

import pytest

from robots_intel.domain.robots.matcher import match_path, matches_pattern, select_group
from robots_intel.domain.robots.models import RuleMatch
from robots_intel.domain.robots.parser import parse_robots_text
from robots_intel.domain.status import ParserProfile
from robots_intel.domain.urls.normalization import percent_encoded_target


def decide(text: str, agent: str, url_path: str, profile: ParserProfile = ParserProfile.RFC9309) -> RuleMatch:
    path, separator, query = url_path.partition("?")
    selection = select_group(parse_robots_text(text), agent, profile=profile)
    return match_path(selection, path, query if separator else "")


# --------------------------------------------------------------------------- #
# RFC 9309 section 5.1 — Simple Example
# --------------------------------------------------------------------------- #

RFC_5_1 = """User-Agent: *
Disallow: *.gif$
Disallow: /example/
Allow: /publications/

User-Agent: foobot
Disallow:/
Allow:/example/page.html
Allow:/example/allowed.gif

User-Agent: barbot
User-Agent: bazbot
Disallow: /example/page.html

User-Agent: quxbot

EOF
"""


@pytest.mark.parametrize(
    ("agent", "path", "allowed"),
    [
        # "*": /publications/ allowed; /example/ and any .gif disallowed.
        ("anybot", "/publications/", True),
        ("anybot", "/publications/2024/paper.html", True),
        ("anybot", "/example/", False),
        ("anybot", "/example/page.html", False),
        ("anybot", "/images/logo.gif", False),
        ("anybot", "/images/logo.gif.html", True),  # "$" anchors the .gif rule
        ("anybot", "/other/page.html", True),
        # foobot: only the two allowed URLs ("Disallow:/" without a space is fine).
        ("foobot", "/example/page.html", True),
        ("foobot", "/example/allowed.gif", True),
        ("foobot", "/example/other.html", False),
        ("foobot", "/", False),
        # barbot and bazbot share one group: only /example/page.html is disallowed.
        ("barbot", "/example/page.html", False),
        ("bazbot", "/example/page.html", False),
        ("barbot", "/example/other.html", True),
        ("bazbot", "/images/logo.gif", True),  # their own group: the * .gif rule does not apply
        # quxbot: an empty group, so nothing is restricted.
        ("quxbot", "/example/page.html", True),
        ("quxbot", "/images/logo.gif", True),
    ],
)
def test_rfc9309_simple_example(agent: str, path: str, allowed: bool) -> None:
    assert decide(RFC_5_1, agent, path).allowed is allowed


def test_rfc9309_simple_example_keeps_the_trailing_eof_line_as_unknown() -> None:
    """The figure ends with an "EOF" marker; it is not a directive and must not be dropped."""
    parse = parse_robots_text(RFC_5_1)
    assert any(d.raw == "EOF" for d in parse.directives)


def test_rfc9309_longest_match() -> None:
    """Section 5.2: the longer Disallow beats the shorter Allow."""
    text = "User-Agent: foobot\nAllow: /example/page/\nDisallow: /example/page/disallowed.gif\n"
    match = decide(text, "foobot", "/example/page/disallowed.gif")
    assert not match.allowed
    assert match.deciding_rule is not None
    assert match.deciding_rule.pattern == "/example/page/disallowed.gif"
    assert decide(text, "foobot", "/example/page/other.gif").allowed


# --------------------------------------------------------------------------- #
# RFC 9309 sections 2.2.2 and 2.2.3 — percent-encoding
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("path", "query", "expected"),
    [
        ("/foo/bar", "baz=quz", "/foo/bar?baz=quz"),
        ("/foo/bar", "baz=https://foo.bar", "/foo/bar?baz=https%3A%2F%2Ffoo.bar"),
        ("/foo/bar/ツ", "", "/foo/bar/%E3%83%84"),
        ("/foo/bar/%E3%83%84", "", "/foo/bar/%E3%83%84"),
        ("/foo/bar/%62%61%7A", "", "/foo/bar/baz"),
    ],
)
def test_rfc9309_figure_4_path_to_match(path: str, query: str, expected: str) -> None:
    assert percent_encoded_target(path, query) == expected


@pytest.mark.parametrize(
    ("rule", "path"),
    [
        ("/path/file-with-a-%2A.html", "/path/file-with-a-*.html"),
        ("/path/foo-%24", "/path/foo-$"),
    ],
)
def test_rfc9309_figure_6_encoded_special_characters_match_literally(rule: str, path: str) -> None:
    assert not decide(f"User-agent: *\nDisallow: {rule}\n", "bot", path).allowed


# --------------------------------------------------------------------------- #
# Google — URL matching based on path values
# --------------------------------------------------------------------------- #

GOOGLE_PATHS: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = [
    (
        "/fish",
        (
            "/fish",
            "/fish.html",
            "/fish/salmon.html",
            "/fishheads",
            "/fishheads/yummy.html",
            "/fish.php?id=anything",
        ),
        ("/Fish.asp", "/catfish", "/?id=fish", "/desert/fish"),
    ),
    (
        "/fish*",
        (
            "/fish",
            "/fish.html",
            "/fish/salmon.html",
            "/fishheads",
            "/fishheads/yummy.html",
            "/fish.php?id=anything",
        ),
        ("/Fish.asp", "/catfish", "/?id=fish", "/desert/fish"),
    ),
    (
        "/fish/",
        ("/fish/", "/fish/?id=anything", "/fish/salmon.htm"),
        ("/fish", "/fish.html", "/animals/fish/", "/Fish/Salmon.asp"),
    ),
    (
        "/*.php",
        (
            "/index.php",
            "/filename.php",
            "/folder/filename.php",
            "/folder/filename.php?parameters",
            "/folder/any.php.file.html",
            "/filename.php/",
        ),
        ("/", "/windows.PHP"),
    ),
    (
        "/*.php$",
        ("/filename.php", "/folder/filename.php"),
        ("/filename.php?parameters", "/filename.php/", "/filename.php5", "/windows.PHP"),
    ),
    (
        "/fish*.php",
        ("/fish.php", "/fishheads/catfish.php?parameters"),
        ("/Fish.PHP",),
    ),
    # Described, not exemplified, on the page: "/" and "/*" match everything, "/$" only the root.
    ("/", ("/", "/anything/at/all", "/?q=1"), ()),
    ("/*", ("/", "/anything/at/all", "/?q=1"), ()),
    ("/$", ("/",), ("/page", "/?q=1")),
]


@pytest.mark.parametrize(
    ("pattern", "matching", "not_matching"), GOOGLE_PATHS, ids=[row[0] for row in GOOGLE_PATHS]
)
def test_google_url_matching_examples(
    pattern: str, matching: tuple[str, ...], not_matching: tuple[str, ...]
) -> None:
    text = f"User-agent: googlebot\nDisallow: {pattern}\n"
    for url in matching:
        assert not decide(text, "Googlebot", url, ParserProfile.GOOGLE).allowed, (
            f"{pattern} should match {url}"
        )
    for url in not_matching:
        assert decide(text, "Googlebot", url, ParserProfile.GOOGLE).allowed, (
            f"{pattern} should not match {url}"
        )


def test_google_trailing_star_is_ignored() -> None:
    """The page says ``/fish*`` is equivalent to ``/fish``; checked over every listed path."""
    for _, matching, not_matching in GOOGLE_PATHS[:2]:
        for url in (*matching, *not_matching):
            path, _, query = url.partition("?")
            target = percent_encoded_target(path, query)
            assert matches_pattern("/fish", target) is matches_pattern("/fish*", target)


# --------------------------------------------------------------------------- #
# Google — order of precedence for rules
# --------------------------------------------------------------------------- #

GOOGLE_PRECEDENCE = [
    ("/page", ("Allow: /p", "Disallow: /"), "Allow: /p"),
    ("/folder/page", ("Allow: /folder", "Disallow: /folder"), "Allow: /folder"),
    ("/page.htm", ("Allow: /page", "Disallow: /*.htm"), "Disallow: /*.htm"),
    ("/page.php5", ("Allow: /page", "Disallow: /*.ph"), "Allow: /page"),
    ("/", ("Allow: /$", "Disallow: /"), "Allow: /$"),
    ("/page.htm", ("Allow: /$", "Disallow: /"), "Disallow: /"),
]


@pytest.mark.parametrize(("url", "rules", "winner"), GOOGLE_PRECEDENCE)
@pytest.mark.parametrize("profile", [ParserProfile.GOOGLE, ParserProfile.RFC9309])
def test_google_order_of_precedence(
    url: str, rules: tuple[str, ...], winner: str, profile: ParserProfile
) -> None:
    """Google's examples, which RFC 9309's longest-match rule reproduces exactly."""
    text = "User-agent: googlebot\n" + "\n".join(rules) + "\n"
    match = decide(text, "Googlebot", url, profile)
    assert match.deciding_rule is not None
    decided = f"{'Allow' if match.deciding_rule.allow else 'Disallow'}: {match.deciding_rule.pattern}"
    assert decided == winner
    assert match.allowed is winner.startswith("Allow")
