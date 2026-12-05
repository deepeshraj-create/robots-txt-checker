"""Stage 7d: rule diffs, per-bot changes and the policy timeline (brief §7.6). Pure.

The robots.txt texts here are written for the test. The archived bytes from the
recorded cassettes are parsed in ``test_recorded_archive_bytes_are_readable``.
"""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from robots_intel.domain.history.changes import (
    RuleLine,
    SnapshotDiff,
    TimelinePoint,
    bot_state,
    diff_versions,
    parse_snapshot,
    policy_timeline,
    stated_rules,
)
from robots_intel.domain.robots.matcher import GroupSource
from robots_intel.domain.robots.models import ParseResult
from robots_intel.domain.robots.parser import parse_robots
from robots_intel.domain.status import BotVerdict
from robots_intel.infrastructure.history.warc import read_robots_record
from tests.fixtures.cassettes import CASSETTES

T0 = datetime(2023, 1, 1, tzinfo=UTC)

OPEN = b"User-agent: *\nDisallow: /private\n"
OPEN_REORDERED = b"User-agent: *\n\n# moved\nDisallow: /private\n"
GPTBOT_BLOCKED = b"User-agent: *\nDisallow: /private\n\nUser-agent: GPTBot\nDisallow: /\n"
EVERYONE_BLOCKED = b"User-agent: *\nDisallow: /\n"


def parse(text: bytes) -> ParseResult:
    return parse_robots(text)


def diff(
    before: bytes | None, after: bytes | None, tokens: tuple[str, ...] = ("*", "GPTBot")
) -> SnapshotDiff:
    return diff_versions(
        None if before is None else parse(before),
        None if after is None else parse(after),
        from_time=T0,
        to_time=T0 + timedelta(days=30),
        tokens=tokens,
    )


# --------------------------------------------------------------------------- #
# diffs
# --------------------------------------------------------------------------- #


def test_reordering_and_comments_are_not_a_change() -> None:
    assert diff(OPEN, OPEN_REORDERED).identical


def test_a_new_named_group_is_a_change_for_that_bot_only() -> None:
    changes = diff(OPEN, GPTBOT_BLOCKED)
    assert changes.added_rules == (RuleLine("gptbot", "disallow", "/"),)
    assert changes.removed_rules == ()
    (gptbot,) = changes.bots
    assert gptbot.token == "gptbot"
    assert (gptbot.before.verdict, gptbot.after.verdict) == (BotVerdict.ALLOWED, BotVerdict.FULLY_BLOCKED)
    assert (gptbot.before.source, gptbot.after.source) == (GroupSource.WILDCARD, GroupSource.NAMED)
    # The * rule no longer applies to GPTBot: shadowed, so it is "removed" for that bot.
    assert gptbot.removed == (RuleLine("*", "disallow", "/private"),)
    assert gptbot.added == (RuleLine("gptbot", "disallow", "/"),)
    assert gptbot.describe().startswith("gptbot: allowed -> fully_blocked; group wildcard -> named")


def test_a_wildcard_change_reaches_every_bot_that_falls_back_to_it() -> None:
    changes = diff(OPEN, EVERYONE_BLOCKED)
    assert changes.changed_bots == ("*", "gptbot")
    assert all(c.after.verdict is BotVerdict.FULLY_BLOCKED for c in changes.bots)
    assert changes.removed_rules == (RuleLine("*", "disallow", "/private"),)


def test_percent_encoding_differences_are_not_a_change() -> None:
    assert diff(b"User-agent: *\nDisallow: /a~b\n", b"User-agent: *\nDisallow: /a%7Eb\n").identical


def test_an_unreadable_side_is_unknown_not_empty() -> None:
    changes = diff(OPEN, None)
    assert changes.added_rules == changes.removed_rules == ()
    assert changes.readable == (True, False)
    assert not changes.identical
    assert {c.after.verdict for c in changes.bots} == {BotVerdict.UNKNOWN}


def test_a_crawl_delay_change_is_a_change() -> None:
    changes = diff(b"User-agent: *\nCrawl-delay: 5\n", b"User-agent: *\nCrawl-delay: 10\n", ("*",))
    (star,) = changes.bots
    assert not star.verdict_changed
    assert (star.before.crawl_delay, star.after.crawl_delay) == (5.0, 10.0)
    assert "crawl-delay 5.0 -> 10.0" in star.describe()


