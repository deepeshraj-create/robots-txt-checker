"""Stage 7c: the Wayback Machine and Common Crawl, replayed from cassettes.

Every cassette in ``tests/cassettes/history/`` was recorded from the live
archive on 2026-12-05 by ``tests/live/test_record_history_cassettes.py``.
Nothing here reaches the network: ``CassetteTransport`` raises on any request
it does not hold, the ``Range`` header included.

What the recordings showed, and these tests pin:

* both archives fold ``www.`` and the scheme into one key, so an index answer
  for ``example.com/robots.txt`` holds ``www.example.com``'s captures too, and
  they must be filtered out;
* a Wayback ``id_`` replay redirects to the capture the archive considers
  nearest, which for two of the three kept example.com captures was
  ``www.example.com``'s 404: reported as "landed on another URL's capture";
* Common Crawl's recent crawls hold only 404 captures of example.com's
  robots.txt, so it has no snapshots there.
"""

from __future__ import annotations

import base64
import gzip
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from robots_intel.domain.history.snapshots import ARCHIVE_COMMON_CRAWL, ARCHIVE_WAYBACK
from robots_intel.domain.origins.models import Origin
from robots_intel.domain.status import HistoricalStatus
from robots_intel.infrastructure.discovery.client import EvidenceClient
from robots_intel.infrastructure.history.requests import check_archive_request
from robots_intel.infrastructure.history.sources import CommonCrawlHistorySource, WaybackHistorySource
from tests.conftest import FakeClock
from tests.fixtures.cassettes import CASSETTES, CassetteTransport

HISTORY = CASSETTES / "history"
EXAMPLE = Origin("https", "example.com")


def client(cassette: Path) -> tuple[EvidenceClient, CassetteTransport]:
    transport = CassetteTransport(cassette)
    evidence = EvidenceClient(
        clock=FakeClock(), transport=transport, check=check_archive_request, max_redirects=3
    )
    return evidence, transport


def recorded_rows(cassette: Path, index: int = 0) -> list[list[str]]:
    document = json.loads(cassette.read_text(encoding="utf-8"))
    rows: list[list[str]] = json.loads(document["interactions"][index]["response"]["body"])
    return rows


# --------------------------------------------------------------------------- #
# Wayback
# --------------------------------------------------------------------------- #


async def test_wayback_keeps_only_this_hosts_200_changes() -> None:
    cassette = HISTORY / "wayback_example_com.json"
    evidence, transport = client(cassette)
    listed = await WaybackHistorySource(evidence).list_snapshots(EXAMPLE, limit=3)
    await evidence.aclose()

    rows = recorded_rows(cassette)[1:]
    assert listed.captures_seen == len(rows)
    assert any("www.example.com" in row[1] for row in rows)  # the archive folded www in
    assert listed.status is HistoricalStatus.SNAPSHOTS_FOUND
    assert listed.unavailable_reason is None
    assert [(s.timestamp.date().isoformat(), s.original_url) for s in listed.snapshots] == [
        ("2004-10-14", "http://example.com/robots.txt"),
        ("2006-04-25", "http://example.com/robots.txt"),
        ("2013-10-27", "https://example.com/robots.txt"),
    ]
    assert all("www." not in s.original_url for s in listed.snapshots)
    assert all(s.archive == ARCHIVE_WAYBACK and s.status == 200 for s in listed.snapshots)
    assert len(transport.requests) == 1


async def test_wayback_replays_raw_and_names_a_capture_of_another_url() -> None:
    evidence, transport = client(HISTORY / "wayback_example_com.json")
    source = WaybackHistorySource(evidence)
    listed = await source.list_snapshots(EXAMPLE, limit=3)
    bodies = [await source.fetch_snapshot(ref) for ref in listed.snapshots]
    await evidence.aclose()

    first, second, third = bodies
    for redirected in (first, second):
        assert redirected.content is None
        assert redirected.error is not None
        assert redirected.error.startswith("Wayback replay landed on another URL's capture:")
        assert "www.example.com" in redirected.error
    assert third.error is None
    assert third.content is not None
    assert b"<html" not in third.content.lower()  # id_ mode: no archive banner
    assert not third.truncated
    # One redirect followed per redirected capture, each checked; nothing else.
    assert len(transport.requests) == 1 + 2 + 2 + 1


