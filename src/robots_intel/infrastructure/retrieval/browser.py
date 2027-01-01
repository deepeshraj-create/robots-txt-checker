"""The Playwright rung: a real browser, with every request on a leash.

Why a browser at all, for one text file? Because some protections answer
Python's TLS and HTTP/2 fingerprint with a challenge and answer Chromium's with
the file. The browser is here for its network stack, which is the part a plain
client cannot borrow.

The uncomfortable part of using a browser is that a browser fetches things, and
one measurement decided this adapter's whole shape. With the obvious
implementation — ``page.goto`` and ``route.continue_()`` — Chromium followed a
302 from ``/robots.txt`` to ``/`` **without calling the route handler at all**,
and the bait homepage was served. ``continue_()`` hands the request to the
network stack, and the stack follows redirects internally; interception never
sees the hop. A scope guarantee that depends on the handler being called would
have been false, and the only reason it was caught is that the fixture server
logs what it served.

So the handler does the hops itself:

* ``context.route("**/*")`` is installed on the context **before** any page
  exists, so no request can escape through a gap;
* the one document request is answered by ``route.fetch(max_redirects=0)``,
  once per hop, in a loop this adapter drives. Every hop goes through
  ``check_redirect`` and the SSRF guard *before* its request is made, and a
  refused hop is never requested;
* the final response is handed to the renderer with ``route.fulfill``, and
  every request the rendered page then makes — favicon, stylesheet, script,
  image, beacon, a challenge platform's own URLs — is ``abort()``ed and
  recorded in ``aborted_requests``.

Rendering happens *after* the evidence is captured and changes none of it. It
is there to enumerate what the page would have fetched, which on a challenge
page is a better description of what happened than any status code. A
challenge is classified from the bytes and stops there; nothing is resubmitted,
and every request its scripts attempt is aborted.

Three honest limitations, all in ``docs/LIMITATIONS.md``:

**No DNS pin.** The other two rungs pin the connection to an address the guard
approved. Chromium resolves names itself and Playwright exposes no per-request
pin, so for this rung the guard's approval is pre-flight only: a name that
answers differently between the approval and the connection is not caught.

**No TLS evidence.** ``route.fetch`` returns status, headers and body;
Playwright exposes no security details for it, so ``tls`` is ``None`` here
rather than invented.

**No streaming cap.** The body arrives whole, so the 512 KiB cap bounds what is
stored and parsed, not what was transferred.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol, runtime_checkable
from urllib.parse import urljoin

from robots_intel.application.ports.retrieval import (
    AdapterAvailability,
    AdapterExecution,
    AdapterHealth,
    RetrievalPolicy,
    RobotsFetchRequest,
)
from robots_intel.application.ports.system import Clock, RateLimiter
from robots_intel.domain.diagnostics.browser import (
    BrowserOutcome,
    classify_browser_failure,
    host_allowed,
)
from robots_intel.domain.errors import (
    AdapterLaunchError,
    AdapterSkippedError,
    AdapterUnavailableError,
    BrowserCrashedError,
    ConfigurationError,
    HostNotAllowedError,
    HostResolutionError,
    OutOfScopeUrlError,
    SsrfBlockedError,
    TooManyRedirectsError,
)
from robots_intel.domain.robots.validation import classify_content
from robots_intel.domain.status import AdapterName, RetrievalStatus
from robots_intel.infrastructure.network.ssrf import SsrfGuard
from robots_intel.infrastructure.observability.logging import get_logger
from robots_intel.infrastructure.retrieval.addressing import (
    approve_host,
    approved_addresses,
    host_and_port,
)
from robots_intel.infrastructure.retrieval.evidence import (
    REDIRECT_STATUSES,
    ExecutionBuilder,
    classify_outcome,
    confirmed_challenge,
    detect_challenge,
    digest_body,
    error_text,
    needs_whole_body,
    redact_header_pairs,
    retry_after_seconds,
)

if TYPE_CHECKING:
    from playwright.async_api import (
        APIResponse,
        Browser,
        BrowserContext,
        Page,
        Playwright,
        Route,
    )

__all__ = [
    "ADAPTER_VERSION",
    "LAUNCH_ARGS",
    "BrowserEngine",
    "BrowserRetrievalAdapter",
    "ChromiumEngine",
    "capture_diagnostics",
    "close_browser",
    "honest_request_headers",
    "playwright_availability",
]

_logger = get_logger(__name__)

ADAPTER_VERSION: Final = "1.2.0"
"""1.1.0: every hop is sent with our User-Agent forced in (open issue 35). 1.2.0: an answer whose
body was interrupted keeps its status and headers, and no error outlives its own attempt (ADR 0036)."""
_IMPORT_HINT: Final = (
    "install the 'browser' extra and the browser: uv sync --extra browser; uv run playwright install chromium"
)

LAUNCH_ARGS: Final[tuple[str, ...]] = (
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-domain-reliability",
    "--disable-sync",
    "--no-first-run",
    "--no-default-browser-check",
)
"""Chromium's own background traffic, turned off.

