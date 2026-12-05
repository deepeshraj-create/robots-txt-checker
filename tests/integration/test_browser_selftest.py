"""The browser self-test runs only against its own loopback probe site (CF-23).

The capability it proves: browser diagnostics contact no external host. Two
independent witnesses say so — the route handler records every request not
addressed to the probe site (``outside_requests``), and the probe site logs
every path it served. Both are asserted.

The Chromium tests are marked ``browser`` and run with
``uv run pytest -m browser``; the rest need no browser at all.
"""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass
from typing import Any

import pytest

from robots_intel.domain.diagnostics.browser import BrowserOutcome
from robots_intel.domain.diagnostics.javascript import JsCategory
from robots_intel.domain.status import AdapterName
from robots_intel.infrastructure.retrieval.browser_selftest import (
    PAGES,
    ProbeSite,
    run_browser_selftest,
)

UA = "RobotsIntelTest/1.0 (+https://example.invalid/bot)"


async def get(site: ProbeSite, path: str) -> tuple[int, bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", site.port)
    writer.write(f"GET {path} HTTP/1.1\r\nhost: 127.0.0.1\r\n\r\n".encode())
    await writer.drain()
    raw = await reader.read()
    writer.close()
    head, _, body = raw.partition(b"\r\n\r\n")
    return int(head.split()[1]), body


async def test_cf_23_the_probe_site_binds_loopback_and_serves_only_its_pages() -> None:
    site = await ProbeSite().start()
    try:
        assert site.base.startswith("http://127.0.0.1:")
        assert (await get(site, "/probe"))[0] == 200
        assert (await get(site, "/ping")) == (200, b'{"pong":true}')
        assert (await get(site, "/favicon.ico"))[0] == 204
        assert (await get(site, "/robots.txt"))[0] == 404
        assert (await get(site, "/sitemap.xml?x=1"))[0] == 404
        assert site.served == ["/probe", "/ping", "/favicon.ico", "/robots.txt", "/sitemap.xml"]
    finally:
        await site.close()


def test_cf_23_the_self_test_takes_no_url() -> None:
    """Like the active probe: a component with no target cannot be pointed at one."""
    parameters = inspect.signature(run_browser_selftest).parameters
    assert not any("url" in name or "host" in name or "target" in name for name in parameters)


def test_cf_23_the_probe_page_reads_nothing_a_fingerprint_is_made_of() -> None:
    script = PAGES["/probe"][1]
    for property_name in (
        "webdriver",
        "userAgent",
        "platform",
        "screen.",
        "plugins",
        "hardwareConcurrency",
        "WebGL",
    ):
        assert property_name not in script


@dataclass
class UnlaunchableEngine:
    adapter: AdapterName = AdapterName.PLAYWRIGHT

    @property
    def profile(self) -> str:
        return "stub"

    async def launch(self) -> Any:
        message = "BrowserType.launch: Executable doesn't exist at /nowhere/chrome"
        raise RuntimeError(message)

    async def availability(self) -> Any:  # pragma: no cover - not called
        raise NotImplementedError

    async def aclose(self) -> None:  # pragma: no cover - not called
        return


async def test_cf_23_a_browser_that_will_not_start_is_a_configuration_issue() -> None:
    result = await run_browser_selftest(UnlaunchableEngine(), user_agent=UA)
    assert result.outcome is BrowserOutcome.BROWSER_UNAVAILABLE
    assert result.category is JsCategory.BROWSER_CONFIGURATION_ISSUE
    assert result.findings[0].code == "browser_browser_unavailable"
    assert result.served_paths == ()
    assert result.outside_requests == ()


@pytest.mark.browser
async def test_cf_23_cf_24_chromium_runs_each_probe_page_and_contacts_nothing_else() -> None:
    playwright = pytest.importorskip("playwright")
    del playwright
    from robots_intel.infrastructure.retrieval.browser import ChromiumEngine  # noqa: PLC0415

    engine = ChromiumEngine()
    try:
        result = await run_browser_selftest(engine, user_agent=UA)
    finally:
        await engine.aclose()

    if result.outcome is BrowserOutcome.BROWSER_UNAVAILABLE:
        pytest.skip(f"Chromium will not launch here: {result.findings[0].evidence}")

    categories = {name: report.category for name, report in result.pages.items()}
    assert categories == {
        "probe": JsCategory.OK,
        "probe-js-error": JsCategory.JAVASCRIPT_EXECUTION_ISSUE,
        "probe-broken-resource": JsCategory.NETWORK_RESOURCE_FAILURE,
        "javascript-disabled": JsCategory.BROWSER_CONFIGURATION_ISSUE,
    }
    assert result.category is JsCategory.OK
    assert result.browser_version

    # The two witnesses: nothing left loopback, and nothing but probe pages was served.
    assert result.outside_requests == ()
    allowed = set(PAGES) | {"/favicon.ico", "/missing.js", "/missing.png"}
    assert set(result.served_paths) <= allowed, result.served_paths
    assert "/probe" in result.served_paths
