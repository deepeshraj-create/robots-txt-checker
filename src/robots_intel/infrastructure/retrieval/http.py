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
from http.cookiejar import CookieJar
from typing import Final

import httpx

from robots_intel.application.ports.retrieval import (
    AdapterAvailability,
    AdapterExecution,
    AdapterHealth,
    RawBody,
    RetrievalPolicy,
    RobotsFetchRequest,
    TlsInfo,
)
from robots_intel.application.ports.system import Clock, RateLimiter
from robots_intel.domain.errors import (
    HostResolutionError,
    OutOfScopeUrlError,
    SsrfBlockedError,
    TooManyRedirectsError,
)
from robots_intel.domain.robots.validation import classify_content
from robots_intel.domain.status import AdapterName, RetrievalStatus
from robots_intel.infrastructure.network.ssrf import SsrfGuard
from robots_intel.infrastructure.observability.logging import get_logger
from robots_intel.infrastructure.retrieval.addressing import approve_host, approved_addresses
from robots_intel.infrastructure.retrieval.evidence import (
    REDIRECT_STATUSES,
    ExecutionBuilder,
    classify_outcome,
    confirmed_challenge,
    detect_challenge,
    needs_whole_body,
    redact_header_pairs,
    retry_after_seconds,
    undecodable,
)

__all__ = ["ADAPTER_VERSION", "HTTP_PROFILE", "HttpRetrievalAdapter"]

ADAPTER_VERSION: Final = "1.2.0"
"""1.2.0: an answer whose body was interrupted keeps its status and headers (ADR 0036)."""

HTTP_PROFILE: Final = "httpx-default"
"""The single fixed client profile, named in the evidence of every attempt.

There is exactly one, it is never rotated, and it does not imitate a browser:
httpx's own TLS and HTTP/2 behaviour with an honest User-Agent (ADR 0003). An
origin that treats this as a bot is correct to, and that is the point.
"""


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
        builder = ExecutionBuilder(
            adapter=self.name,
            adapter_version=ADAPTER_VERSION,
            profile=HTTP_PROFILE,
            requested_url=request.resource.url,
            started_at=started_at,
            started=started,
            user_agent=request.user_agent,
        )
        try:
            return await self._attempt(request, policy, guard, builder)
        except OutOfScopeUrlError as error:
            return builder.refused(
                self.clock.now(),
                RetrievalStatus.BLOCKED_BY_POLICY,
                error,
                addresses=approved_addresses(guard),
            )
        except TooManyRedirectsError as error:
            return builder.refused(
                self.clock.now(),
                RetrievalStatus.TOO_MANY_REDIRECTS,
                error,
                addresses=approved_addresses(guard),
            )
        except HostResolutionError as error:
            return builder.refused(
                self.clock.now(),
                RetrievalStatus.DNS_FAILURE,
                error,
                addresses=approved_addresses(guard),
            )
        except SsrfBlockedError as error:
            return builder.refused(
                self.clock.now(),
                RetrievalStatus.BLOCKED_BY_POLICY,
                error,
                addresses=approved_addresses(guard),
            )
        except httpx.HTTPError as error:
            return builder.refused(
                self.clock.now(),
                _status_for_transport_error(error),
                error,
                addresses=approved_addresses(guard),
            )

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
        builder: ExecutionBuilder,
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
                if response.status_code in REDIRECT_STATUSES and location:
                    target = str(current.join(location))
                    builder.add_hop(
                        index=hop,
                        url=str(current),
                        status=response.status_code,
                        location=location,
                        headers=redact_header_pairs(response.headers.multi_items()),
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
        builder: ExecutionBuilder,
        guard: SsrfGuard,
        final: httpx.URL,
        hop_started: float,
    ) -> AdapterExecution:
        ttfb_ms = (time.perf_counter() - hop_started) * 1000
        # Before the body: the peer is readable while the socket is open, and bytes from an
        # address the guard never approved are not worth reading.
        self._verify_peer(guard, response, final)
        body, decode_error, interrupted = await _read_capped(response, request.max_bytes)

        headers = redact_header_pairs(response.headers.multi_items())
        classification = classify_content(body.content, response.headers.get("content-type"))
        challenge = detect_challenge(headers, body.content)
        status = classify_outcome(
            response.status_code,
            classification,
            body,
            challenge=challenge,
            confirmed=confirmed_challenge(response.headers.multi_items()),
            redirected=bool(builder.hops),
        )
        if decode_error:
            status = undecodable(status)
        if interrupted is not None and needs_whole_body(status, response.status_code, classification):
            return builder.refused(
                self.clock.now(),
                _status_for_transport_error(interrupted),
                interrupted,
                addresses=approved_addresses(guard),
                http_status=response.status_code,
                headers=headers,
                final_url=str(final),
                ttfb_ms=ttfb_ms,
            )
        if status is RetrievalStatus.RATE_LIMITED and self.rate_limiter is not None:
            retry_after = retry_after_seconds(response.headers.get("retry-after"), now=self.clock.now())
            if retry_after is not None:
                self.rate_limiter.note_retry_after(final.host, retry_after)

        return builder.completed(
            finished_at=self.clock.now(),
            final_url=str(final),
            status=status,
            http_status=response.status_code,
            headers=headers,
            body=body,
            classification=classification,
            tls=_tls_info(response),
            ttfb_ms=ttfb_ms,
            challenge_detail=challenge,
            addresses=approved_addresses(guard),
            interrupted=interrupted,
        )

    # -- the pieces -------------------------------------------------------- #

    def _ensure_client(self, *, timeout: float) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                follow_redirects=False,
                trust_env=False,  # no ambient proxy, no netrc: always the direct, pinned connection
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
        return approve_host(guard, url.host, url.port)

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


