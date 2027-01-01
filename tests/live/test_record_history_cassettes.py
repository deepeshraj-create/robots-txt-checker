"""Record the Stage 7c history cassettes from the live archives. ``live`` only.

Run deliberately, never in CI and never by default::

    uv run pytest -m live tests/live/test_record_history_cassettes.py

It asks the Wayback Machine and Common Crawl about two robots.txt URLs through
the real ``EvidenceClient`` and the archive allow-list, lists the captures,
fetches each kept capture raw, and writes what came back to
``tests/cassettes/history/``. Only ``content-type``, ``retry-after``,
``location`` and ``content-range`` are kept from response headers.

* ``example.com`` is a reserved documentation domain. The Wayback Machine holds
  200 captures of its robots.txt from 2004-2005; Common Crawl's recent crawls
  hold only 404s, which makes it the "no snapshots" case.
* ``www.iana.org`` (IANA administers the reserved example domains) is the
  Common Crawl case with a real 200 robots.txt, so that reading a WARC record
  is proven against a real one. Only its public robots.txt is asked about.

Both archives answer 502/504 often, so each recording is tried a few times with
a long pause, and only a complete successful attempt is saved.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import httpx
import pytest

from robots_intel.application.ports.sources import HistorySource, SnapshotResult
from robots_intel.domain.origins.models import Origin
from robots_intel.infrastructure.discovery.client import EvidenceClient
from robots_intel.infrastructure.history.requests import check_archive_request
from robots_intel.infrastructure.history.sources import CommonCrawlHistorySource, WaybackHistorySource
from robots_intel.infrastructure.system import SystemClock
from tests.conftest import OPERATOR_SETTINGS
from tests.fixtures.cassettes import CASSETTES, RecordingTransport

pytestmark = pytest.mark.live

ATTEMPTS = 4
PAUSE_SECONDS = 20.0
LIMIT = 3


def _user_agent() -> str:
    """This machine's configured identity. ``Settings()`` is only the defaults inside a test."""
    assert OPERATOR_SETTINGS is not None, "the project's settings could not be read"
    return OPERATOR_SETTINGS.retrieval.user_agent


def _client(recorder: RecordingTransport) -> EvidenceClient:
    return EvidenceClient(
        clock=SystemClock(),
        user_agent=_user_agent(),
        timeout_seconds=120.0,
        transport=recorder,
        check=check_archive_request,
        max_redirects=3,
    )


Steps = Callable[[EvidenceClient], Awaitable[tuple[SnapshotResult, list[str | None]]]]


async def _record(name: str, note: str, steps: Steps) -> tuple[SnapshotResult, list[str | None]]:
    last: tuple[SnapshotResult, list[str | None]] | None = None
    for attempt in range(1, ATTEMPTS + 1):
        recorder = RecordingTransport(httpx.AsyncHTTPTransport())
        client = _client(recorder)
        try:
            last = await steps(client)
        finally:
            await client.aclose()
        listed, errors = last
        # A capture the archive will not replay as itself is a real answer, kept in the
        # cassette; an attempt is saved once the listing answered and some fetch succeeded.
        if listed.unavailable_reason is None and (not errors or any(error is None for error in errors)):
            recorder.save(CASSETTES / "history" / name, note=f"{note} Attempt {attempt} of {ATTEMPTS}.")
            return last
        await asyncio.sleep(PAUSE_SECONDS)
    assert last is not None
    return last


def _list_and_fetch(source_of: Callable[[EvidenceClient], HistorySource], origin: Origin) -> Steps:
    async def steps(client: EvidenceClient) -> tuple[SnapshotResult, list[str | None]]:
        source = source_of(client)
        listed = await source.list_snapshots(origin, limit=LIMIT)
        errors = [(await source.fetch_snapshot(ref)).error for ref in listed.snapshots]
        return listed, errors

    return steps


async def test_record_wayback() -> None:
    listed, errors = await _record(
        "wayback_example_com.json",
        f"Live Wayback CDX listing for example.com/robots.txt (200 captures, collapsed by digest), "
        f"then the raw id_ replay of the {LIMIT} kept captures, redirects included.",
        _list_and_fetch(WaybackHistorySource, Origin("https", "example.com")),
    )
    assert listed.unavailable_reason is None, listed.unavailable_reason
    assert listed.snapshots
    assert None in errors


async def test_record_common_crawl_with_captures() -> None:
    listed, errors = await _record(
        "common_crawl_iana_org.json",
        "Live Common Crawl answers: the collection list, the newest index for "
        "www.iana.org/robots.txt, then one WARC record by byte range for each kept capture.",
        _list_and_fetch(
            lambda c: CommonCrawlHistorySource(c, collections=1), Origin("https", "www.iana.org")
        ),
    )
    assert listed.unavailable_reason is None, listed.unavailable_reason
    assert listed.snapshots
    assert None in errors


async def test_record_common_crawl_without_200_captures() -> None:
    listed, _ = await _record(
        "common_crawl_example_com.json",
        "Live Common Crawl answers for example.com/robots.txt: the two newest indexes hold only "
        "404 captures, so no snapshot is kept.",
        _list_and_fetch(lambda c: CommonCrawlHistorySource(c, collections=2), Origin("https", "example.com")),
    )
    assert listed.unavailable_reason is None, listed.unavailable_reason