async def test_wayback_limit_samples_evenly() -> None:
    evidence, _ = client(HISTORY / "wayback_example_com.json")
    every = await WaybackHistorySource(evidence).list_snapshots(EXAMPLE, limit=500)
    one = await WaybackHistorySource(evidence).list_snapshots(EXAMPLE, limit=1)  # cached answer
    await evidence.aclose()
    assert len(every.snapshots) > 3
    assert one.snapshots == (every.snapshots[-1],)
    assert all(a.digest != b.digest for a, b in zip(every.snapshots, every.snapshots[1:], strict=False))


async def test_wayback_is_asked_about_the_exact_host_and_port() -> None:
    evidence, transport = client(HISTORY / "wayback_example_com.json")
    with pytest.raises(AssertionError, match="is not in"):
        await WaybackHistorySource(evidence).list_snapshots(Origin("https", "example.com", 8443))
    await evidence.aclose()
    assert "example.com%3A8443%2Frobots.txt" in transport.requests[0]


# --------------------------------------------------------------------------- #
# Common Crawl
# --------------------------------------------------------------------------- #


async def test_common_crawl_404_captures_are_not_snapshots() -> None:
    evidence, transport = client(HISTORY / "common_crawl_example_com.json")
    listed = await CommonCrawlHistorySource(evidence, collections=2).list_snapshots(EXAMPLE, limit=3)
    await evidence.aclose()
    assert listed.archive == ARCHIVE_COMMON_CRAWL
    assert listed.status is HistoricalStatus.NO_SNAPSHOTS
    assert listed.unavailable_reason is None
    assert listed.snapshots == ()
    assert listed.captures_seen > 0
    assert [u.split("?")[0].rsplit("/", 1)[-1] for u in transport.requests] == [
        "collinfo.json",
        "CC-MAIN-2026-47-index",
        "CC-MAIN-2026-43-index",
    ]


def test_cassettes_hold_no_cookie_or_credential() -> None:
    for cassette in HISTORY.glob("*.json"):
        text = cassette.read_text(encoding="utf-8").lower()
        for marker in ("set-cookie", "authorization", "bearer ", "x-nid"):
            assert marker not in text, (cassette.name, marker)


def test_recordings_are_dated() -> None:
    for cassette in HISTORY.glob("*.json"):
        recorded = datetime.fromisoformat(json.loads(cassette.read_text(encoding="utf-8"))["recorded_at"])
        assert recorded.astimezone(UTC).date().isoformat() == "2026-12-05"


IANA = Origin("https", "www.iana.org")


async def test_common_crawl_reads_one_real_warc_record_by_range() -> None:
    evidence, transport = client(HISTORY / "common_crawl_iana_org.json")
    source = CommonCrawlHistorySource(evidence, collections=1)
    listed = await source.list_snapshots(IANA, limit=3)
    (snapshot,) = listed.snapshots  # every 200 capture in the index has one digest
    body = await source.fetch_snapshot(snapshot)
    await evidence.aclose()

    assert listed.status is HistoricalStatus.SNAPSHOTS_FOUND
    assert listed.captures_seen == 53
    assert snapshot.original_url.endswith("www.iana.org/robots.txt")
    assert "/robotstxt/" in snapshot.archive_url
    assert snapshot.byte_range is not None
    assert body.error is None
    assert body.content is not None
    assert len(body.content) == 24  # the record's own Content-Length
    assert b"User-agent" in body.content or b"user-agent" in body.content.lower()
    assert transport.requests[-1] == snapshot.archive_url


async def test_a_record_for_another_url_is_refused() -> None:
    evidence, _ = client(HISTORY / "common_crawl_iana_org.json")
    source = CommonCrawlHistorySource(evidence, collections=1)
    (snapshot,) = (await source.list_snapshots(IANA)).snapshots
    other = replace(snapshot, original_url="https://www.iana.org/robots.txt?x")
    body = await source.fetch_snapshot(other)
    await evidence.aclose()
    assert body.content is None
    assert body.error is not None
    assert body.error.startswith("Common Crawl WARC record is for ")


def test_archived_http_headers_carry_no_cookie() -> None:
    """The WARC records are binary in the cassette, so the text scan above cannot see into them."""
    for cassette in HISTORY.glob("*.json"):
        for interaction in json.loads(cassette.read_text(encoding="utf-8"))["interactions"]:
            encoded = interaction["response"].get("body_base64")
            if encoded:
                text = gzip.decompress(base64.b64decode(encoded)).decode("latin-1").lower()
                assert "set-cookie" not in text
                assert "cookie:" not in text
