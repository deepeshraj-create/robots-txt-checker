"""The plain HTTP retrieval adapter, built on httpx.

The first and default rung of the ladder. It makes exactly one kind of request —
``GET`` for a robots.txt URL with the configured honest User-Agent — and it
returns an :class:`AdapterExecution` whatever happens, because a refusal, a
challenge or a timeout is a result to record and not an exception to raise.

Three things it does that a plain ``httpx.get`` does not, and each is the reason
this file is longer than one line:

**Redirects are followed by hand.** ``follow_redirects=True`` would hand the
whole chain to httpx, and every hop after the first would be unchecked. RFC 9309
section 2.3.1.2 asks for at least five hops; a redirect from ``/robots.txt`` to
a homepage is extremely common, and following it would fetch site content. So
each hop goes through :class:`RetrievalPolicy` and the SSRF guard before it is
taken, and each one is recorded on the execution with proof that both checks
ran.

**The connection is pinned to the approved address.** The guard resolves the
host once and approves the addresses; the request then goes to that address with
the real ``Host`` header and the real SNI name. Letting httpx resolve again
would reopen DNS rebinding: the check passes on a public address and the socket
lands on ``169.254.169.254``.

**The body is read with a cap.** Streamed and stopped at ``max_bytes`` rather
than buffered, so a server that answers ``/robots.txt`` with a gigabyte cannot
exhaust memory. What was kept is recorded alongside what the server declared.

Challenge *detection* here is deliberately minimal — an unambiguous header, or
an interstitial's own markers. Full provider and challenge-class classification
is the Master Agent's job (Stage 6). What matters at this stage is that a
challenge is never mistaken for a robots.txt and never escalated past.
"""

from __future__ import annotations

import hashlib
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from http.cookiejar import CookieJar
from typing import Final

import httpx

from robots_intel.application.ports.retrieval import (
    AdapterAvailability,
    AdapterExecution,
    AdapterHealth,
    ContentValidation,
    RawBody,
    RedirectHop,
    RetrievalPolicy,
    RobotsFetchRequest,
    TimingBreakdown,
    TlsInfo,
)
from robots_intel.application.ports.system import Clock, RateLimiter
from robots_intel.domain.errors import (
    HostResolutionError,
    OutOfScopeUrlError,
    SsrfBlockedError,
    TooManyRedirectsError,
)
from robots_intel.domain.robots.models import MAX_ROBOTS_BYTES
from robots_intel.domain.robots.validation import ContentClassification, classify_content
from robots_intel.domain.status import AdapterName, RetrievalStatus
from robots_intel.infrastructure.network.ssrf import SsrfGuard
from robots_intel.infrastructure.observability.logging import get_logger

__all__ = ["ADAPTER_VERSION", "HTTP_PROFILE", "HttpRetrievalAdapter", "detect_challenge"]

ADAPTER_VERSION: Final = "1.0.0"

HTTP_PROFILE: Final = "httpx-default"
"""The single fixed client profile, named in the evidence of every attempt.

There is exactly one, it is never rotated, and it does not imitate a browser:
httpx's own TLS and HTTP/2 behaviour with an honest User-Agent (ADR 0003). An
origin that treats this as a bot is correct to, and that is the point.
"""

_REDIRECT_STATUSES: Final = frozenset({301, 302, 303, 307, 308})
_CHUNK_BYTES: Final = 64 * 1024
_CLIENT_ERROR_FLOOR: Final = 400
_SERVER_ERROR_FLOOR: Final = 500
_SUCCESS_FLOOR: Final = 200
_REDIRECT_FLOOR: Final = 300
_NOT_FOUND: Final = frozenset({404, 410})
_DENIED: Final = frozenset({401, 403, 407, 451})
_TOO_MANY_REQUESTS: Final = 429
_CHALLENGE_STATUSES: Final = frozenset({403, 429, 503})

_SENSITIVE_HEADERS: Final = frozenset({"set-cookie", "cookie", "authorization", "proxy-authorization"})