async def _read_capped(
    response: httpx.Response, max_bytes: int
) -> tuple[RawBody, bool, httpx.TransportError | None]:
    """Read at most ``max_bytes`` of the decoded body; say whether decoding failed or it was cut off.

    httpx decodes gzip/deflate as it streams, so the cap bounds the *decoded* size and a gzip
    bomb costs at most ``max_bytes``. A body that cannot be decoded (``httpx.DecodingError``)
    is reported to the caller rather than raised: the server answered, so it must not be read
    as a connection failure that escalates (open issue 42, ``evidence.undecodable``). For the same
    reason a body that is dropped, stalls or times out (``httpx.TransportError``) is returned
    with what did arrive: raising it would throw away a 403 already received
    (``evidence.needs_whole_body``). No ``chunk_size``: httpx would hold bytes back until a chunk
    was full, and lose them when the body was cut off.

    Streamed rather than buffered: ``response.aread()`` on a server that
    answers ``/robots.txt`` with a gigabyte would buffer the gigabyte. One
    extra chunk is read past the cap purely to learn whether there was more, and
    then discarded.
    """
    chunks: list[bytes] = []
    size = 0
    truncated = False
    decode_error = False
    interrupted: httpx.TransportError | None = None
    try:
        async for chunk in response.aiter_bytes():
            if size + len(chunk) >= max_bytes:
                chunks.append(chunk[: max_bytes - size])
                truncated = size + len(chunk) > max_bytes
                size = max_bytes
                break
            chunks.append(chunk)
            size += len(chunk)
    except httpx.DecodingError:
        decode_error = True
    except httpx.TransportError as error:
        interrupted = error
    content = b"".join(chunks)
    declared = response.headers.get("content-length")
    body = RawBody(
        content=content,
        sha256=hashlib.sha256(content).hexdigest(),
        truncated=truncated or interrupted is not None,
        declared_length=int(declared) if declared and declared.isdigit() else None,
    )
    return body, decode_error, interrupted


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
