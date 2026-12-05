"""Stage 7c: which archived captures are kept, and which archive requests may be made.

Pure rules and the archive allow-list; no request is made. The WARC tests build
their records here (labelled *constructed*); the real records are in the
cassettes, replayed by ``tests/integration/test_history_sources.py``.
"""

from __future__ import annotations

import gzip
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from robots_intel.domain.history.snapshots import (
    ARCHIVE_COMMON_CRAWL,
    ARCHIVE_WAYBACK,
    MAX_SNAPSHOT_RANGE_BYTES,
    SnapshotRef,
    archive_refusal,
    capture_matches_origin,
    historical_status,
    parse_archive_timestamp,
    select_snapshots,
)
from robots_intel.domain.origins.models import Origin
from robots_intel.domain.status import HistoricalStatus
from robots_intel.infrastructure.history.requests import (
    CC_HISTORY_FIELDS,
    WAYBACK_CDX_FIELDS,
    check_archive_request,
)
from robots_intel.infrastructure.history.warc import WarcError, read_robots_record

T0 = datetime(2020, 1, 1, tzinfo=UTC)


def ref(day: int, digest: str, archive: str = ARCHIVE_WAYBACK) -> SnapshotRef:
    return SnapshotRef(
        archive=archive,
        timestamp=T0 + timedelta(days=day),
        original_url="https://example.com/robots.txt",
        status=200,
        digest=digest,
        archive_url=f"https://web.archive.org/web/{day}id_/https://example.com/robots.txt",
    )


# --------------------------------------------------------------------------- #
# selection
# --------------------------------------------------------------------------- #


def test_a_run_of_identical_digests_is_one_version() -> None:
    kept = select_snapshots([ref(3, "B"), ref(1, "A"), ref(2, "A"), ref(4, "B"), ref(5, "A")], 10)
    assert [(k.timestamp.day, k.digest) for k in kept] == [(2, "A"), (4, "B"), (6, "A")]


def test_digests_compare_across_archives() -> None:
    kept = select_snapshots(
        [ref(1, "A"), ref(2, "A", ARCHIVE_COMMON_CRAWL), ref(3, "B", ARCHIVE_COMMON_CRAWL)], 10
    )
    assert [(k.archive, k.digest) for k in kept] == [(ARCHIVE_WAYBACK, "A"), (ARCHIVE_COMMON_CRAWL, "B")]


def test_the_sample_keeps_the_oldest_and_the_newest() -> None:
    changes = [ref(day, str(day)) for day in range(100)]
    kept = select_snapshots(changes, 5)
    assert [k.digest for k in kept] == ["0", "25", "50", "74", "99"]
    assert select_snapshots(changes, 1) == (changes[-1],)
    assert select_snapshots(changes, 0) == ()


@settings(max_examples=200, deadline=None)
@given(
    days=st.lists(st.integers(min_value=0, max_value=3000), min_size=0, max_size=60),
    digests=st.lists(st.sampled_from("ABC"), min_size=60, max_size=60),
    limit=st.integers(min_value=1, max_value=30),
)
def test_selection_properties(days: list[int], digests: list[str], limit: int) -> None:
    captures = [ref(day, digests[i]) for i, day in enumerate(days)]
    kept = select_snapshots(captures, limit)
    assert len(kept) <= limit
    assert all(k in captures for k in kept)
    assert [k.timestamp for k in kept] == sorted(k.timestamp for k in kept)
    if captures:
        assert kept
        newest = max(captures, key=lambda c: (c.timestamp, c.archive, c.archive_url))
        changes = select_snapshots(captures, len(captures))
        assert kept[-1] == changes[-1]
        if limit > 1:
            assert kept[0] == changes[0]
        assert newest.timestamp == changes[-1].timestamp or changes[-1].digest == newest.digest
    if len(select_snapshots(captures, 10_000)) <= limit:
        assert all(a.digest != b.digest for a, b in pairwise(kept))