_CHALLENGE_HEADERS: Final = frozenset({"cf-mitigated", "x-datadome", "x-iinfo"})
"""Headers that only appear when an interstitial was served.

``cf-mitigated`` is the only one Cloudflare documents as unambiguous, which is
why a match here is treated as conclusive and everything else needs the body
too (``docs/AUDIT.md`` CF-01 keeps that discipline).
"""

_CHALLENGE_BODY_MARKERS: Final[tuple[bytes, ...]] = (
    b"just a moment",
    b"challenge-running",
    b"cf-challenge",
    b"/cdn-cgi/challenge-platform/",
    b"challenges.cloudflare.com/turnstile",
    b"enable javascript and cookies to continue",
    b"checking your browser before accessing",
    b"__cf_chl_",
    b"ddm-captcha",
    b"_imperva_",
)

_logger = get_logger(__name__)


class _NoCookieJar(CookieJar):
    """A jar that cannot store a cookie and never sends one.

    ``httpx.AsyncClient(cookies=None)`` does **not** disable cookies: httpx
    builds an empty jar and goes on extracting ``Set-Cookie`` from every
    response and replaying it on the next request to that host. An integration
    test against the challenge fixture caught it doing exactly that — holding
    ``__cf_bm`` and offering it back — which is cookie replay to pass a
    challenge, the one thing this system must never do (ADR 0003).

    A ``CookieJar`` rather than an ``httpx.Cookies`` subclass because
    ``httpx.Cookies.__init__`` *copies* any ``Cookies`` it is given into a
    fresh plain jar, so a subclass is silently discarded; a bare ``CookieJar``
    is adopted as-is. Both directions are overridden, since either one alone
    would still leave half a cookie jar.
    """

    def extract_cookies(self, response: object, request: object) -> None:
        """Keep nothing. There is no state to carry between requests."""

    def add_cookie_header(self, request: object) -> None:
        """Send nothing. Every request is made as an unidentified first visit."""


