"""Stage 9e: the dashboard in a real Chromium, from sign-in to a downloaded export (ADR 0024).

Marked ``browser`` (needs Playwright's Chromium) and ``nocrawl``. Run with::

    uv run pytest -m "browser and nocrawl" tests/e2e/test_dashboard_browser.py

Everything runs for real, on loopback only:

* a database migrated with Alembic;
* the app under uvicorn, with its lifespan job worker;
* the local fixture server, here serving a hostile robots.txt.

Route interception holds the browser to the page's own origin. Any other
request is aborted and fails the test.

Checked along the way:

* nothing reaches the fixture server before Start, and afterwards only
  ``/robots.txt``;
* no dialog opens, so the hostile file's ``alert`` never runs, and the console
  reports no CSP violation;
* every one of the 15 tabs opens;
* the export downloads.

It runs twice (ADR 0025):

* with JavaScript, where the vendored HTMX must do the work. The run's
  progress arrives by polling, with no reload from the test. Tabs swap in place
  and push their URL. Exports are created by an HTMX POST that carries the
  CSRF token. Every request HTMX makes is recorded and checked;
* without JavaScript, where the same steps must work as plain HTML, and no
  HTMX request may appear.

Screenshots go to a new directory per test session, ``var/screenshots/e2e-<UTC time>-<id>/``
(git-ignored), so a run never replaces an earlier run's captures. They are real captures of
this run against the loopback fixture, never mock-ups.
"""

from __future__ import annotations

import asyncio
import re
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import uvicorn
from alembic.command import upgrade
from alembic.config import Config
from pydantic import SecretStr

from robots_intel.config import (
    AnalysisSettings,
    DatabaseSettings,
    RetrievalSettings,
    ServerSettings,
    Settings,
)
from robots_intel.interfaces.api.app import create_app
from robots_intel.interfaces.dashboard.views import TABS
from tests.e2e.screenshots import ScreenshotRun
from tests.fixtures import server as fixture_module
from tests.fixtures.server import FixtureServer

pytest.importorskip("playwright", reason="the 'browser' extra is not installed")

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page, Route, async_playwright, expect

pytestmark = [pytest.mark.browser, pytest.mark.nocrawl, pytest.mark.slow]

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCREENSHOTS = ScreenshotRun(PROJECT_ROOT / "var" / "screenshots")
"""This session's own captures (``tests/e2e/screenshots.py``): a new directory, created on the
first capture, and exclusive files, so earlier captures are never overwritten."""
KEY = "k3y-for-tests-only-" + "E2eDash7Qm3Wv9Xr5Tn2Ly8B"  # pragma: allowlist secret
HOSTILE = (
    b"# Hostile on purpose: every line below must be displayed, never run.\n"
    b"User-agent: *\n"
    b"Disallow: /private/<script>alert('x')</script>\n"
    b'Allow: /"><img src=x onerror=alert(1)>\n'
    b"Disallow: /admin\n"
    b"Crawl-delay: 2\n"
    b"\n"
    b"User-agent: GPTBot\n"
    b"Disallow: /\n"
    b"\n"
    b"Sitemap: javascript:alert(document.cookie)\n"
    b"Sitemap: https://example.test/sitemap.xml\n"
    b"Clean-param: ref /articles/\n"
    b"Noindex: /tmp\n"
    b"X-Evil: <b onmouseover=alert(4)>hi</b>\n"
    b"Disalow /typo-without-colon\n"
)
SHOWN_TABS = frozenset({"overview", "groups", "bots", "raw", "retrieval", "warnings"})


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