@pytest.mark.parametrize(
    ("original", "origin", "matches"),
    [
        ("http://example.com:80/robots.txt", Origin("https", "example.com"), True),
        ("https://example.com/robots.txt", Origin("https", "example.com"), True),
        ("http://www.example.com/robots.txt", Origin("https", "example.com"), False),
        ("https://example.com/robots.txt", Origin("https", "example.com", 8443), False),
        ("https://example.com:8443/robots.txt", Origin("https", "example.com", 8443), True),
        ("https://example.com/robots.txt?x=1", Origin("https", "example.com"), False),
        ("https://example.com/a/robots.txt", Origin("https", "example.com"), False),
        ("not a url at all", Origin("https", "example.com"), False),
    ],
)
def test_a_capture_must_be_of_this_host_and_port(original: str, origin: Origin, matches: bool) -> None:
    assert capture_matches_origin(original, origin) is matches


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("20050514035021", datetime(2005, 5, 14, 3, 50, 21, tzinfo=UTC)),
        ("2005051403502", None),
        ("2005051403502x", None),
        ("20051399000000", None),
    ],
)
def test_archive_timestamps(value: str, expected: datetime | None) -> None:
    assert parse_archive_timestamp(value) == expected


@pytest.mark.parametrize(
    ("found", "answered", "asked", "status"),
    [
        (0, 0, 0, HistoricalStatus.NOT_REQUESTED),
        (3, 1, 2, HistoricalStatus.SNAPSHOTS_FOUND),
        (0, 1, 2, HistoricalStatus.SOURCE_UNAVAILABLE),
        (0, 2, 2, HistoricalStatus.NO_SNAPSHOTS),
    ],
)
def test_no_snapshots_is_claimed_only_when_every_archive_answered(
    found: int, answered: int, asked: int, status: HistoricalStatus
) -> None:
    assert historical_status(found=found, answered=answered, asked=asked) is status


# --------------------------------------------------------------------------- #
# the archive allow-list
# --------------------------------------------------------------------------- #

CDX = "https://web.archive.org/cdx/search/cdx"
CDX_OK = f"url=example.com%2Frobots.txt&output=json&fl={WAYBACK_CDX_FIELDS.replace(',', '%2C')}"
CC = "https://index.commoncrawl.org/CC-MAIN-2026-47-index"
CC_OK = f"url=example.com%2Frobots.txt&output=json&fl={CC_HISTORY_FIELDS.replace(',', '%2C')}"
WARC = (
    "https://data.commoncrawl.org/crawl-data/CC-MAIN-2026-47/segments/1793958566771.27/robotstxt/"
    "CC-MAIN-20261106152147-20261106182147-00900.warc.gz"
)


@pytest.mark.parametrize(
    ("url", "byte_range"),
    [
        (f"{CDX}?{CDX_OK}", None),
        (f"{CDX}?{CDX_OK}&filter=statuscode%3A200&collapse=digest&limit=5000", None),
        ("https://web.archive.org/web/20050514035021id_/http://example.com/robots.txt", None),
        ("https://web.archive.org/web/20050514035021id_/http://example.com:80/robots.txt", None),
        ("https://index.commoncrawl.org/collinfo.json", None),
        (f"{CC}?{CC_OK}&limit=1000", None),
        (WARC, (1145168, 1146139)),
    ],
)
def test_the_allowed_archive_requests(url: str, byte_range: tuple[int, int] | None) -> None:
    assert check_archive_request(url, byte_range) is None