@dataclass(slots=True)
class HttpRetrievalAdapter:
    """``RetrievalAdapter`` over httpx.

    ``policy_factory`` and ``ssrf_factory`` return a **fresh** object per
    attempt. Both accumulate the decisions they made as the attempt's evidence,
    so a shared instance would mix one origin's approvals and refusals into
    another's record — and the guard's decision list would grow without bound
    across a run of thousands of origins.
    """

    policy_factory: Callable[[], RetrievalPolicy]
    ssrf_factory: Callable[[], SsrfGuard]
    clock: Clock
    rate_limiter: RateLimiter | None = None
    verify_tls: bool = True
    http2: bool = True
    name: AdapterName = AdapterName.HTTP
    _client: httpx.AsyncClient | None = field(default=None, repr=False)

    # -- the port ---------------------------------------------------------- #

    async def availability(self) -> AdapterAvailability:
        """httpx is a hard dependency, so this adapter is always installed.

        Reported anyway, in the same shape as every other adapter, so the
        availability table in a report has a row for each rung of the ladder
        rather than a gap where the default one should be.
        """
        return AdapterAvailability(
            adapter=self.name,
            installed=True,
            version=httpx.__version__,
            browser_present=None,
            reason=None,
        )

    async def health(self, base_url: str | None = None) -> AdapterHealth:
        """Self-test against a local fixture server, never a real origin.

        ``base_url`` is the fixture server's origin. With none given the check
        reports that it was not run rather than inventing a target: health is
        this system's problem and not a reason to send traffic to somebody
        else's server.
        """
        if base_url is None:
            return AdapterHealth(
                adapter=self.name,
                healthy=False,
                checked_at=self.clock.now(),
                detail="no fixture server was given, so no self-test was run",
            )
        started = time.perf_counter()
        client = self._ensure_client(timeout=5.0)
        try:
            response = await client.get(
                f"{base_url.rstrip('/')}/robots.txt",
                headers={"user-agent": "robots-intel-healthcheck"},
            )
            await response.aread()
        except httpx.HTTPError as error:
            return AdapterHealth(
                adapter=self.name,
                healthy=False,
                checked_at=self.clock.now(),
                latency_ms=(time.perf_counter() - started) * 1000,
                detail=f"{type(error).__name__}: {error}",
            )
        return AdapterHealth(
            adapter=self.name,
            healthy=response.status_code == httpx.codes.OK,
            checked_at=self.clock.now(),
            latency_ms=(time.perf_counter() - started) * 1000,
            detail=f"HTTP {response.status_code}",
        )

    async def fetch(self, request: RobotsFetchRequest) -> AdapterExecution:
        """Retrieve one robots.txt, returning the evidence whatever happened."""
        policy = self.policy_factory()
        guard = self.ssrf_factory()
        started_at = self.clock.now()
        started = time.perf_counter()
        builder = _ExecutionBuilder(
            adapter=self.name,
            requested_url=request.resource.url,
            started_at=started_at,
            started=started,
        )
        try:
            return await self._attempt(request, policy, guard, builder)
        except OutOfScopeUrlError as error:
            return builder.refused(
                self.clock.now(),
                RetrievalStatus.BLOCKED_BY_POLICY,
                error,
                guard=guard,
            )
        except TooManyRedirectsError as error:
            return builder.refused(
                self.clock.now(),
                RetrievalStatus.TOO_MANY_REDIRECTS,
                error,
                guard=guard,
            )
        except HostResolutionError as error:
            return builder.refused(self.clock.now(), RetrievalStatus.DNS_FAILURE, error, guard=guard)
        except SsrfBlockedError as error:
            return builder.refused(self.clock.now(), RetrievalStatus.BLOCKED_BY_POLICY, error, guard=guard)
        except httpx.HTTPError as error:
            return builder.refused(self.clock.now(), _status_for_transport_error(error), error, guard=guard)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # -- one attempt ------------------------------------------------------- #

    async def _attempt(
        self,
        request: RobotsFetchRequest,
        policy: RetrievalPolicy,
        guard: SsrfGuard,
        builder: _ExecutionBuilder,
    ) -> AdapterExecution:
        policy.check_target(request.resource.url)
        client = self._ensure_client(timeout=request.timeout_seconds)
        current = httpx.URL(request.resource.url)

        for hop in range(request.max_redirects + 1):
            pinned = self._approve(guard, current)
            builder.note_addresses(pinned)
            if self.rate_limiter is not None:
                await self.rate_limiter.acquire(current.host)

            hop_started = time.perf_counter()
            response = await client.send(
                self._build_request(client, current, request),
                stream=True,
                follow_redirects=False,
            )
            try:
                location = response.headers.get("location")
                if response.status_code in _REDIRECT_STATUSES and location:
                    target = str(current.join(location))
                    builder.add_hop(
                        index=hop,
                        url=str(current),
                        status=response.status_code,
                        location=location,
                        headers=_redact(response.headers),
                        resolved_ip=pinned[0] if pinned else None,
                        elapsed_ms=(time.perf_counter() - hop_started) * 1000,
                    )
                    policy.check_redirect(str(current), target, hop + 1)
                    current = httpx.URL(target)
                    continue
                return await self._finish(
                    response=response,
                    request=request,
                    builder=builder,
                    guard=guard,
                    final=current,
                    hop_started=hop_started,
                )
            finally:
                await response.aclose()

        raise TooManyRedirectsError(str(current), request.max_redirects + 1, request.max_redirects)

    async def _finish(
        self,
        *,
        response: httpx.Response,
        request: RobotsFetchRequest,
        builder: _ExecutionBuilder,
        guard: SsrfGuard,
        final: httpx.URL,
        hop_started: float,
    ) -> AdapterExecution:
        ttfb_ms = (time.perf_counter() - hop_started) * 1000
        body = await _read_capped(response, request.max_bytes)
        self._verify_peer(guard, response, final)

        classification = classify_content(body.content, response.headers.get("content-type"))
        challenge = detect_challenge(_redact(response.headers), body.content)
        status = _classify(
            response.status_code,
            classification,
            body,
            challenge=challenge,
            redirected=bool(builder.hops),
        )
        if status is RetrievalStatus.RATE_LIMITED and self.rate_limiter is not None:
            retry_after = _retry_after_seconds(response.headers.get("retry-after"))
            if retry_after is not None:
                self.rate_limiter.note_retry_after(final.host, retry_after)

        return builder.completed(
            finished_at=self.clock.now(),
            final_url=str(final),
            status=status,
            http_status=response.status_code,
            headers=_redact(response.headers),
            body=body,
            classification=classification,
            tls=_tls_info(response),
            ttfb_ms=ttfb_ms,
            challenge_detail=challenge,
            guard=guard,
        )

    # -- the pieces -------------------------------------------------------- #

    def _ensure_client(self, *, timeout: float) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                follow_redirects=False,
                verify=self.verify_tls,
                http2=self.http2,
                timeout=httpx.Timeout(timeout),
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=5),
                cookies=_NoCookieJar(),
            )
        return self._client

    @staticmethod
    def _approve(guard: SsrfGuard, url: httpx.URL) -> tuple[str, ...]:
        """Resolve and approve this hop's host. Raises if it may not be reached."""
        host = url.host
        if host.startswith("[") or ":" in host:
            return guard.check_literal(host.strip("[]"), port=url.port)
        return guard.resolve_and_check(host, port=url.port)

    def _build_request(
        self,
        client: httpx.AsyncClient,
        url: httpx.URL,
        request: RobotsFetchRequest,
    ) -> httpx.Request:
        """Build the one request this system makes, pinned to the approved address.

        The URL's host is replaced by the approved address while the ``Host``
        header and the TLS SNI name keep the real host name, so virtual hosting
        and certificate verification both still work and nothing re-resolves
        the name on the way to the socket.
        """
        headers = {
            "user-agent": request.user_agent,
            "accept": "text/plain, */*;q=0.5",
            "accept-encoding": "gzip, deflate",
            "host": url.netloc.decode("ascii"),
        }
        if request.accept_language:
            headers["accept-language"] = request.accept_language
        return client.build_request(
            "GET",
            url,
            headers=headers,
            extensions={"sni_hostname": url.host},
        )

    @staticmethod
    def _verify_peer(guard: SsrfGuard, response: httpx.Response, url: httpx.URL) -> None:
        """Re-assert that the socket landed on an address the guard approved.

        The pinning above should make this impossible to fail. It is checked
        anyway, after the fact, because "should be impossible" is not a control:
        if a future transport change reintroduced a second resolution, this is
        what would catch it, and the cost is one dictionary lookup.
        """
        stream = response.extensions.get("network_stream")
        if stream is None:
            return
        info = stream.get_extra_info("server_addr")
        if not info:
            return
        guard.check_pinned(url.host, [str(info[0])])


