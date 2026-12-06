"""The browser self-test: can this browser run ordinary JavaScript? (CF-23, CF-24)

``docs/AUDIT.md`` CF-23. The legacy ``diagnostics/browser.js`` answered "is
the browser rung healthy?" by loading pages it served itself on 127.0.0.1, and
never an origin. This keeps that rule and makes it structural:

* there is **no URL parameter**. The probe site is started here, bound to
  127.0.0.1 on a port the OS picks, and every page visited is one of its four.
  Like the active probe, a component with no target cannot be pointed at one;
* every request the browser makes goes through ``context.route``; anything not
  addressed to the probe site is aborted and recorded in ``outside_requests``,
  which a test asserts is empty;
* the probe site logs every path it served, so the same test can assert it
  served nothing but its own pages.

What it learns is about *our* browser — whether page scripts run, promises
resolve, same-origin ``fetch`` works, storage and cookies are available — and
it is classified by ``domain.diagnostics.javascript.analyse_capabilities``. It
is never used to tune how the browser presents itself: the probe page does not
read the automation flag, the screen, the fonts or anything else a fingerprint
is made of.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from robots_intel.domain.diagnostics.browser import (
    BrowserOutcome,
    BrowserVisit,
    browser_findings,
    classify_browser_failure,
)
from robots_intel.domain.diagnostics.javascript import (
    CapabilityProbe,
    JsCapabilityReport,
    JsCategory,
    ProbeVisit,
    analyse_capabilities,
)

if TYPE_CHECKING:
    from playwright.async_api import Browser, ConsoleMessage, Request, Response, Route

    from robots_intel.domain.diagnostics.models import Finding
    from robots_intel.infrastructure.retrieval.browser import BrowserEngine

__all__ = ["PAGES", "BrowserSelfTest", "ProbeSite", "run_browser_selftest"]

LOOPBACK: Final = "127.0.0.1"

_PROBE_SCRIPT: Final = """
<script>
window.__probe = { js: true };
document.addEventListener('DOMContentLoaded', () => { window.__probe.domReady = true; });
(async () => {
  const p = window.__probe;
  const check = async (name, test) => {
    try { p[name] = await test(); } catch (e) { p[name] = false; p[name + 'Error'] = String(e); }
  };
  await check('promise', () => new Promise((r) => setTimeout(() => r(true), 10)));
  await check('fetch', async () => (await (await fetch('/ping')).json()).pong === true);
  for (const [name, store] of [['localStorage', 'localStorage'], ['sessionStorage', 'sessionStorage']]) {
    await check(name, () => {
      window[store].setItem('k', 'v');
      const ok = window[store].getItem('k') === 'v';
      window[store].removeItem('k');
      return ok;
    });
  }
  await check('cookies', () => {
    document.cookie = 'probe=1; path=/; SameSite=Lax';
    return navigator.cookieEnabled && document.cookie.includes('probe=1');
  });
  document.documentElement.setAttribute('data-probe', JSON.stringify(p));
})();
</script>"""
"""The page's own record, published as an attribute so any script world can read it."""

PAGES: Final[dict[str, tuple[str, str]]] = {
    "/probe": (
        "text/html; charset=utf-8",
        "<!doctype html><html><head><title>Capability probe</title></head>"
        f"<body><p>probe</p>{_PROBE_SCRIPT}</body></html>",
    ),
    "/probe-js-error": (
        "text/html; charset=utf-8",
        "<!doctype html><html><head><title>JS error page</title></head><body>"
        f"{_PROBE_SCRIPT}<script>undefinedFunctionCall();</script></body></html>",
    ),
    "/probe-broken-resource": (
        "text/html; charset=utf-8",
        "<!doctype html><html><head><title>Broken resource page</title>"
        '<script src="/missing.js"></script></head><body>'
        f'<img src="/missing.png" alt="">{_PROBE_SCRIPT}</body></html>',
    ),
    "/ping": ("application/json", '{"pong":true}'),
}
"""Everything the probe site serves. Anything else is a 404, except the favicon."""

_NO_CONTENT: Final = frozenset({"/favicon.ico"})
"""Browsers ask for it unprompted; a 404 would surface as a console error."""