Scope enforcement, not fingerprinting: component updates, domain-reliability
beacons and sync each talk to servers of their own, outside any page's context
and therefore outside ``context.route``. Nothing here changes how the browser
presents itself — the profile stays Chromium's default (ADR 0003).
"""

DIAGNOSTIC_STEP_SECONDS: Final = 5.0
"""The most any one diagnostic step (screenshot, title, text length) may take. A diagnostic that
hangs must never hold the attempt, its browser slot or its context open (ADR 0034)."""


NAVIGATION_GRACE_SECONDS: Final = 5.0
"""How much longer than the request the navigation around it may take (ADR 0036).

The request ends at ``timeout_seconds`` and is the evidence. The navigation only carries it, so its
clock must never run out first: when the two were equal they raced, and the loser's error was
reported to whichever site was fetched next."""


async def playwright_availability(
    adapter: AdapterName = AdapterName.PLAYWRIGHT,
    *,
    browser: str = "chromium",
    driver: Playwright | None = None,
) -> AdapterAvailability:
    """Is Playwright importable, and is the browser binary on disk?

    No browser launch and no network. The two failures are reported separately
    because they have different fixes: a missing library needs the extra, a
    missing binary needs ``playwright install``.
    """
    try:
        import playwright  # noqa: PLC0415 - optional dependency
    except ImportError as error:
        return AdapterAvailability(
            adapter=adapter,
            installed=False,
            reason=f"playwright is not importable: {error}",
            install_hint=_IMPORT_HINT,
        )
    del playwright

    path = await _executable_path(browser, driver)
    return AdapterAvailability(
        adapter=adapter,
        installed=True,
        version=_package_version(),
        browser_present=path is not None,
        browser_path=path,
        reason=None if path else f"the {browser} binary is not installed",
        install_hint=None if path else _IMPORT_HINT,
    )


def _package_version() -> str | None:
    from importlib.metadata import PackageNotFoundError, version  # noqa: PLC0415 - one path only

    try:
        return version("playwright")
    except PackageNotFoundError:  # pragma: no cover - a checkout without metadata
        return None


async def _executable_path(browser: str, driver: Playwright | None) -> str | None:
    """Where the browser binary would be, asked of Playwright itself.

    ``executable_path`` needs a running driver to read, so one is started when
    the caller has none. The driver is a node process, not a browser, and
    starting it touches nothing on the network. Playwright answers for a
    browser that was never installed as readily as for one that was, which is
    why the answer is only believed once the path is seen to exist.

    Asking Playwright beats computing the path from ``browsers.json`` and
    ``PLAYWRIGHT_BROWSERS_PATH``: that would be a second implementation of
    Playwright's own resolution, and reading that variable here would put an
    environment read outside ``config.py``. The sync driver would be simpler
    still, and it refuses to start inside a running event loop — which this
    always is.
    """
    from pathlib import Path  # noqa: PLC0415 - one path only

    if driver is not None:
        reused = getattr(driver, browser).executable_path
        return str(reused) if reused and Path(reused).exists() else None  # noqa: ASYNC240 - one stat on a local path, not worth a thread

    from playwright.async_api import async_playwright  # noqa: PLC0415 - optional dependency

    try:
        started = await async_playwright().start()
    except Exception:
        return None
    try:
        path = getattr(started, browser).executable_path
    finally:
        await started.stop()
    return str(path) if path and Path(path).exists() else None  # noqa: ASYNC240 - one stat on a local path, not worth a thread


@runtime_checkable
class BrowserEngine(Protocol):
    """Which browser, and how it is launched. Everything else is shared.

    Two engines exist — Chromium through Playwright, and Camoufox — and they
    differ only in the launch and in what "installed" means. The leash, the hop
    loop, the classification and the evidence are the same code for both,
    because the scope guarantee has to be: a second copy of the route handler
    is a second chance to get it wrong.
    """

    adapter: AdapterName

    @property
    def profile(self) -> str:
        """The fixed profile, recorded in every execution (ADR 0003)."""
        ...

    async def availability(self) -> AdapterAvailability: ...

    async def launch(self) -> Browser: ...

    async def aclose(self) -> None: ...


async def close_browser(browser: Browser | None, driver: Playwright | None) -> list[str]:
    """Close a browser, then stop its Playwright driver, whatever state they are in.

    At shutdown the driver process can already be gone: Ctrl-C reaches the
    driver as well as the server, and ``Browser.close`` then raises
    ``Connection closed while reading from the driver``. Raising here turned an
    ordinary stop into "Application shutdown failed", and skipped every
    adapter and the database after this one. Each step's failure is returned
    as text for the caller to report; neither step is skipped because the
    other failed. Nothing about retrieval depends on this: it runs only when
    the engine is being thrown away.
    """
    problems: list[str] = []
    if browser is not None:
        try:
            await browser.close()
        except Exception as error:
            problems.append(f"browser.close: {type(error).__name__}: {error}")
    if driver is not None:
        try:
            await driver.stop()
        except Exception as error:
            problems.append(f"driver.stop: {type(error).__name__}: {error}")
    return problems


@dataclass(slots=True)
class ChromiumEngine:
    """Playwright's own Chromium, headless, with its default profile."""

    headless: bool = True
    """``retrieval.browser_headless``; recorded in the profile (ADR 0034)."""
    browser_name: str = "chromium"
    """Fixed. Only Chromium is installed on this host (docs/LIMITATIONS.md)."""

    adapter: AdapterName = AdapterName.PLAYWRIGHT
    launch_timeout_seconds: float = 30.0
    """``retrieval.browser_launch_timeout_seconds``: Playwright's own bound on starting."""

    _driver: Playwright | None = field(default=None, init=False, repr=False)
    _browser: Browser | None = field(default=None, init=False, repr=False)

    @property
    def profile(self) -> str:
        mode = "headless" if self.headless else "headed"
        return f"playwright-{self.browser_name}-{mode}"

    def launch_options(self) -> dict[str, object]:
        """The launch options, as a value a test can read: mode, background traffic off, a bound."""
        return {
            "headless": self.headless,
            "args": list(LAUNCH_ARGS),
            "timeout": self.launch_timeout_seconds * 1000,
        }

    @property
    def description(self) -> str:
        return self.browser_name

    async def availability(self) -> AdapterAvailability:
        """Reuses this engine's driver when it has one, so no second node process."""
        return await playwright_availability(
            self.adapter,
            browser=self.browser_name,
            driver=self._driver,
        )

    async def launch(self) -> Browser:
        """One browser per engine, reused until it disconnects.

        A launch is expensive and a context is not, and the context is what
        holds cookies and storage — so a fresh context per attempt is both the
        cheap choice and the one that makes cookie reuse impossible.
        """
        if self._browser is not None and self._browser.is_connected():
            return self._browser
        if self._driver is None:
            from playwright.async_api import async_playwright  # noqa: PLC0415 - optional dependency

            self._driver = await async_playwright().start()
        try:
            self._browser = await getattr(self._driver, self.browser_name).launch(**self.launch_options())
        except BaseException:
            # A failed launch leaves no node driver behind for the next attempt to inherit.
            await self.aclose()
            raise
        return self._browser

    async def aclose(self) -> None:
        browser, driver = self._browser, self._driver
        self._browser = None
        self._driver = None
        for problem in await close_browser(browser, driver):
            _logger.warning("browser_close_failed", adapter=self.adapter.value, detail=problem)