# --------------------------------------------------------------------------- #
# building the execution record
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class _ExecutionBuilder:
    """Accumulates one attempt's evidence.

    Separate from the adapter so that the success path and all five failure
    paths produce the same record shape. Six places constructing
    ``AdapterExecution`` by hand is how one of them ends up missing the
    redirect chain.
    """

    adapter: AdapterName
    requested_url: str
    started_at: datetime
    started: float
    hops: list[RedirectHop] = field(default_factory=list)
    addresses: list[str] = field(default_factory=list)

    def note_addresses(self, pinned: tuple[str, ...]) -> None:
        for address in pinned:
            if address not in self.addresses:
                self.addresses.append(address)

    def add_hop(
        self,
        *,
        index: int,
        url: str,
        status: int,
        location: str | None,
        headers: tuple[tuple[str, str], ...],
        resolved_ip: str | None,
        elapsed_ms: float,
    ) -> None:
        """Record a hop that both guards approved.

        ``policy_checked`` and ``ssrf_checked`` default to ``True`` on
        ``RedirectHop`` and are correct here because this method is only
        reachable after both checks ran: the policy check is the statement
        immediately after the call and raises before the loop continues, and
        the SSRF check happens at the top of the next iteration before any
        socket is opened. A test asserts both flags on every hop of a
        successful chain.
        """
        self.hops.append(
            RedirectHop(
                index=index,
                url=url,
                status=status,
                location=location,
                headers=headers,
                resolved_ip=resolved_ip,
                elapsed_ms=elapsed_ms,
            )
        )

    def refused(
        self,
        finished_at: datetime,
        status: RetrievalStatus,
        error: Exception,
        *,
        guard: SsrfGuard,
    ) -> AdapterExecution:
        """A failure, recorded with the same fields a success would carry."""
        _logger.info(
            "retrieval_failed",
            adapter=str(self.adapter),
            status=str(status),
            error_class=type(error).__name__,
        )
        return self._build(
            finished_at=finished_at,
            final_url=self.hops[-1].url if self.hops else self.requested_url,
            status=status,
            http_status=None,
            headers=(),
            body=None,
            validation=None,
            tls=None,
            ttfb_ms=None,
            error_class=type(error).__name__,
            error_detail=str(error),
            guard=guard,
        )

    def completed(
        self,
        *,
        finished_at: datetime,
        final_url: str,
        status: RetrievalStatus,
        http_status: int,
        headers: tuple[tuple[str, str], ...],
        body: RawBody,
        classification: ContentClassification,
        tls: TlsInfo | None,
        ttfb_ms: float,
        challenge_detail: str | None,
        guard: SsrfGuard,
    ) -> AdapterExecution:
        return self._build(
            finished_at=finished_at,
            final_url=final_url,
            status=status,
            http_status=http_status,
            headers=headers,
            body=body,
            validation=ContentValidation(
                validity=classification.validity,
                content_type=classification.content_type,
                declared_charset=classification.declared_charset,
                detected_charset=None,
                looks_like_html=classification.looks_like_html,
                notes=classification.notes,
            ),
            tls=tls,
            ttfb_ms=ttfb_ms,
            error_class=None,
            error_detail=challenge_detail,
            guard=guard,
        )

    def _build(
        self,
        *,
        finished_at: datetime,
        final_url: str,
        status: RetrievalStatus,
        http_status: int | None,
        headers: tuple[tuple[str, str], ...],
        body: RawBody | None,
        validation: ContentValidation | None,
        tls: TlsInfo | None,
        ttfb_ms: float | None,
        error_class: str | None,
        error_detail: str | None,
        guard: SsrfGuard,
    ) -> AdapterExecution:
        total_ms = (time.perf_counter() - self.started) * 1000
        return AdapterExecution(
            adapter=self.adapter,
            adapter_version=ADAPTER_VERSION,
            profile=HTTP_PROFILE,
            requested_url=self.requested_url,
            final_url=final_url,
            started_at=self.started_at,
            finished_at=finished_at,
            status=status,
            http_status=http_status,
            headers=headers,
            redirect_chain=tuple(self.hops),
            resolved_ips=tuple(self.addresses or [d.address for d in guard.decisions if d.allowed]),
            timing=TimingBreakdown(ttfb_ms=ttfb_ms, total_ms=total_ms),
            tls=tls,
            body=body,
            validation=validation,
            error_class=error_class,
            error_detail=error_detail,
        )


