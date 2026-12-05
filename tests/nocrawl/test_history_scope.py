"""History stays inside the scope rule (Stage 7c, ADR 0017).

An archive can hold any page of any site, so the history client is the one
place where "ask an archive" could quietly become "read a site through an
archive". These tests hold it to: only archive hosts; only requests that name
the origin's robots.txt (or the fixed collection list); a WARC read only by a
bounded byte range of a ``robotstxt`` file; and a redirect anywhere else
refused rather than followed. The transports here are constructed
(``httpx.MockTransport``), because the point is what the client *asks*.
"""

from __future__ import annotations

import json
from urllib.parse import urlsplit

import httpx
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from robots_intel.application.use_cases.collect_history import CollectHistory, HistoryOptions
from robots_intel.domain.errors import OutOfScopeUrlError
from robots_intel.domain.origins.models import Origin
from robots_intel.infrastructure.discovery.client import EvidenceClient
from robots_intel.infrastructure.history.requests import check_archive_request
from robots_intel.infrastructure.history.sources import CommonCrawlHistorySource, WaybackHistorySource
from robots_intel.infrastructure.network.policy import ARCHIVE_HOSTS
from tests.conftest import FakeClock

pytestmark = pytest.mark.nocrawl

ORIGIN = Origin("https", "example.com")
WARC_FILE = "crawl-data/CC-MAIN-2026-47/segments/1.2/robotstxt/CC-MAIN-1-2-00001.warc.gz"


def answering(seen: list[httpx.Request]) -> httpx.MockTransport:
    """Every archive answers with one 200 capture, so every step of the flow is exercised."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path == "/cdx/search/cdx":
            rows = [
                ["timestamp", "original", "statuscode", "digest", "length"],
                ["20200101000000", "https://example.com/robots.txt", "200", "A", "10"],
            ]
            return httpx.Response(200, json=rows)
        if path == "/collinfo.json":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "CC-MAIN-2026-47",
                        "cdx-api": "https://index.commoncrawl.org/CC-MAIN-2026-47-index",
                    }
                ],
            )
        if path.endswith("-index"):
            row = {
                "timestamp": "20261106154953",
                "url": "https://example.com/robots.txt",
                "status": "200",
                "digest": "B",
                "length": "100",
                "offset": "50",
                "filename": WARC_FILE,
            }
            return httpx.Response(200, text=json.dumps(row))
        if path.startswith("/web/"):
            return httpx.Response(200, content=b"User-agent: *\nDisallow:\n")
        return httpx.Response(206, content=b"not a warc record")

    return httpx.MockTransport(handler)


async def test_collecting_history_asks_only_archives_about_the_robots_txt() -> None:
    seen: list[httpx.Request] = []
    client = EvidenceClient(
        clock=FakeClock(), transport=answering(seen), check=check_archive_request, max_redirects=3
    )
    collect = CollectHistory((WaybackHistorySource(client), CommonCrawlHistorySource(client, collections=1)))
    outcome = await collect(ORIGIN, HistoryOptions(enabled=True, common_crawl=True))
    await client.aclose()

    assert len(outcome.snapshots) == 2
    hosts = {request.url.host for request in seen}
    assert hosts <= ARCHIVE_HOSTS
    assert ORIGIN.host not in hosts
    for request in seen:
        byte_range = request.headers.get("range")
        parsed = None
        if byte_range:
            first, last = byte_range.removeprefix("bytes=").split("-")
            parsed = (int(first), int(last))
        assert check_archive_request(str(request.url), parsed) is None, str(request.url)
    (warc,) = [r for r in seen if r.url.host == "data.commoncrawl.org"]
    assert warc.headers["range"] == "bytes=50-149"


async def test_an_archive_redirect_to_a_page_is_refused_not_followed() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(
            302, headers={"location": "https://web.archive.org/web/20200101000000id_/https://example.com/"}
        )

    client = EvidenceClient(
        clock=FakeClock(),
        transport=httpx.MockTransport(handler),
        check=check_archive_request,
        max_redirects=3,
    )
    answer = await client.get("https://web.archive.org/web/20200101000000id_/https://example.com/robots.txt")
    await client.aclose()
    assert len(seen) == 1
    assert answer.error is not None
    assert answer.error.startswith("redirected out of scope")


async def test_the_history_client_refuses_the_origin_itself() -> None:
    client = EvidenceClient(clock=FakeClock(), check=check_archive_request)
    for url in ("https://example.com/robots.txt", "https://example.com/", "https://example.com/sitemap.xml"):
        with pytest.raises(OutOfScopeUrlError):
            await client.get(url)
    await client.aclose()


@settings(max_examples=300, deadline=None)
@given(
    host=st.from_regex(r"[a-z]{1,12}\.(com|org|net|io)", fullmatch=True),
    path=st.from_regex(r"/[a-z0-9/._-]{0,40}", fullmatch=True),
)
def test_nothing_off_the_archive_hosts_is_ever_allowed(host: str, path: str) -> None:
    if host in ARCHIVE_HOSTS:
        return
    assert check_archive_request(f"https://{host}{path}") is not None


@settings(max_examples=300, deadline=None)
@given(path=st.from_regex(r"/[a-z0-9/._-]{0,40}", fullmatch=True))
def test_no_replay_of_anything_but_a_robots_txt_is_allowed(path: str) -> None:
    url = f"https://web.archive.org/web/20200101000000id_/https://example.com{path}"
    allowed = check_archive_request(url) is None
    assert allowed == (urlsplit(url.split("id_/", 1)[1]).path.lower() == "/robots.txt")