@pytest.mark.parametrize(
    ("url", "byte_range", "why"),
    [
        ("https://web.archive.org/web/20050514035021/http://example.com/robots.txt", None, "neither"),
        ("https://web.archive.org/web/20050514035021id_/http://example.com/", None, "robots.txt"),
        ("https://web.archive.org/web/20050514035021id_/http://example.com/page.html", None, "robots.txt"),
        (f"{CDX}?url=example.com%2F&output=json&fl={WAYBACK_CDX_FIELDS}", None, "robots.txt"),
        (f"{CDX}?{CDX_OK}&matchType=domain", None, "outside the allowed set"),
        (f"{CDX}?{CDX_OK}&filter=statuscode%3A404", None, "exact robots.txt capture listing"),
        (
            f"{CDX}?url=example.com%2Frobots.txt&output=json&fl=original",
            None,
            "exact robots.txt capture listing",
        ),
        (f"{CC}?{CC_OK}&matchType=domain", None, "outside the allowed set"),
        (f"{CC}?url=example.com%2Frobots.txt&output=json&fl=url%2Cfilename", None, "capture listing"),
        (WARC, None, "by byte range"),
        (WARC, (0, MAX_SNAPSHOT_RANGE_BYTES), "at most"),
        (WARC, (10, 5), "not one record"),
        (WARC.replace("/robotstxt/", "/warc/"), (0, 100), "not a robots.txt WARC"),
        ("https://index.commoncrawl.org/collinfo.json", (0, 10), "byte range"),
        ("http://web.archive.org/web/20050514035021id_/http://example.com/robots.txt", None, "https only"),
        ("https://archive.org/wayback/available?url=example.com/robots.txt", None, "not an archive history"),
        ("https://example.com/robots.txt", None, "not an archive history"),
    ],
)
def test_anything_else_is_refused(url: str, byte_range: tuple[int, int] | None, why: str) -> None:
    reason = check_archive_request(url, byte_range)
    assert reason is not None
    assert why in reason


# --------------------------------------------------------------------------- #
# WARC records (constructed)
# --------------------------------------------------------------------------- #


def record(
    http: bytes, *, warc_type: str = "response", target: str = "https://example.com/robots.txt"
) -> bytes:
    head = (
        f"WARC/1.0\r\nWARC-Type: {warc_type}\r\nWARC-Target-URI: {target}\r\n"
        f"Content-Length: {len(http)}\r\n\r\n"
    ).encode()
    return gzip.compress(head + http + b"\r\n\r\n")


def test_a_constructed_record_is_read() -> None:
    http = (
        b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 25\r\n\r\nUser-agent: *\nDisallow: /"
    )
    got = read_robots_record(record(http), max_body=1024)
    assert (got.target_uri, got.http_status, got.body) == (
        "https://example.com/robots.txt",
        200,
        b"User-agent: *\nDisallow: /",
    )
    assert got.declared_length == 25
    assert not got.truncated


def test_a_chunked_or_gzipped_body_is_decoded_within_the_cap() -> None:
    chunked = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nUser-\r\n3\r\nabc\r\n0\r\n\r\n"
    assert read_robots_record(record(chunked), max_body=1024).body == b"User-abc"
    zipped = b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\n\r\n" + gzip.compress(b"x" * 100)
    got = read_robots_record(record(zipped), max_body=10)
    assert got.body == b"x" * 10
    assert got.truncated


@pytest.mark.parametrize(
    ("data", "why"),
    [
        (b"not gzip", "gzip"),
        (gzip.compress(b"no separator"), "no WARC header"),
        (gzip.compress(b"HTTP/1.1 200 OK\r\n\r\nbody"), "not a WARC record"),
        (record(b"HTTP/1.1 200 OK\r\n\r\n", warc_type="request"), "not 'response'"),
        (record(b"no http head"), "no HTTP header"),
        (record(b"SPDY 2xx\r\n\r\nbody"), "not an HTTP status line"),
    ],
)
def test_a_record_that_is_not_a_robots_response_is_refused(data: bytes, why: str) -> None:
    with pytest.raises(WarcError, match=why):
        read_robots_record(data, max_body=1024)


# --------------------------------------------------------------------------- #
# who is never sent to an archive (Stage 7e, ADR 0019)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("host", "reason"),
    [
        ("127.0.0.1", "is an IP address"),
        ("10.1.2.3", "is an IP address"),
        ("[::1]", "is an IP address"),
        ("localhost", "is a single-label name"),
        ("intranet", "is a single-label name"),
        ("example.com", None),
        ("www.example.co.uk", None),
    ],
)
def test_ip_addresses_and_single_label_names_are_never_sent_to_an_archive(
    host: str, reason: str | None
) -> None:
    refusal = archive_refusal(Origin("https", host))
    if reason is None:
        assert refusal is None
    else:
        assert refusal is not None
        assert reason in refusal