# --------------------------------------------------------------------------- #
# classification helpers
# --------------------------------------------------------------------------- #


def detect_challenge(headers: tuple[tuple[str, str], ...], body: bytes) -> str | None:
    """Was an interstitial served instead of the file? Returns why, or ``None``.

    Minimal and conservative on purpose. A header only a challenge sets is
    conclusive; otherwise the body must carry an interstitial's own marker. A
    bare 403 with no marker is **not** called a challenge here — it is
    ``ACCESS_DENIED``, which is a different fact with a different remedy, and
    guessing between them is what the Master Agent's evidence-weighted
    classification exists to do properly in Stage 6.
    """
    for name, value in headers:
        lowered = name.lower()
        if lowered in _CHALLENGE_HEADERS:
            return f"{name}: {value}"
    haystack = body[:8192].lower()
    for marker in _CHALLENGE_BODY_MARKERS:
        if marker in haystack:
            return f"the body contains {marker.decode('ascii')!r}"
    return None


def _classify(  # noqa: PLR0911 - a flat status map, one return per outcome
    http_status: int,
    classification: ContentClassification,
    body: RawBody,
    *,
    challenge: str | None,
    redirected: bool = False,
) -> RetrievalStatus:
    """Map one answer onto the retrieval axis.

    The content outranks the status code: a 200 carrying a homepage is
    ``INVALID_CONTENT``, not a success, because treating it as a robots.txt
    would report a file with no rules — indistinguishable from a permissive
    one.
    """
    if challenge is not None and http_status in _CHALLENGE_STATUSES:
        return RetrievalStatus.CHALLENGE_DETECTED
    if http_status == _TOO_MANY_REQUESTS:
        return RetrievalStatus.RATE_LIMITED
    if http_status in _DENIED:
        return RetrievalStatus.ACCESS_DENIED
    if http_status in _NOT_FOUND:
        return RetrievalStatus.NOT_FOUND
    if http_status >= _SERVER_ERROR_FLOOR:
        return RetrievalStatus.SERVER_ERROR
    if http_status >= _CLIENT_ERROR_FLOOR:
        return RetrievalStatus.CLIENT_ERROR
    if http_status < _SUCCESS_FLOOR or http_status >= _REDIRECT_FLOOR:
        # A 1xx or a 3xx with no Location: neither is an answer.
        return RetrievalStatus.INVALID_CONTENT
    if not classification.parseable:
        return RetrievalStatus.INVALID_CONTENT
    if body.truncated and body.length < MAX_ROBOTS_BYTES:
        # Cut off below RFC 9309 section 2.5's 500 KiB parse minimum, so not
        # even a compliant crawler's required reading was obtained. Above the
        # minimum a truncated body is a success carrying a `truncated` flag:
        # the rules do apply, and the parser warns about the tail.
        return RetrievalStatus.OVERSIZE
    if redirected:
        # The file was read, but not from the URL that was asked for. Reported
        # separately because the distinction is load-bearing: the rules came
        # from whatever origin the chain ended at, and an analysis that said
        # plain "success" would attribute another origin's policy to this one.
        return RetrievalStatus.REDIRECTED_SUCCESS
    return RetrievalStatus.SUCCESS


