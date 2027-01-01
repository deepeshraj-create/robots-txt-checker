"""The four retrieval methods, built directly, for tests that run each of them the same way.

Not a test module. The browser ones carry their opt-in marks, so a default run
covers http and curl_cffi and ``-m browser`` / ``-m camoufox`` cover the rest with
the same assertions.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any, Final

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.retrieval import RetrievalAdapter, RobotsFetchRequest
from robots_intel.application.ports.system import RateLimiter
from robots_intel.domain.status import AdapterName
from robots_intel.infrastructure.network.policy import RobotsOnlyPolicy
from robots_intel.infrastructure.network.ssrf import SsrfGuard
from robots_intel.infrastructure.retrieval.browser import BrowserRetrievalAdapter, ChromiumEngine
from robots_intel.infrastructure.retrieval.camoufox import CamoufoxEngine
from robots_intel.infrastructure.retrieval.curl import CurlCffiRetrievalAdapter
from robots_intel.infrastructure.retrieval.http import HttpRetrievalAdapter
from robots_intel.infrastructure.system import SystemClock
from tests.conftest import configured_camoufox_executable

TEST_UA: Final = "RobotsIntelTest/1.0 (+https://example.invalid/robots-intelligence-bot)"

CLIENTS: Final = (AdapterName.HTTP, AdapterName.CURL_CFFI)
BROWSERS: Final = (
    pytest.param(AdapterName.PLAYWRIGHT, marks=pytest.mark.browser, id="playwright"),
    pytest.param(AdapterName.CAMOUFOX, marks=pytest.mark.camoufox, id="camoufox"),
)
EVERY_RUNG: Final = (*(pytest.param(name, id=name.value) for name in CLIENTS), *BROWSERS)


def request_for(origin: str, *, timeout_seconds: float = 2.0) -> RobotsFetchRequest:
    return RobotsFetchRequest(
        resource=plan_origins([origin]).resources[0],
        user_agent=TEST_UA,
        timeout_seconds=timeout_seconds,
        max_bytes=512 * 1024,
        max_redirects=5,
        correlation_id="corr_rungs",
    )


@asynccontextmanager
async def rung(
    name: AdapterName,
    *,
    guard: Callable[[], SsrfGuard] = lambda: SsrfGuard(allow_private=True),
    limiter: RateLimiter | None = None,
) -> AsyncIterator[RetrievalAdapter]:
    """One method, closed at the end. Skips, with the reason, if its browser will not start."""
    common: dict[str, Any] = {
        "policy_factory": RobotsOnlyPolicy,
        "ssrf_factory": guard,
        "clock": SystemClock(),
        "rate_limiter": limiter,
    }
    if name is AdapterName.HTTP:
        built: RetrievalAdapter = HttpRetrievalAdapter(**common)
    elif name is AdapterName.CURL_CFFI:
        built = CurlCffiRetrievalAdapter(**common)
    else:
        camoufox = name is AdapterName.CAMOUFOX
        browser = BrowserRetrievalAdapter(
            **common,
            engine=CamoufoxEngine(executable=configured_camoufox_executable())
            if camoufox
            else ChromiumEngine(),
            any_public_host=camoufox,
        )
        health = await browser.health()
        if not health.healthy:
            await browser.aclose()
            pytest.skip(f"{name.value} will not launch on this host: {health.detail}")
        built = browser
    try:
        yield built
    finally:
        await built.aclose()
