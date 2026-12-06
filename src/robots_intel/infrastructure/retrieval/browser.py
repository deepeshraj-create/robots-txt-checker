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
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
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
from robots_intel.infrastructure.retrieval.addressing import (
    approve_host,
    approved_addresses,
    host_and_port,
)
from robots_intel.infrastructure.retrieval.evidence import (
    REDIRECT_STATUSES,
    ExecutionBuilder,
    classify_outcome,
    detect_challenge,
    digest_body,
    redact_header_pairs,
    retry_after_seconds,
)

if TYPE_CHECKING:
    from playwright.async_api import (
        APIResponse,
        Browser,
        BrowserContext,
        Playwright,
        Route,
    )

__all__ = [
    "ADAPTER_VERSION",
    "LAUNCH_ARGS",
    "BrowserEngine",
    "BrowserRetrievalAdapter",
    "ChromiumEngine",
    "honest_request_headers",
    "playwright_availability",
]

ADAPTER_VERSION: Final = "1.1.0"
"""1.1.0: every hop is sent with our User-Agent forced in (open issue 35)."""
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


@dataclass(slots=True)
class ChromiumEngine:
    """Playwright's own Chromium, headless, with its default profile."""

    headless: bool = True
    browser_name: str = "chromium"
    """Fixed. Only Chromium is installed on this host (docs/LIMITATIONS.md)."""

    adapter: AdapterName = AdapterName.PLAYWRIGHT

    _driver: Playwright | None = field(default=None, init=False, repr=False)
    _browser: Browser | None = field(default=None, init=False, repr=False)

    @property
    def profile(self) -> str:
        mode = "headless" if self.headless else "headed"
        return f"playwright-{self.browser_name}-{mode}"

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
        self._browser = await getattr(self._driver, self.browser_name).launch(
            headless=self.headless,
            args=list(LAUNCH_ARGS),
        )
        return self._browser

    async def aclose(self) -> None:
        if self._browser is not None:
            await self._browser.close()
            self._browser = None
        if self._driver is not None:
            await self._driver.stop()
            self._driver = None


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
    a list — an empty one confines it to loopback — because it is the rung that
    presents a generated identity (CF-29, ADR 0013).
    """
    browser_slots: asyncio.Semaphore | None = None
    """Shared by every browser rung: at most ``retrieval.browser_concurrency`` browser
    fetches at once across the process (Stage 9a, ADR 0021). ``None``: unbounded,
    which is only safe when one caller fetches at a time, as the synchronous run does."""

    name: AdapterName = field(init=False)
    """Taken from the engine, not passed in.

    A field rather than a property because the ``RetrievalAdapter`` port
    declares it as a settable attribute, and one adapter class standing in for
    two rungs must still answer that port honestly.
    """

    def __post_init__(self) -> None:
        self.name = self.engine.adapter
        if self.name is AdapterName.CAMOUFOX and self.allowed_hosts is None:
            msg = (
                "the Camoufox rung needs an explicit host allow-list; pass an empty one "
                "to confine it to loopback (CF-29)"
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
            return self._health(started, healthy=False, detail=f"{type(error).__name__}: {error}")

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
            if classify_browser_failure(f"{type(error).__name__}: {error}") is BrowserOutcome.BROWSER_CRASHED:
                # A dead browser is not a connection failure at the origin, and
                # reporting it as one would escalate on our own fault (CF-27).
                raise BrowserCrashedError(
                    str(self.name),
                    reason=f"the browser crashed mid-attempt; the origin may have received the request "
                    f"({type(error).__name__}: {str(error)[:160]})",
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
                reason=f"{host} is not on retrieval.browser_allowed_hosts; nothing was requested",
            )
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
            raise AdapterUnavailableError(
                str(self.name), reason=f"{type(error).__name__}: {error}"
            ) from error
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
        # Installed on the context before any page exists: a route added after a
        # page could miss that page's first requests.
        await context.route("**/*", leash.handle)

        try:
            page = await context.new_page()
            try:
                await page.goto(
                    request.resource.url,
                    wait_until="load",
                    timeout=request.timeout_seconds * 1000,
                )
            except Exception as error:
                # The refusal that aborted the route is the real reason, so it
                # wins; abort() is all a route handler can do with one.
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
            return self._finish(leash.captured, request, builder, guard, host)
        finally:
            await context.close()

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
            truncated=len(captured.content) > request.max_bytes,
            declared_length=len(captured.content),
        )
        lowered = {name.lower(): value for name, value in captured.header_pairs}
        classification = classify_content(body.content, lowered.get("content-type"))
        challenge = detect_challenge(headers, body.content)
        status = classify_outcome(
            captured.status,
            classification,
            body,
            challenge=challenge,
            redirected=bool(builder.hops),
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
        )

    # -- the pieces -------------------------------------------------------- #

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


@dataclass
class _Leash:
    """The route handler, and the state one navigation needs to decide.

    No ``slots=True``, unlike everything else here: Playwright caches the
    wrapper it builds for a bound handler as an attribute on the handler's own
    instance (``_impl_to_api_mapping.wrap_handler``), so a slotted handler
    fails with ``AttributeError`` on the first intercepted request.

    ``refusal`` is how a guard's exception gets out. Playwright swallows
    whatever a route handler raises, so the handler aborts the route and leaves
    the reason here for ``_attempt`` to re-raise.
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
        url = route.request.url
        if url != self.target or self.captured is not None:
            # The page's own idea: a favicon, a stylesheet, a beacon, a
            # challenge script. The policy is asked anyway, so its refusal log
            # names it too, and then it is aborted.
            self.policy.allows_subresource(url)
            self.builder.note_aborted(url)
            await route.abort()
            return

        try:
            response = await self._retrieve(route)
        except (
            HostResolutionError,
            OutOfScopeUrlError,
            SsrfBlockedError,
            TooManyRedirectsError,
        ) as error:
            self.refusal = error
            await route.abort()
            return

        # Handed to the renderer only so the page can be asked what else it
        # wants. The evidence above is already final.
        await route.fulfill(response=response)

    async def _retrieve(self, route: Route) -> APIResponse:
        """The hop loop, one request at a time, each approved before it is made.

        ``max_redirects=0`` is the whole point: the browser's own redirect
        following does not call this handler, so letting it follow would mean
        requests nobody checked.
        """
        current = self.target
        for hop in range(self.max_redirects + 1):
            started = time.perf_counter()
            response = await route.fetch(
                url=current,
                headers=honest_request_headers(route.request.headers, self.user_agent),
                max_redirects=0,
                timeout=self.timeout_ms,
            )
            pairs = tuple((entry["name"], entry["value"]) for entry in response.headers_array)
            lowered = {name.lower(): value for name, value in pairs}
            location = lowered.get("location")
            elapsed_ms = (time.perf_counter() - started) * 1000

            if response.status in REDIRECT_STATUSES and location:
                current = await self._approve_hop(
                    hop=hop,
                    current=current,
                    location=location,
                    status=response.status,
                    pairs=pairs,
                    elapsed_ms=elapsed_ms,
                )
                continue

            self.captured = _Captured(
                url=current,
                status=response.status,
                header_pairs=pairs,
                content=await response.body(),
                ttfb_ms=elapsed_ms,
            )
            return response

        raise TooManyRedirectsError(current, self.max_redirects + 1, self.max_redirects)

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
    message = str(error)
    lowered = message.lower()
    if "timeout" in lowered or "timed out" in lowered:
        return RetrievalStatus.TIMEOUT
    if "ERR_NAME_NOT_RESOLVED" in message or "ERR_NAME_RESOLUTION_FAILED" in message:
        return RetrievalStatus.DNS_FAILURE
    if "ERR_CERT" in message or "ERR_SSL" in message:
        return RetrievalStatus.TLS_FAILURE
    return RetrievalStatus.CONNECTION_FAILURE