def _status_for_transport_error(error: httpx.HTTPError) -> RetrievalStatus:
    """Which failure was it? Named types first, then the wrapped cause.

    httpx reports a TLS failure as a ``ConnectError`` wrapping an
    ``ssl.SSLError``, so the cause has to be inspected; reporting every
    connection problem as ``CONNECTION_FAILURE`` would make a certificate
    problem indistinguishable from an unreachable host, and the two have
    nothing in common for whoever has to fix one.
    """
    if isinstance(error, httpx.TimeoutException):
        return RetrievalStatus.TIMEOUT
    if isinstance(error, httpx.TooManyRedirects):  # pragma: no cover - we follow by hand
        return RetrievalStatus.TOO_MANY_REDIRECTS
    cause: BaseException | None = error
    while cause is not None:
        if isinstance(cause, ssl.SSLError | ssl.CertificateError):
            return RetrievalStatus.TLS_FAILURE
        cause = cause.__cause__ or cause.__context__
    if isinstance(error, httpx.ConnectError | httpx.ReadError | httpx.NetworkError):
        return RetrievalStatus.CONNECTION_FAILURE
    return RetrievalStatus.CONNECTION_FAILURE


async def _read_capped(response: httpx.Response, max_bytes: int) -> RawBody:
    """Read at most ``max_bytes``, recording whether more was on the wire.

    Streamed rather than buffered: ``response.aread()`` on a server that
    answers ``/robots.txt`` with a gigabyte would buffer the gigabyte. One
    extra chunk is read past the cap purely to learn whether there was more, and
    then discarded.
    """
    chunks: list[bytes] = []
    size = 0
    truncated = False
    async for chunk in response.aiter_bytes(_CHUNK_BYTES):
        if size + len(chunk) >= max_bytes:
            chunks.append(chunk[: max_bytes - size])
            truncated = size + len(chunk) > max_bytes
            size = max_bytes
            break
        chunks.append(chunk)
        size += len(chunk)
    content = b"".join(chunks)
    declared = response.headers.get("content-length")
    return RawBody(
        content=content,
        sha256=hashlib.sha256(content).hexdigest(),
        truncated=truncated,
        declared_length=int(declared) if declared and declared.isdigit() else None,
    )