@dataclass(slots=True)
class BrowserRetrievalAdapter:
    """One robots.txt per call, through a browser, with everything else aborted."""

    policy_factory: Callable[[], RetrievalPolicy]
    ssrf_factory: Callable[[], SsrfGuard]
    clock: Clock
    rate_limiter: RateLimiter | None = None
    engine: BrowserEngine = field(default_factory=ChromiumEngine)
    allowed_hosts: frozenset[str] | None = None
    """The operator's browser allow-list (CF-28). ``None`` means no list: any host.

    Loopback is always allowed (``host_allowed``). Camoufox may not run without
    a list by accident, because it is the rung that presents a generated
    identity (CF-29, ADR 0013): an empty list confines it to loopback, and no
    list at all is accepted only together with ``any_public_host``.
    """
    any_public_host: bool = False
    """``retrieval.camoufox_public_hosts``: the operator's word that Camoufox needs no list
    (ADR 0036). It lifts the restriction by *name* only. The SSRF guard still refuses every
    private, loopback, link-local and metadata address, and ``_Leash._check_peer`` checks the
    address actually reached."""
    browser_slots: asyncio.Semaphore | None = None
    """Shared by every browser rung: at most ``retrieval.browser_concurrency`` browser
    fetches at once across the process (Stage 9a, ADR 0021). ``None``: unbounded,
    which is only safe when one caller fetches at a time, as the synchronous run does."""
    launch_retry_seconds: float = 300.0
    """``retrieval.browser_launch_retry_seconds``: after a launch fails, how long every later
    attempt reports the same failure instead of starting the browser again. A broken install
    (Camoufox's ``spawn UNKNOWN`` inside an MSIX app) otherwise costs a launch per origin. ``0``
    retries every time (ADR 0034)."""
    diagnostics_dir: Path | None = None
    """``retrieval.browser_diagnostics_dir``: when set, each answered attempt writes a viewport
    screenshot and a JSON summary of the rendered target there. Off by default (ADR 0034)."""
    monotonic: Callable[[], float] = time.monotonic

    name: AdapterName = field(init=False)
    _launch_failure: tuple[float, str] | None = field(default=None, init=False, repr=False)
    """Taken from the engine, not passed in.

    A field rather than a property because the ``RetrievalAdapter`` port
    declares it as a settable attribute, and one adapter class standing in for
    two rungs must still answer that port honestly.
    """

    def __post_init__(self) -> None:
        self.name = self.engine.adapter
        if self.name is AdapterName.CAMOUFOX and self.allowed_hosts is None and not self.any_public_host:
            msg = (
                "the Camoufox rung needs an explicit host allow-list, or any_public_host; pass an "
                "empty list to confine it to loopback (CF-29, ADR 0036)"
            )
            raise ConfigurationError(msg)

    @property
    def profile(self) -> str:
        return self.engine.profile

    async def availability(self) -> AdapterAvailability:
        return await self.engine.availability()

    async def health(self, base_url: str | None = None) -> AdapterHealth:
        """Launch the browser, and fetch from a fixture server if one is given.

        Launching is the only honest test of a browser install, and it is the
        failure that matters: Camoufox is installed on this host and will not
        start, which ``availability()`` alone reports as fine.
        """
        started = time.perf_counter()
        try:
            browser = await self.engine.launch()
        except Exception as error:
            detail = f"{type(error).__name__}: {error}"
            return self._health(started, healthy=False, detail=self._with_hint(detail))

        detail = f"{self.profile} {browser.version} launched"
        if base_url is None:
            return self._health(started, healthy=True, detail=detail)

        context = await browser.new_context()
        try:
            page = await context.new_page()
            response = await page.goto(f"{base_url.rstrip('/')}/robots.txt", timeout=10_000)
            status = response.status if response is not None else None
            healthy = status == 200  # noqa: PLR2004 - the one status health means
        finally:
            await context.close()
        return self._health(started, healthy=healthy, detail=f"{detail}; HTTP {status}")

    def _health(self, started: float, *, healthy: bool, detail: str) -> AdapterHealth:
        return AdapterHealth(
            adapter=self.name,
            healthy=healthy,
            checked_at=self.clock.now(),
            latency_ms=(time.perf_counter() - started) * 1000,
            detail=detail,
        )

    async def fetch(self, request: RobotsFetchRequest) -> AdapterExecution:
        if self.browser_slots is None:
            return await self._fetch(request)
        # Waited for before the attempt starts, so waiting is not timed as fetching.
        async with self.browser_slots:
            return await self._fetch(request)

    async def _fetch(self, request: RobotsFetchRequest) -> AdapterExecution:
        policy = self.policy_factory()
        guard = self.ssrf_factory()
        builder = ExecutionBuilder(
            adapter=self.name,
            adapter_version=ADAPTER_VERSION,
            profile=self.profile,
            requested_url=request.resource.url,
            started_at=self.clock.now(),
            started=time.perf_counter(),
            user_agent=request.user_agent,
        )
        try:
            return await self._attempt(request, policy, guard, builder)
        except (AdapterUnavailableError, AdapterSkippedError):
            # Out past the broad handler below: the ladder has to see this as a
            # skipped rung, not as an attempt with a status.
            raise
        except OutOfScopeUrlError as error:
            return self._refused(builder, RetrievalStatus.BLOCKED_BY_POLICY, error, guard)
        except TooManyRedirectsError as error:
            return self._refused(builder, RetrievalStatus.TOO_MANY_REDIRECTS, error, guard)
        except HostResolutionError as error:
            return self._refused(builder, RetrievalStatus.DNS_FAILURE, error, guard)
        except SsrfBlockedError as error:
            return self._refused(builder, RetrievalStatus.BLOCKED_BY_POLICY, error, guard)
        except Exception as error:
            # Playwright reports every transport failure as one ``Error`` with a
            # Chromium ``net::`` code in the message. Importing the concrete type
            # at module scope would break a minimal install, and the
            # classification is what the evidence needs either way.
            text = error_text(error)
            if classify_browser_failure(f"{type(error).__name__}: {text}") is BrowserOutcome.BROWSER_CRASHED:
                # A dead browser is not a connection failure at the origin, and
                # reporting it as one would escalate on our own fault (CF-27).
                raise BrowserCrashedError(
                    str(self.name),
                    reason=f"the browser crashed mid-attempt; the origin may have received the request "
                    f"({type(error).__name__}: {text[:160]})",
                ) from error
            return self._refused(builder, _status_for_error(error), error, guard)

    async def aclose(self) -> None:
        await self.engine.aclose()

    # -- one attempt ------------------------------------------------------- #

    async def _attempt(
        self,
        request: RobotsFetchRequest,
        policy: RetrievalPolicy,
        guard: SsrfGuard,
        builder: ExecutionBuilder,
    ) -> AdapterExecution:
        policy.check_target(request.resource.url)
        host, port = host_and_port(request.resource.url)
        if not host_allowed(host, port, self.allowed_hosts):
            # Before the guard, the limiter and the launch: nothing is resolved,
            # waited for or started for a host the operator did not approve.
            raise HostNotAllowedError(
                str(self.name),
                reason=self._not_allowed(host),
            )
        self._refuse_recent_launch_failure()
        builder.note_addresses(approve_host(guard, host, port))
        if self.rate_limiter is not None:
            await self.rate_limiter.acquire(host)

        try:
            browser = await self.engine.launch()
        except Exception as error:
            # A browser that will not start is an unusable *adapter*, not a
            # failed retrieval: the origin was never contacted, and recording
            # this as a transport failure would claim a network event that did
            # not happen. Camoufox on this host is exactly that case, and the
            # first version of this adapter reported it as
            # ``connection_failure`` — a sentence the fixture server's empty
            # request log contradicted.
            detail = self._with_hint(f"{type(error).__name__}: {error}")
            self._launch_failure = (self.monotonic(), detail)
            raise AdapterLaunchError(str(self.name), reason=detail) from error
        self._launch_failure = None
        context = await self._new_context(browser, request)
        leash = _Leash(
            policy=policy,
            guard=guard,
            builder=builder,
            rate_limiter=self.rate_limiter,
            allowed_hosts=self.allowed_hosts,
            target=request.resource.url,
            max_redirects=request.max_redirects,
            timeout_ms=request.timeout_seconds * 1000,
            user_agent=request.user_agent,
        )
        try:
            # Installed on the context before any page exists: a route added after a
            # page could miss that page's first requests.
            await context.route("**/*", leash.handle)
            page = await context.new_page()
            try:
                await page.goto(
                    request.resource.url,
                    wait_until="load",
                    timeout=(request.timeout_seconds + NAVIGATION_GRACE_SECONDS) * 1000,
                )
            except Exception as error:
                # What aborted the route is the real reason, so it wins; abort()
                # is all a route handler can do with one.
                if leash.refusal is not None:
                    raise leash.refusal from error
                # A body the renderer will not render becomes a download, and a
                # download aborts the navigation. The evidence is already in
                # hand by then, so the navigation's fate does not matter.
                if leash.captured is None:
                    raise
            if leash.captured is None:  # pragma: no cover - goto would have raised
                msg = "the browser never requested the target document"
                raise RuntimeError(msg)
            execution = self._finish(leash.captured, request, builder, guard, host)
            if self.diagnostics_dir is not None:
                await capture_diagnostics(
                    page,
                    self.diagnostics_dir,
                    stem=f"{self.name.value}-{self.clock.now():%Y%m%dT%H%M%S%fZ}-{secrets.token_hex(3)}",
                    summary={
                        "adapter": self.name.value,
                        "profile": self.profile,
                        "user_agent": request.user_agent,
                        "requested_url": request.resource.url,
                        "final_url": execution.final_url,
                        "status": execution.status.value,
                        "http_status": execution.http_status,
                        "raw_bytes": execution.body.length if execution.body is not None else None,
                        "correlation_id": request.correlation_id,
                    },
                )
            return execution
        finally:
            await self._close_context(context)

    def _finish(
        self,
        captured: _Captured,
        request: RobotsFetchRequest,
        builder: ExecutionBuilder,
        guard: SsrfGuard,
        host: str,
    ) -> AdapterExecution:
        headers = redact_header_pairs(captured.header_pairs)
        body = digest_body(
            captured.content[: request.max_bytes],
            truncated=captured.interrupted is not None or len(captured.content) > request.max_bytes,
            declared_length=len(captured.content),
        )
        lowered = {name.lower(): value for name, value in captured.header_pairs}
        classification = classify_content(body.content, lowered.get("content-type"))
        challenge = detect_challenge(headers, body.content)
        transport = captured.interrupted
        status = classify_outcome(
            captured.status,
            classification,
            body,
            challenge=challenge,
            confirmed=confirmed_challenge(headers),
            redirected=bool(builder.hops),
        )
        if transport is not None and needs_whole_body(status, captured.status, classification):
            return builder.refused(
                self.clock.now(),
                _status_for_error(transport),
                transport,
                addresses=approved_addresses(guard),
                http_status=captured.status,
                headers=headers,
                final_url=captured.url,
                ttfb_ms=captured.ttfb_ms,
            )
        if status is RetrievalStatus.RATE_LIMITED and self.rate_limiter is not None:
            retry_after = retry_after_seconds(lowered.get("retry-after"), now=self.clock.now())
            if retry_after is not None:
                self.rate_limiter.note_retry_after(host, retry_after)

        return builder.completed(
            finished_at=self.clock.now(),
            final_url=captured.url,
            status=status,
            http_status=captured.status,
            headers=headers,
            body=body,
            classification=classification,
            tls=None,
            ttfb_ms=captured.ttfb_ms,
            challenge_detail=challenge,
            addresses=approved_addresses(guard),
            interrupted=transport,
        )

    # -- the pieces -------------------------------------------------------- #

    def _not_allowed(self, host: str) -> str:
        if self.allowed_hosts:
            return f"{host} is not on retrieval.browser_allowed_hosts; nothing was requested"
        return (
            f"{host} is not on retrieval.browser_allowed_hosts, which is empty, and "
            "retrieval.camoufox_public_hosts is off; nothing was requested"
        )

    async def _close_context(self, context: BrowserContext) -> None:
        """Close one attempt's context. A failure to close never replaces the attempt's result."""
        try:
            await context.close()
        except Exception as error:
            _logger.warning(
                "browser_context_close_failed",
                adapter=self.name.value,
                detail=f"{type(error).__name__}: {error_text(error)}"[:300],
            )

    def _refuse_recent_launch_failure(self) -> None:
        """Report a recent launch failure again instead of starting the browser again."""
        if self._launch_failure is None or self.launch_retry_seconds <= 0:
            return
        failed_at, detail = self._launch_failure
        waited = self.monotonic() - failed_at
        if waited >= self.launch_retry_seconds:
            return
        raise AdapterLaunchError(
            str(self.name),
            reason=(
                f"the launch failed {waited:.0f} s ago and is not retried until "
                f"{self.launch_retry_seconds:.0f} s have passed: {detail}"
            ),
        )

    def _with_hint(self, detail: str) -> str:
        hint_for = getattr(self.engine, "launch_hint", None)
        hint = hint_for(detail) if callable(hint_for) else None
        return f"{detail}. Hint: {hint}" if hint else detail

    async def _new_context(self, browser: Browser, request: RobotsFetchRequest) -> BrowserContext:
        """A fresh context: our User-Agent, no stored state, no cookie to reuse.

        ``storage_state`` is left unset, so there is nothing to replay. The
        User-Agent is ours for the reason it is everywhere else: a server that
        wants to refuse this bot by name must be able to see who is asking.

        Setting it here is **not** what puts it on the wire. Camoufox applies the
        context's User-Agent to ``navigator.userAgent`` but builds the request
        with its generated identity's header, and ``route.fetch()`` would reuse
        that (measured 2026-12-06, open issue 35). The leash therefore sends the
        headers itself, with ours forced in: :func:`honest_request_headers`.
        """
        headers = {}
        if request.accept_language:
            headers["accept-language"] = request.accept_language
        return await browser.new_context(
            user_agent=request.user_agent,
            extra_http_headers=headers,
            service_workers="block",
            accept_downloads=False,
        )

    def _refused(
        self,
        builder: ExecutionBuilder,
        status: RetrievalStatus,
        error: Exception,
        guard: SsrfGuard,
    ) -> AdapterExecution:
        return builder.refused(
            self.clock.now(),
            status,
            error,
            addresses=approved_addresses(guard),
        )