@dataclass(slots=True)
class ProbeSite:
    """A tiny HTTP/1.1 server on 127.0.0.1, serving ``PAGES`` and logging every path."""

    served: list[str] = field(default_factory=list)
    _server: asyncio.Server | None = field(default=None, repr=False)
    port: int = 0

    @property
    def base(self) -> str:
        return f"http://{LOOPBACK}:{self.port}"

    async def start(self) -> ProbeSite:
        self._server = await asyncio.start_server(self._handle, host=LOOPBACK, port=0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._server.wait_closed(), timeout=2)
            self._server = None

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request_line = await asyncio.wait_for(reader.readline(), timeout=5)
            while (await asyncio.wait_for(reader.readline(), timeout=5)) not in (b"\r\n", b"\n", b""):
                pass
            parts = request_line.decode("latin-1").split()
            path = parts[1].split("?", 1)[0] if len(parts) >= 2 else "/"  # noqa: PLR2004 - method and target
            self.served.append(path)
            if path in _NO_CONTENT:
                status, content_type, body = "204 No Content", "text/plain", b""
            elif path in PAGES:
                content_type, text = PAGES[path]
                status, body = "200 OK", text.encode("utf-8")
            else:
                status, content_type, body = "404 Not Found", "text/plain", b"not found"
            head = (
                f"HTTP/1.1 {status}\r\ncontent-type: {content_type}\r\n"
                f"content-length: {len(body)}\r\ncache-control: no-store\r\nconnection: close\r\n\r\n"
            )
            writer.write(head.encode("latin-1") + body)
            await writer.drain()
        except (TimeoutError, ConnectionError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()


@dataclass(frozen=True, slots=True)
class BrowserSelfTest:
    """What the self-test found. ``outside_requests`` must always be empty."""

    adapter: str
    outcome: BrowserOutcome
    category: JsCategory
    pages: dict[str, JsCapabilityReport]
    findings: tuple[Finding, ...]
    browser_version: str | None = None
    served_paths: tuple[str, ...] = ()
    outside_requests: tuple[str, ...] = ()


@dataclass
class _Recorder:
    """Per-visit evidence, collected from page events.

    No ``slots=True``: Playwright caches the wrapper for a bound handler as an
    attribute on the handler's own instance, as ``_Leash`` documents.
    """

    base: str
    console_errors: list[str] = field(default_factory=list)
    uncaught_errors: list[str] = field(default_factory=list)
    failed_resources: list[str] = field(default_factory=list)
    outside: list[str] = field(default_factory=list)

    async def route(self, route: Route) -> None:
        url = route.request.url
        if url == self.base or url.startswith(self.base + "/"):
            await route.continue_()
            return
        self.outside.append(url)
        await route.abort()

    def console(self, message: ConsoleMessage) -> None:
        if message.type == "error":
            self.console_errors.append(message.text[:200])

    def page_error(self, error: Exception) -> None:
        self.uncaught_errors.append(str(error)[:200])

    def request_failed(self, request: Request) -> None:
        self.failed_resources.append(f"{_path(request.url, self.base)} ({request.failure or 'failed'})")

    def response(self, response: Response) -> None:
        if response.status >= 400:  # noqa: PLR2004 - any error status is a failed resource
            self.failed_resources.append(f"{_path(response.url, self.base)} ({response.status})")


def _path(url: str, base: str) -> str:
    return url.removeprefix(base) or "/"


async def _visit(
    browser: Browser,
    site: ProbeSite,
    page_path: str,
    *,
    user_agent: str,
    timeout_seconds: float,
    javascript: bool = True,
) -> tuple[ProbeVisit, tuple[str, ...]]:
    recorder = _Recorder(base=site.base)
    context = await browser.new_context(
        user_agent=user_agent,
        java_script_enabled=javascript,
        service_workers="block",
        accept_downloads=False,
    )
    try:
        # Before any page exists, so no request can escape through a gap.
        await context.route("**/*", recorder.route)
        page = await context.new_page()
        page.on("console", recorder.console)
        page.on("pageerror", recorder.page_error)
        page.on("requestfailed", recorder.request_failed)
        page.on("response", recorder.response)
        try:
            await page.goto(f"{site.base}{page_path}", wait_until="load", timeout=timeout_seconds * 1000)
        except Exception as error:
            outcome = classify_browser_failure(f"{type(error).__name__}: {error}")
            return ProbeVisit(page=page_path, outcome=outcome, error=str(error)[:200]), tuple(
                recorder.outside
            )

        raw: str | None = None
        with contextlib.suppress(Exception):
            # With scripts off the attribute never appears; a short wait says so.
            await page.wait_for_selector(
                "html[data-probe]",
                state="attached",
                timeout=2000 if not javascript else timeout_seconds * 1000,
            )
        with contextlib.suppress(Exception):
            raw = await page.get_attribute("html", "data-probe")
        data: object = None
        if raw:
            with contextlib.suppress(ValueError):
                data = json.loads(raw)
        probe = CapabilityProbe.from_mapping(data if isinstance(data, dict) else None)
        return (
            ProbeVisit(
                page=page_path,
                outcome=BrowserOutcome.OK,
                probe=probe,
                console_errors=tuple(recorder.console_errors),
                uncaught_errors=tuple(recorder.uncaught_errors),
                failed_resources=tuple(recorder.failed_resources),
            ),
            tuple(recorder.outside),
        )
    finally:
        with contextlib.suppress(Exception):
            await context.close()


SELFTEST_PAGES: Final = ("/probe", "/probe-js-error", "/probe-broken-resource")


async def run_browser_selftest(
    engine: BrowserEngine,
    *,
    user_agent: str,
    timeout_seconds: float = 10.0,
    include_javascript_disabled: bool = True,
) -> BrowserSelfTest:
    """Launch the engine's browser and run the probe pages on a fresh loopback site.

    The overall ``category`` is the main ``/probe`` page's. The other pages are
    deliberately broken and are reported under their own names: they prove the
    classifier can see each failure, not that the browser has one.
    """
    site = await ProbeSite().start()
    adapter = str(engine.adapter)
    try:
        try:
            browser = await engine.launch()
        except Exception as error:
            message = f"{type(error).__name__}: {error}"
            visit = ProbeVisit(page="/probe", outcome=BrowserOutcome.BROWSER_UNAVAILABLE, error=message[:200])
            report = analyse_capabilities(visit)
            findings = browser_findings(
                BrowserVisit(adapter=adapter, outcome=BrowserOutcome.BROWSER_UNAVAILABLE, error=message)
            )
            return BrowserSelfTest(
                adapter=adapter,
                outcome=BrowserOutcome.BROWSER_UNAVAILABLE,
                category=report.category,
                pages={"probe": report},
                findings=findings + report.findings,
                served_paths=tuple(site.served),
            )

        pages: dict[str, JsCapabilityReport] = {}
        outside: list[str] = []
        main: ProbeVisit | None = None
        for path in SELFTEST_PAGES:
            visit, escaped = await _visit(
                browser, site, path, user_agent=user_agent, timeout_seconds=timeout_seconds
            )
            outside.extend(escaped)
            pages[path.lstrip("/")] = analyse_capabilities(visit)
            main = main or visit
        if include_javascript_disabled:
            visit, escaped = await _visit(
                browser,
                site,
                "/probe",
                user_agent=user_agent,
                timeout_seconds=timeout_seconds,
                javascript=False,
            )
            outside.extend(escaped)
            pages["javascript-disabled"] = analyse_capabilities(visit)

        if main is None:  # pragma: no cover - SELFTEST_PAGES is not empty
            msg = "the self-test visited no page"
            raise RuntimeError(msg)
        findings = browser_findings(
            BrowserVisit(
                adapter=adapter, outcome=main.outcome, browser_version=browser.version, error=main.error
            )
        )
        return BrowserSelfTest(
            adapter=adapter,
            outcome=main.outcome,
            category=pages["probe"].category,
            pages=pages,
            findings=findings + pages["probe"].findings,
            browser_version=browser.version,
            served_paths=tuple(site.served),
            outside_requests=tuple(outside),
        )
    finally:
        await site.close()
