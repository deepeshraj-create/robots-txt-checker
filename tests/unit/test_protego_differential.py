"""Gate 8: differential test against ``protego`` (brief §7.5), disagreements recorded.

``protego`` (a dev dependency, used only here) is Scrapy's robots.txt parser. Over
a seeded generated corpus and the real robots.txt bodies held in this repository,
every decision is compared. The two implementations are expected to differ in
exactly two documented ways (``docs/LIMITATIONS.md`` §3.8, ADR 0020); any other
disagreement fails this test, and the measured counts are asserted so a change
in either implementation is noticed.

1. **empty query** — ``/page?`` with nothing after ``?``. This matcher receives
   path and query separately and compares ``/page``; protego compares ``/page?``.
2. **query ``:`` or ``/``** — RFC 9309 Figure 4 percent-encodes them in the
   query (``?u=https%3A%2F%2F…``); protego does not, so an anchored or
   ``/``-suffix rule can decide differently on such a URL.
"""

from __future__ import annotations

import base64
import json
import random
from typing import Final

from protego import Protego

from robots_intel.domain.robots.matcher import match_path, select_group
from robots_intel.domain.robots.parser import parse_robots_text
from robots_intel.infrastructure.history.warc import read_robots_record
from tests.fixtures.cassettes import CASSETTES
from tests.fixtures.sample_run import ROBOTS_BYTES

SEED: Final = 20261205
DOCUMENTS: Final = 1500
PATHS_PER_DOCUMENT: Final = 5
EMPTY_QUERY: Final = "empty_query"
QUERY_SLASH_OR_COLON: Final = "query_slash_or_colon"

_PATTERN_PIECES = ["/", "a", "b", ".", "*", "?", "=", "%2A", "~", "%7E", "é"]
_PATH_PIECES = ["a", "b", "/", ".", "?", "=", "~", "%7E", "é", "*", ":"]


def ours(text: str, url: str, agent: str = "bot") -> bool:
    path, separator, query = url.partition("?")
    selection = select_group(parse_robots_text(text), agent)
    return match_path(selection, path, query if separator else "").allowed


def theirs(text: str, url: str, agent: str = "bot") -> bool:
    return bool(Protego.parse(text).can_fetch(f"https://example.com{url}", agent))


def category(url: str) -> str | None:
    _, separator, query = url.partition("?")
    if separator and query == "":
        return EMPTY_QUERY
    if separator and (":" in query or "/" in query):
        return QUERY_SLASH_OR_COLON
    return None


def generated_corpus() -> list[tuple[str, str]]:
    rng = random.Random(SEED)  # noqa: S311 - a reproducible test corpus, not a secret
    cases = []
    for _ in range(DOCUMENTS):
        rules = []
        for _ in range(rng.randint(1, 4)):
            pattern = "/" + "".join(rng.choice(_PATTERN_PIECES) for _ in range(rng.randint(0, 5)))
            pattern += "$" if rng.random() < 0.3 else ""
            rules.append(f"{'Allow' if rng.random() < 0.4 else 'Disallow'}: {pattern}")
        text = "User-agent: *\n" + "\n".join(rules) + "\n"
        for _ in range(PATHS_PER_DOCUMENT):
            cases.append((text, "/" + "".join(rng.choice(_PATH_PIECES) for _ in range(rng.randint(0, 7)))))
    return cases


def real_bodies() -> list[str]:
    """The robots.txt bodies this repository holds: the sample fixture and the recorded archive captures."""
    bodies = [ROBOTS_BYTES.decode("utf-8")]
    wayback = json.loads((CASSETTES / "history" / "wayback_example_com.json").read_text(encoding="utf-8"))
    bodies += [
        i["response"]["body"]
        for i in wayback["interactions"]
        if "id_/" in i["request"]["url"] and i["response"].get("status") == 200 and i["response"].get("body")
    ]
    iana = json.loads((CASSETTES / "history" / "common_crawl_iana_org.json").read_text(encoding="utf-8"))
    for interaction in iana["interactions"]:
        if "body_base64" in interaction["response"]:
            record = read_robots_record(
                base64.b64decode(interaction["response"]["body_base64"]), max_body=512 * 1024
            )
            bodies.append(record.body.decode("utf-8", "replace"))
    return bodies


REAL_PATHS = ("/", "/admin", "/admin/public", "/catalogue?sort=price", "/assignments/", "/robots.txt", "/a?")


def test_the_only_disagreements_with_protego_are_the_two_documented_ones() -> None:
    unexplained: list[tuple[str, str, bool, bool]] = []
    counts = {EMPTY_QUERY: 0, QUERY_SLASH_OR_COLON: 0}
    cases = generated_corpus()
    for text, url in cases:
        mine, protego = ours(text, url), theirs(text, url)
        if mine == protego:
            continue
        kind = category(url)
        if kind is None:
            unexplained.append((text, url, mine, protego))
        else:
            counts[kind] += 1
    assert unexplained == []
    # Measured on 2026-12-05 with protego 0.7.0 over 7500 decisions: 12 empty-query cases and
    # no query-slash case in this corpus (the pinned example below shows that one). A change
    # in these counts means one of the two implementations moved: look before re-pinning.
    assert len(cases) == DOCUMENTS * PATHS_PER_DOCUMENT == 7500
    assert counts == {EMPTY_QUERY: 12, QUERY_SLASH_OR_COLON: 0}


def test_on_the_real_bodies_in_this_repository_the_two_agree_except_documented_cases() -> None:
    bodies = real_bodies()
    assert len(bodies) >= 2  # the fixture and at least one archived capture
    for body in bodies:
        for agent in ("bot", "Googlebot", "GPTBot"):
            for url in REAL_PATHS:
                if ours(body, url, agent) != theirs(body, url, agent):
                    assert category(url) is not None, (body[:200], url, agent)


def test_the_two_categories_are_real_disagreements() -> None:
    """Pinned examples, so the documented differences stay demonstrated rather than asserted."""
    assert ours("User-agent: *\nDisallow: /$\n", "/?") is False
    assert theirs("User-agent: *\nDisallow: /$\n", "/?") is True
    assert ours("User-agent: *\nDisallow: /*/$\n", "/r?next=/x/") is True
    assert theirs("User-agent: *\nDisallow: /*/$\n", "/r?next=/x/") is False
    assert category("/a") is None