async def capture_diagnostics(
    page: Page, directory: Path, *, stem: str, summary: Mapping[str, object]
) -> Path | None:
    """A viewport screenshot and a rendered summary of the target document, for a person to read.

    Taken after the evidence is final, from the page already loaded, so it requests nothing: every
    route still goes through the leash, which aborts anything that is not the target. Each step is
    bounded by ``DIAGNOSTIC_STEP_SECONDS`` and any failure is logged and swallowed — a diagnostic
    never changes a status. Files are created exclusively (``x`` mode) under a fresh random name,
    so nothing is ever overwritten. Returns the JSON path, or ``None`` when nothing was written.
    """
    step = DIAGNOSTIC_STEP_SECONDS
    try:
        png = await asyncio.wait_for(page.screenshot(full_page=False, timeout=step * 1000), step)
        title = await asyncio.wait_for(page.title(), step)
        chars = await asyncio.wait_for(
            page.evaluate("() => document.body ? document.body.innerText.length : 0"), step
        )
        record = {
            **summary,
            "rendered_title": title[:200],
            "rendered_text_chars": int(chars),
            "screenshot": f"{stem}.png",
            "screenshot_bytes": len(png),
        }
        target = await asyncio.to_thread(_write_diagnostics, directory, stem, png, record)
    except Exception as error:
        _logger.warning("browser_diagnostics_failed", detail=f"{type(error).__name__}: {error}"[:300])
        return None
    _logger.info("browser_diagnostics_saved", path=str(target), screenshot_bytes=len(png))
    return target