def test_the_deciding_rule_is_named_per_probe_path() -> None:
    state = bot_state(parse(GPTBOT_BLOCKED), "GPTBot", probe_paths=("/", "/private/x"))
    assert state.deciding == (("/", "gptbot: Disallow: /"), ("/private/x", "gptbot: Disallow: /"))
    none = bot_state(parse(OPEN), "Googlebot", probe_paths=("/",))
    assert none.deciding == (("/", None),)


# --------------------------------------------------------------------------- #
# snapshots that are not robots.txt files
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("content", "readable"),
    [
        (None, False),
        (b"<!DOCTYPE html><html><body>Not Found</body></html>", False),
        (b"\x00\x01\x02\x03binary", False),
        (b"", True),
        (OPEN, True),
    ],
)
def test_only_a_robots_txt_is_parsed(content: bytes | None, readable: bool) -> None:
    assert (parse_snapshot(content) is not None) is readable


def test_recorded_archive_bytes_are_readable() -> None:
    """The real bodies: Wayback's 2013 example.com capture and Common Crawl's www.iana.org record."""
    wayback = json.loads((CASSETTES / "history" / "wayback_example_com.json").read_text(encoding="utf-8"))
    (replayed,) = [
        i["response"]
        for i in wayback["interactions"]
        if i["request"]["url"].endswith("20131027071449id_/https://example.com/robots.txt")
    ]
    assert parse_snapshot(replayed["body"].encode("utf-8")) is not None

    iana = json.loads((CASSETTES / "history" / "common_crawl_iana_org.json").read_text(encoding="utf-8"))
    (record,) = [i["response"] for i in iana["interactions"] if "body_base64" in i["response"]]
    body = read_robots_record(base64.b64decode(record["body_base64"]), max_body=512 * 1024).body
    parsed = parse_snapshot(body)
    assert parsed is not None
    assert stated_rules(parsed)  # it states at least one rule


# --------------------------------------------------------------------------- #
# the timeline
# --------------------------------------------------------------------------- #


def point(month: int, text: bytes | None, label: str = "wayback") -> TimelinePoint:
    return TimelinePoint(T0 + timedelta(days=30 * month), None if text is None else parse(text), label)


def test_gptbot_blocked_since_with_the_window_it_changed_in() -> None:
    points = [
        point(0, OPEN),
        point(3, OPEN),
        point(7, None),  # unreadable: neither starts nor ends a period
        point(8, GPTBOT_BLOCKED),
        point(11, GPTBOT_BLOCKED, "live"),
    ]
    first, second = policy_timeline(points, "GPTBot")
    assert (first.verdict, first.snapshots, first.changed_after) == (BotVerdict.ALLOWED, 2, None)
    assert second.verdict is BotVerdict.FULLY_BLOCKED
    assert second.changed_after == points[1].timestamp
    assert second.first_seen == points[3].timestamp
    assert second.last_seen == points[4].timestamp
    assert second.describe() == (
        "gptbot fully_blocked since 2023-08 (changed between 2023-04-01 and 2023-08-29; last seen 2023-11-27)"
    )
    assert "nothing earlier was readable" in first.describe()


def test_no_readable_point_is_no_timeline() -> None:
    assert policy_timeline([point(0, None)], "*") == ()


@settings(max_examples=200, deadline=None)
@given(st.lists(st.sampled_from([OPEN, GPTBOT_BLOCKED, EVERYONE_BLOCKED, None]), max_size=25))
def test_timeline_properties(texts: list[bytes | None]) -> None:
    points = [point(i, text) for i, text in enumerate(texts)]
    periods = policy_timeline(points, "GPTBot")
    readable = [p for p in points if p.parse is not None]
    assert sum(p.snapshots for p in periods) == len(readable)
    assert all(a.verdict is not b.verdict for a, b in pairwise(periods))
    assert all(b.changed_after == a.last_seen for a, b in pairwise(periods))
    assert all(p.first_seen <= p.last_seen for p in periods)
    assert BotVerdict.UNKNOWN not in {p.verdict for p in periods}


@settings(max_examples=100, deadline=None)
@given(st.sampled_from([OPEN, OPEN_REORDERED, GPTBOT_BLOCKED, EVERYONE_BLOCKED, b""]))
def test_a_version_never_differs_from_itself(text: bytes) -> None:
    assert diff(text, text).identical
