"""Record the Stage 7b discovery cassettes from the live services. ``live`` only.

Run deliberately, never in CI and never by default::

    uv run pytest -m live tests/live/test_record_discovery_cassettes.py

It asks crt.sh and the Common Crawl index about ``example.com`` (a reserved
documentation domain, so no real party's name is sent) through the real
``EvidenceClient`` and its allow-list, and writes what came back to
``tests/cassettes/discovery/``. Only ``content-type`` and ``retry-after`` are kept
from response headers.

Both services answer 502/504 often (both were seen on 2026-12-05 and are kept as
``crt_sh_502.json`` and ``common_crawl_504.json``). So each recording is tried a
few times, with a long pause, and only a complete successful attempt is saved:
a fresh recorder per attempt, so a failed attempt never mixes into the file.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import httpx
import pytest

from robots_intel.application.ports.sources import DiscoveryResult
from robots_intel.domain.origins.models import Origin
from robots_intel.infrastructure.discovery.client import EvidenceClient
from robots_intel.infrastructure.discovery.sources import (
    CertificateTransparencySource,
    CommonCrawlIndexSource,
)
from robots_intel.infrastructure.system import SystemClock
from tests.conftest import OPERATOR_SETTINGS
from tests.fixtures.cassettes import CASSETTES, RecordingTransport

pytestmark = pytest.mark.live

ORIGIN = Origin("https", "www.example.com")
ATTEMPTS = 4
PAUSE_SECONDS = 20.0
"""Between attempts, and between requests to one service: polite, and enough for a gateway to recover."""


def _user_agent() -> str:
    """This machine's configured identity. ``Settings()`` is only the defaults inside a test."""
    assert OPERATOR_SETTINGS is not None, "the project's settings could not be read"
    return OPERATOR_SETTINGS.retrieval.user_agent


def _client(recorder: RecordingTransport) -> EvidenceClient:
    return EvidenceClient(
        clock=SystemClock(),
        user_agent=_user_agent(),
        timeout_seconds=90.0,
        transport=recorder,
    )


async def _record(
    name: str, note: str, steps: Callable[[EvidenceClient], Awaitable[list[DiscoveryResult]]]
) -> list[DiscoveryResult]:
    last: list[DiscoveryResult] = []
    for attempt in range(1, ATTEMPTS + 1):
        recorder = RecordingTransport(httpx.AsyncHTTPTransport())
        client = _client(recorder)
        try:
            last = await steps(client)
        finally:
            await client.aclose()
        if all(result.unavailable_reason is None for result in last):
            recorder.save(CASSETTES / "discovery" / name, note=f"{note} Attempt {attempt} of {ATTEMPTS}.")
            return last
        await asyncio.sleep(PAUSE_SECONDS)
    return last


async def test_record_certificate_transparency() -> None:
    async def steps(client: EvidenceClient) -> list[DiscoveryResult]:
        return [await CertificateTransparencySource(client).discover(ORIGIN, limit=50)]

    results = await _record(
        "crt_sh_example_com.json",
        "Live crt.sh answer for %.example.com, unexpired certificates only.",
        steps,
    )
    assert all(r.unavailable_reason is None for r in results), [r.unavailable_reason for r in results]


async def test_record_common_crawl_index() -> None:
    async def steps(client: EvidenceClient) -> list[DiscoveryResult]:
        found = await CommonCrawlIndexSource(client, max_captures=50).discover(ORIGIN, limit=50)
        await asyncio.sleep(PAUSE_SECONDS)
        empty = await CommonCrawlIndexSource(client, max_captures=50).discover(
            Origin("https", "robots-intel-no-captures.example"), limit=50
        )
        return [found, empty]

    results = await _record(
        "common_crawl_example_com.json",
        "Live Common Crawl answers: the collection list, a robots.txt-only domain query for "
        "example.com, and one for a name with no captures.",
        steps,
    )
    assert all(r.unavailable_reason is None for r in results), [r.unavailable_reason for r in results]