def _write_diagnostics(directory: Path, stem: str, png: bytes, record: Mapping[str, object]) -> Path:
    """Create both files exclusively: an existing name is an error, never an overwrite."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / f"{stem}.png").open("xb") as handle:
        handle.write(png)
    target = directory / f"{stem}.json"
    with target.open("x", encoding="utf-8") as handle:
        json.dump(dict(record), handle, indent=1)
    return target


def honest_request_headers(browser_headers: Mapping[str, str], user_agent: str) -> dict[str, str]:
    """The headers the leash sends: the browser's, with **our** User-Agent and no other.

    Every hop is sent with these, so the browser's own idea of its identity never
    reaches the wire, whatever engine built the request (open issue 35: Camoufox
    puts its generated Firefox User-Agent on the request even when the context
    sets ours). Any spelling of ``user-agent`` the browser supplied is dropped
    rather than overwritten, so there cannot be two. An empty User-Agent is
    refused: sending none would let a server see the client library's default.
    """
    if not user_agent or not user_agent.strip():
        msg = "no User-Agent to send: a browser rung never sends the browser's own identity"
        raise ConfigurationError(msg)
    headers = {name: value for name, value in browser_headers.items() if name.lower() != "user-agent"}
    headers["user-agent"] = user_agent
    return headers


# --------------------------------------------------------------------------- #
# the leash
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class _Captured:
    """The evidence, taken from the network before anything was rendered."""

    url: str
    status: int
    header_pairs: tuple[tuple[str, str], ...]
    content: bytes
    ttfb_ms: float
    interrupted: Exception | None = None
    """What cut the body short. ``content`` is then empty: Playwright hands over all of it or none."""


_ANSWER_LINE: Final = re.compile(r"^\s*- \u2190 (\d{3})\b")
_HEADER_LINE: Final = re.compile(r"^\s*- ([^\s:]+): ?(.*)$")


def answer_in_call_log(error: BaseException) -> tuple[int, tuple[tuple[str, str], ...]] | None:
    """The status and headers that had arrived when ``route.fetch`` failed, or ``None``.

    ``route.fetch`` buffers the whole body, so a body that is dropped or stalls costs the whole
    response: an exception is all that comes back. Its call log is the one place Playwright still
    says what had arrived (``- <- 403 Forbidden``, then one line per header), and without it a 403
    would be read as a connection failure and escalated past. Header values cannot hold a newline,
    so a server cannot write a line of its own here. ``None`` when no answer line is there: nothing
    arrived. ``tests/integration/test_interrupted_answers.py`` fails if Playwright changes the format.
    """
    lines = str(error).partition("\nCall log:")[2].splitlines()
    for index, line in enumerate(lines):
        answer = _ANSWER_LINE.match(line)
        if answer is None:
            continue
        found = (_HEADER_LINE.match(rest) for rest in lines[index + 1 :])
        return int(answer[1]), tuple((header[1], header[2]) for header in found if header is not None)
    return None


@dataclass(frozen=True, slots=True)
class _Answer:
    """What one hop's request brought back."""

    status: int
    pairs: tuple[tuple[str, str], ...]
    response: APIResponse | None
    """``None`` when the body was interrupted, and ``interrupted`` says by what."""
    interrupted: Exception | None = None