class LiveApp:
    """The app under uvicorn on a loopback port, in a thread, with its lifespan (and worker)."""

    def __init__(self, settings: Settings) -> None:
        self.port = _free_port()
        config = uvicorn.Config(
            create_app(settings=settings),
            host="127.0.0.1",
            port=self.port,
            log_level="warning",
            lifespan="on",
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, name="e2e-uvicorn", daemon=True)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self) -> LiveApp:
        self.thread.start()
        deadline = time.monotonic() + 20
        while not self.server.started:
            if time.monotonic() > deadline or not self.thread.is_alive():
                msg = "uvicorn did not start"
                raise RuntimeError(msg)
            time.sleep(0.05)
        return self

    def __exit__(self, *_exc: object) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=40)


@pytest.fixture
def live_app(tmp_path: Path, fixture_server: FixtureServer) -> Iterator[LiveApp]:
    del fixture_server  # started first, so it is serving before the app's worker exists
    db = tmp_path / "e2e.db"
    alembic = Config(str(PROJECT_ROOT / "alembic.ini"))
    alembic.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    alembic.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{db.as_posix()}")
    upgrade(alembic, "head")
    settings = Settings(
        environment="ci",
        database=DatabaseSettings(url=f"sqlite+aiosqlite:///{db.as_posix()}"),
        retrieval=RetrievalSettings(allow_private_addresses=True, requests_per_second_per_host=10.0),
        server=ServerSettings(api_key=SecretStr(KEY), run_worker=True),
        analysis=AnalysisSettings(export_dir=str(tmp_path / "exports")),
    )
    with LiveApp(settings) as app:
        yield app


@dataclass
class Watch:
    """What the browser did that it must not: leave the origin, open a dialog, break the CSP."""

    base: str
    blocked: list[str] = field(default_factory=list)
    dialogs: list[str] = field(default_factory=list)
    csp_errors: list[str] = field(default_factory=list)
    htmx: list[tuple[str, str]] = field(default_factory=list)
    """(method, path) of every request HTMX made, known by its ``HX-Request`` header."""

    async def only_this_origin(self, route: Route) -> None:
        request = route.request
        if request.url.startswith(self.base + "/"):
            if request.headers.get("hx-request") == "true":
                self.htmx.append((request.method, request.url.removeprefix(self.base)))
            await route.continue_()
        else:
            self.blocked.append(route.request.url)
            await route.abort()

    def console(self, text: str) -> None:
        if "Content Security Policy" in text or "integrity" in text:
            self.csp_errors.append(text)

    def htmx_paths(self, method: str, part: str) -> list[str]:
        return [path for m, path in self.htmx if m == method and part in path]


SHOTS = {"on": True}
"""Screenshots are taken in the JavaScript run only, so the two runs never overwrite each other."""


async def shot(page: Page, name: str) -> None:
    if SHOTS["on"]:
        data = await page.screenshot(full_page=True)
        await asyncio.to_thread(SCREENSHOTS.save, name, data)


async def sign_in(page: Page, base: str) -> None:
    await page.goto(f"{base}/dashboard")
    assert page.url.endswith("/dashboard/login")
    await page.fill("#api_key", "wrong")
    await page.click("main button[type=submit]")
    assert await page.locator(".problem").inner_text() == "That key is not valid."
    await page.fill("#api_key", KEY)
    await page.click("main button[type=submit]")
    await page.wait_for_url(f"{base}/dashboard")
    await shot(page, "01-overview")


async def review_and_start(page: Page, base: str, fixture_server: FixtureServer) -> str:
    await page.click("header nav a:has-text('New analysis')")
    await page.fill("#urls", f"{fixture_server.origin}\nnot a url\n{fixture_server.origin}")
    await shot(page, "02-new-analysis")
    await page.click("button:has-text('Review')")
    await page.wait_for_selector("#start-run")
    await shot(page, "03-review")
    assert "Nothing has been requested yet" in await page.content()
    assert fixture_server.log.paths == (), "reviewing sends nothing"
    await page.click("#start-run")
    await page.wait_for_url(f"{base}/dashboard/runs/*")
    return page.url