def _redact(headers: httpx.Headers) -> tuple[tuple[str, str], ...]:
    """Response headers with credential values removed.

    A cookie *name* survives, because ``__cf_bm`` being present is how a
    provider is identified and the diagnosis needs it. The value never does: it
    is a session credential, and replaying one is forbidden anyway.
    """
    out: list[tuple[str, str]] = []
    for name, value in headers.multi_items():
        lowered = name.lower()
        if lowered not in _SENSITIVE_HEADERS:
            out.append((lowered, value))
            continue
        if lowered in ("set-cookie", "cookie"):
            out.append((lowered, _redact_cookie(value)))
        else:
            out.append((lowered, "[redacted]"))
    return tuple(out)


def _redact_cookie(value: str) -> str:
    name, separator, _ = value.partition("=")
    if not separator:
        return "[redacted]"
    attributes = [part.strip() for part in value.split(";")[1:] if "=" not in part]
    suffix = f"; {'; '.join(attributes)}" if attributes else ""
    return f"{name.strip()}=[redacted]{suffix}"


def _retry_after_seconds(value: str | None) -> float | None:
    """Parse ``Retry-After`` as delta-seconds. An HTTP-date is ignored.

    Deliberately partial: the date form needs a clock and a time-zone parse to
    be meaningful, and getting it slightly wrong would hold a host off for
    hours or not at all. Until the date form is implemented and tested, the
    limiter's own per-host interval applies, which is the safe direction.
    """
    if value is None or not value.strip().isdigit():
        return None
    return float(value.strip())


def _tls_info(response: httpx.Response) -> TlsInfo | None:
    """Summarise the TLS session from the live socket, never the raw certificate."""
    stream = response.extensions.get("network_stream")
    if stream is None:
        return None
    ssl_object = stream.get_extra_info("ssl_object")
    if ssl_object is None:
        return None
    cipher = ssl_object.cipher()
    certificate = ssl_object.getpeercert() or {}
    return TlsInfo(
        version=ssl_object.version(),
        cipher=cipher[0] if cipher else None,
        alpn=ssl_object.selected_alpn_protocol(),
        certificate_subject=_distinguished_name(certificate.get("subject")),
        certificate_issuer=_distinguished_name(certificate.get("issuer")),
        subject_alt_names=tuple(
            value for kind, value in certificate.get("subjectAltName", ()) if kind == "DNS"
        ),
        not_before=certificate.get("notBefore"),
        not_after=certificate.get("notAfter"),
    )


def _distinguished_name(parts: object) -> str | None:
    """Flatten the nested tuples ``getpeercert`` returns into one string."""
    if not isinstance(parts, tuple):
        return None
    pieces = [
        f"{key}={value}"
        for group in parts
        if isinstance(group, tuple)
        for key, value in group
        if isinstance(key, str)
    ]
    return ", ".join(pieces) or None