@dataclass
class _Leash:
    """The route handler, and the state one navigation needs to decide.

    No ``slots=True``, unlike everything else here: Playwright caches the
    wrapper it builds for a bound handler as an attribute on the handler's own
    instance (``_impl_to_api_mapping.wrap_handler``), so a slotted handler
    fails with ``AttributeError`` on the first intercepted request.

    ``refusal`` is how an exception gets out, a guard's or the request's own. A
    route handler must not raise: Playwright keeps what it raises and throws it
    from the next call made on the same connection, which with one browser for
    many sites is the **next site's** attempt (ADR 0036). So nothing leaves
    ``handle``: it aborts the route and leaves the reason here, on an object
    that belongs to this one attempt, for ``_attempt`` to re-raise.
    """

    policy: RetrievalPolicy
    guard: SsrfGuard
    builder: ExecutionBuilder
    rate_limiter: RateLimiter | None
    allowed_hosts: frozenset[str] | None
    target: str
    max_redirects: int
    timeout_ms: float
    user_agent: str
    captured: _Captured | None = None
    refusal: Exception | None = None

    def __post_init__(self) -> None:
        # Fail closed before the route is installed: with no User-Agent of ours
        # the browser's own would be the one on the wire.
        honest_request_headers({}, self.user_agent)

    async def handle(self, route: Route) -> None:
        """Serve one intercepted request. Never raises: see ``refusal``."""
        target = route.request.url == self.target and self.captured is None
        try:
            if target:
                await self._serve(route)
            else:
                # The page's own idea: a favicon, a stylesheet, a beacon, a
                # challenge script. The policy is asked anyway, so its refusal log
                # names it too, and then it is aborted.
                self.policy.allows_subresource(route.request.url)
                self.builder.note_aborted(route.request.url)
                await route.abort()
        except Exception as error:
            if target and self.captured is None:
                self.refusal = error
            # Already aborted, already fulfilled, or the page is gone: each means
            # there is nothing left to answer.
            with contextlib.suppress(Exception):
                await route.abort()

    async def _serve(self, route: Route) -> None:
        response = await self._retrieve(route)
        if response is None:
            # Nothing to render. The evidence is in hand, as it is for a download.
            await route.abort()
            return
        # Handed to the renderer only so the page can be asked what else it
        # wants. The evidence above is already final.
        await route.fulfill(response=response)

    async def _retrieve(self, route: Route) -> APIResponse | None:
        """The hop loop, one request at a time, each approved before it is made.

        ``max_redirects=0`` is the whole point: the browser's own redirect
        following does not call this handler, so letting it follow would mean
        requests nobody checked.
        """
        current = self.target
        deadline = time.perf_counter() + self.timeout_ms / 1000
        for hop in range(self.max_redirects + 1):
            started = time.perf_counter()
            answer = await self._request(route, current, timeout_ms=(deadline - started) * 1000)
            lowered = {name.lower(): value for name, value in answer.pairs}
            location = lowered.get("location")
            elapsed_ms = (time.perf_counter() - started) * 1000

            if answer.status in REDIRECT_STATUSES and location:
                current = await self._approve_hop(
                    hop=hop,
                    current=current,
                    location=location,
                    status=answer.status,
                    pairs=answer.pairs,
                    elapsed_ms=elapsed_ms,
                )
                continue

            self.captured = _Captured(
                url=current,
                status=answer.status,
                header_pairs=answer.pairs,
                content=await answer.response.body() if answer.response is not None else b"",
                ttfb_ms=elapsed_ms,
                interrupted=answer.interrupted,
            )
            return answer.response

        raise TooManyRedirectsError(current, self.max_redirects + 1, self.max_redirects)

    async def _request(self, route: Route, url: str, *, timeout_ms: float) -> _Answer:
        """One request. An answer whose body never finished arriving is still an answer."""
        try:
            response = await route.fetch(
                url=url,
                headers=honest_request_headers(route.request.headers, self.user_agent),
                max_redirects=0,
                # Playwright reads 0 as "no limit", so a spent deadline still asks for 1 ms.
                timeout=max(1, round(timeout_ms)),
            )
        except Exception as error:
            arrived = answer_in_call_log(error)
            if arrived is None:
                raise
            status, pairs = arrived
            return _Answer(status=status, pairs=pairs, response=None, interrupted=error)
        await self._check_peer(response)
        pairs = tuple((entry["name"], entry["value"]) for entry in response.headers_array)
        return _Answer(status=response.status, pairs=pairs, response=response)

    async def _check_peer(self, response: APIResponse) -> None:
        """The address the request really reached must pass the guard too (ADR 0036).

        A browser rung cannot be pinned: Playwright resolves the name again, after the guard
        approved it, and a name that now answers with a private address would be reached (DNS
        rebinding). This judges the address actually connected to, by the same rules, and a
        refused one's answer is discarded unread. It is not required to be one of the approved
        addresses, because a CDN may well answer the second lookup with another public one.

        Playwright reports no address for the first request to an IP literal; there is no name to
        rebind then, and the literal itself was checked.
        """
        peer = await response.server_addr()
        if peer is not None:
            self.builder.note_addresses(self.guard.check_literal(peer["ipAddress"]))

    async def _approve_hop(
        self,
        *,
        hop: int,
        current: str,
        location: str,
        status: int,
        pairs: tuple[tuple[str, str], ...],
        elapsed_ms: float,
    ) -> str:
        """Check one hop, record it, and return the URL to request next."""
        target = urljoin(current, location)
        self.policy.check_redirect(current, target, hop + 1)
        host, port = host_and_port(target)
        if not host_allowed(host, port, self.allowed_hosts):
            # A redirect may not carry the browser off the approved hosts.
            raise OutOfScopeUrlError(target, reason="the redirect leaves the operator's browser allow-list")
        pinned = approve_host(self.guard, host, port)
        if self.rate_limiter is not None:
            await self.rate_limiter.acquire(host)
        self.builder.add_hop(
            index=hop,
            url=current,
            status=status,
            location=location,
            headers=redact_header_pairs(pairs),
            resolved_ip=pinned[0] if pinned else None,
            elapsed_ms=elapsed_ms,
        )
        self.builder.note_addresses(pinned)
        return target


# --------------------------------------------------------------------------- #


def _status_for_error(error: Exception) -> RetrievalStatus:
    """Which failure was it? Read from Chromium's ``net::`` code.

    The codes are stable and specific, which is more than can be said for the
    exception type: Playwright raises one ``Error`` for all of them. Anything
    unrecognised is ``CONNECTION_FAILURE``, because inventing a more specific
    diagnosis than the evidence supports is the worse failure.
    """
    message = error_text(error)
    lowered = message.lower()
    if "timeout" in lowered or "timed out" in lowered:
        return RetrievalStatus.TIMEOUT
    if "ERR_NAME_NOT_RESOLVED" in message or "ERR_NAME_RESOLUTION_FAILED" in message:
        return RetrievalStatus.DNS_FAILURE
    if "ERR_CERT" in message or "ERR_SSL" in message or "certificate" in lowered:
        # ``route.fetch`` reports a bad certificate in Node's words, not Chromium's.
        return RetrievalStatus.TLS_FAILURE
    return RetrievalStatus.CONNECTION_FAILURE