async def run_closes_by_itself(page: Page, run_url: str) -> None:
    """Wait for the finished results without reloading from the test.

    With HTMX the progress block polls, and its last poll reloads the page once.
    Without JavaScript the ``<noscript>`` meta refresh reloads it every 5 s.
    """
    await page.wait_for_selector("#results a[href^='/dashboard/origins/']", timeout=60_000)
    assert page.url == run_url, "the run page stays where it is"
    state = await page.locator("#progress .state").inner_text()
    assert state not in {"pending", "running"}


async def tab_is_selected(page: Page, key: str, label: str) -> None:
    """M1: the address bar, the panel, the tab bar and the title all name the same tab."""
    await page.wait_for_url(f"**/dashboard/origins/*?tab={key}")
    await page.wait_for_selector(f"#tab-panel[data-tab='{key}']")
    assert label in await page.locator("#tab-panel h2").inner_text()
    await expect(page.locator("nav.tabs")).to_have_count(1)
    current = page.locator("nav.tabs a[aria-current='page']")
    await expect(current).to_have_count(1)
    await expect(current).to_have_attribute("href", re.compile(rf"\?tab={re.escape(key)}$"))
    await expect(page.locator("nav.tabs a.current")).to_have_count(1)
    await expect(page.locator("nav.tabs a.current")).to_have_attribute("aria-current", "page")
    await expect(page).to_have_title(re.compile(rf" · {re.escape(label)} · robots-intel$"))


async def every_tab(page: Page) -> None:
    await page.select_option("select[name=policy_status]", "rules_apply")
    await page.click("button:has-text('Filter')")
    await page.wait_for_selector("#results")
    await page.click("#results a[href^='/dashboard/origins/']")
    await page.wait_for_selector("#tab-panel")
    for index, (key, label) in enumerate(TABS, start=1):
        await page.click(f"nav.tabs a[href$='tab={key}']")
        await tab_is_selected(page, key, label)
        if key in SHOWN_TABS:
            await shot(page, f"05-tab-{index:02d}-{key}")
    await page.go_back()
    await tab_is_selected(page, *TABS[-2])  # Back returns to the previous tab
    await page.go_forward()
    await tab_is_selected(page, *TABS[-1])  # and Forward to the last one
    await page.click("nav.tabs a[href$='tab=raw']")
    raw = await page.locator("#raw-lines").inner_text()
    assert "<script>alert('x')</script>" in raw, "the hostile line is shown as text"
    assert await page.locator("#raw-lines tr.line-unknown").count() >= 1


async def session_expires_on_a_tab(page: Page, base: str) -> None:
    """M2: with the session gone, a tab click lands on the login page as a whole page.

    With HTMX, the server answers the XHR with ``HX-Redirect``. Without JavaScript, the link
    is an ordinary navigation and gets the 303. Either way, no login form appears inside the
    old page. The test then signs in again and goes on.
    """
    await page.context.clear_cookies(name="ri_session")
    await page.click("nav.tabs a[href$='tab=overview']")
    await page.wait_for_url(f"{base}/dashboard/login")
    await expect(page.locator("#tab-panel")).to_have_count(0)
    await expect(page.locator("nav.tabs")).to_have_count(0)
    await expect(page.locator("form #api_key")).to_have_count(1)
    await page.fill("#api_key", KEY)
    await page.click("main button[type=submit]")
    await page.wait_for_url(f"{base}/dashboard")


EXPORT_CHECKS: dict[str, tuple[str, bytes]] = {
    "json": (".json", b"{"),
    "csv": (".zip", b"PK"),
    "xlsx": (".xlsx", b"PK"),
    "txt": (".txt", b""),
}
"""Each format's file suffix and leading bytes; ``csv`` is a ZIP of tables (ADR 0023)."""


async def export_and_download(page: Page, run_url: str, into: Path) -> None:
    for number, (report_format, (suffix, magic)) in enumerate(EXPORT_CHECKS.items(), start=1):
        await page.goto(f"{run_url}/exports")
        await page.select_option("#report_format", report_format)
        await page.click("button:has-text('Create export')")
        rows = page.locator("#exports tbody tr")  # newest first
        await expect(rows).to_have_count(number)
        async with page.expect_download() as waiting:
            await rows.first.locator("a:has-text('Download')").click()
        download = await waiting.value
        saved = into / download.suggested_filename
        await download.save_as(str(saved))
        assert saved.suffix == suffix, report_format
        content = await asyncio.to_thread(saved.read_bytes)
        assert content.startswith(magic), report_format
        assert content, report_format
    await shot(page, "06-exports")


async def system_and_sign_out(page: Page, base: str) -> None:
    await page.goto(f"{base}/dashboard/system")
    await page.wait_for_selector("#adapters")
    await shot(page, "07-system-health")
    await page.click("button:has-text('Sign out')")
    await page.wait_for_url(f"{base}/dashboard/login")
    await page.goto(f"{base}/dashboard")
    assert page.url.endswith("/dashboard/login"), "signed out means signed out"


def check_htmx(watch: Watch, run_url: str, *, javascript: bool) -> None:
    """With JavaScript, HTMX did each job; without it, HTMX made no request at all."""
    if not javascript:
        assert watch.htmx == [], f"HTMX ran with JavaScript off: {watch.htmx}"
        return
    run_path = run_url.removeprefix(watch.base)
    assert watch.htmx_paths("GET", f"{run_path}/progress"), "the progress block polled"
    tabs = {path.rsplit("/", 1)[-1] for path in watch.htmx_paths("GET", "/tab/")}
    assert tabs == {key for key, _ in TABS}, "every tab was swapped in by HTMX"
    posts = watch.htmx_paths("POST", f"{run_path}/exports")
    assert len(posts) == len(EXPORT_CHECKS), "each export was created by an HTMX POST"
    assert {m for m, _ in watch.htmx} == {"GET", "POST"}


@pytest.mark.parametrize("javascript", [True, False], ids=["htmx", "no-javascript"])
async def test_the_dashboard_workflow_in_chromium(
    live_app: LiveApp,
    fixture_server: FixtureServer,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    javascript: bool,
) -> None:
    monkeypatch.setitem(fixture_module.ROBOTS_BODIES, "/robots.txt", HOSTILE)
    monkeypatch.setitem(SHOTS, "on", javascript)
    base = live_app.base
    watch = Watch(base)

    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.launch()
        except PlaywrightError as error:  # pragma: no cover - depends on the host
            pytest.skip(f"Chromium is not installed for Playwright: {error}")
        context = await browser.new_context(
            accept_downloads=True, viewport={"width": 1366, "height": 900}, java_script_enabled=javascript
        )
        await context.route("**/*", watch.only_this_origin)
        page = await context.new_page()
        page.on("dialog", lambda d: watch.dialogs.append(d.message))
        page.on("console", lambda m: watch.console(m.text))

        await sign_in(page, base)
        run_url = await review_and_start(page, base, fixture_server)
        await run_closes_by_itself(page, run_url)
        await shot(page, "04-run-results")
        assert set(fixture_server.log.paths) == {"/robots.txt"}, "only robots.txt was requested"
        await every_tab(page)
        await session_expires_on_a_tab(page, base)
        await export_and_download(page, run_url, tmp_path)
        await system_and_sign_out(page, base)

        await context.close()
        await browser.close()

    assert watch.dialogs == [], f"script from robots.txt ran: {watch.dialogs}"
    assert watch.csp_errors == [], f"CSP or integrity errors: {watch.csp_errors}"
    assert watch.blocked == [], f"the browser tried to leave the dashboard: {watch.blocked}"
    assert set(fixture_server.log.paths) == {"/robots.txt"}, "after everything, still only robots.txt"
    check_htmx(watch, run_url, javascript=javascript)
