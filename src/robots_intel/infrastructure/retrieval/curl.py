"""The curl_cffi adapter: a second TLS stack, not a disguise.

Some origins' servers reject Python's default TLS stack outright — an old
middlebox, a strict cipher list, an HTTP/2 quirk — and answer a curl-based
client fine. That is the whole reason this rung exists: *reach*, for a
technical incompatibility a different client can legitimately fix.

What it is not for is getting past a refusal. curl_cffi's headline feature is
impersonation, and the discipline here (ADR 0003) is:

* **One fixed profile**, from configuration, recorded in every
  ``AdapterExecution``. Never rotated per request or per launch. Changing it is
  a config change, visible in the evidence, not a runtime strategy.
* **The honest User-Agent wins.** The profile sets Chrome's header set; this
  adapter overrides the User-Agent with the same identifying string every other
  adapter sends. The result announces who it is. A server that wants to refuse
  ``RobotsIntelligenceBot`` still can, and when it does we stop.
* **No cookies, ever.** ``discard_cookies=True`` is passed, and a test asserts
  the session's jar is empty after the challenge fixture sets one.

Two mechanisms are worth knowing about because they are not the obvious ones:

``CURLOPT_RESOLVE`` does the DNS pinning. The SSRF guard approves an address,
and the pin forces curl to connect to exactly that address while leaving the
URL — and therefore the ``Host`` header and the TLS SNI — untouched. The httpx
adapter has to rewrite the URL's host and patch both back; curl does it
properly, and ``CURLINFO_PRIMARY_IP`` afterwards says which address was really
used, so the decision is checkable after the fact rather than merely intended.

**One session per hop.** ``curl_options`` is a session-level setting, and the
pin names one host and port. Reusing a session across a cross-origin redirect
would mean either carrying a stale pin or mutating session state mid-attempt;
a fresh session per hop makes the pin match the host being requested, by
construction. Redirects are capped at five and robots.txt is one request per
origin, so there is nothing to gain from pooling here.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, cast
from urllib.parse import urljoin, urlsplit

from robots_intel.application.ports.retrieval import (
    AdapterAvailability,
    AdapterExecution,
    AdapterHealth,
    RawBody,
    RetrievalPolicy,
    RobotsFetchRequest,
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
    is_content_encoded,
    needs_whole_body,
    redact_header_pairs,
    retry_after_seconds,
    undecodable,
)

if TYPE_CHECKING:
    from curl_cffi.requests import AsyncSession, Response

__all__ = ["ADAPTER_VERSION", "CurlCffiRetrievalAdapter", "curl_cffi_availability"]

ADAPTER_VERSION: Final = "1.2.0"
"""1.2.0: an answer whose body was interrupted keeps its status and headers (ADR 0036)."""

_IMPORT_HINT: Final = "install the 'curl' extra: uv sync --extra curl"

BACKSTOP_SECONDS: Final = 2.0
"""How long after curl's own deadline ours ends the hop (ADR 0036). It should never be reached: it
is there because a client library's timeout is not trusted to be the only one (ADR 0009 section 9)."""


def curl_cffi_availability(adapter: AdapterName = AdapterName.CURL_CFFI) -> AdapterAvailability:
    """Is curl_cffi importable here? No network, no subprocess, no browser.

    A missing optional dependency is a reported fact, never an import-time
    crash: a minimal install must still run the HTTP rung.
    """
    try:
        import curl_cffi  # noqa: PLC0415 - optional dependency, imported where it is used
    except ImportError as error:
        return AdapterAvailability(
            adapter=adapter,
            installed=False,
            reason=f"curl_cffi is not importable: {error}",
            install_hint=_IMPORT_HINT,
        )
    return AdapterAvailability(
        adapter=adapter,
        installed=True,
        version=getattr(curl_cffi, "__version__", None),
        browser_present=None,
    )


@dataclass(slots=True)
class CurlCffiRetrievalAdapter:
    """One robots.txt per call, over curl's TLS stack, with a fixed profile."""

    policy_factory: Callable[[], RetrievalPolicy]
    ssrf_factory: Callable[[], SsrfGuard]
    clock: Clock
    rate_limiter: RateLimiter | None = None
    impersonate: str = "chrome124"
    """The single fixed profile (ADR 0003). From configuration; never rotated."""

    verify_tls: bool = True
    name: AdapterName = AdapterName.CURL_CFFI

    @property
    def profile(self) -> str:
        return f"curl_cffi-{self.impersonate}"

    async def availability(self) -> AdapterAvailability:
        return curl_cffi_availability(self.name)

    async def health(self, base_url: str | None = None) -> AdapterHealth:
        """Self-test against a local fixture server, never a real origin."""
        if base_url is None:
            return AdapterHealth(
                adapter=self.name,
                healthy=False,
                checked_at=self.clock.now(),
                detail="no fixture server was given, so no self-test was run",
            )
        availability = await self.availability()
        if not availability.installed:
            return AdapterHealth(
                adapter=self.name,
                healthy=False,
                checked_at=self.clock.now(),
                detail=availability.reason,
            )

        started = time.perf_counter()
        split = urlsplit(base_url)
        try:
            async with self._session(split.hostname or "", split.port, ()) as session:
                response = await session.request(
                    "GET",
                    f"{base_url.rstrip('/')}/robots.txt",
                    headers={"user-agent": "robots-intel-healthcheck"},
                    impersonate=self.impersonate,
                    allow_redirects=False,
                    timeout=5,
                )
        except Exception as error:
            return AdapterHealth(
                adapter=self.name,
                healthy=False,
                checked_at=self.clock.now(),
                latency_ms=(time.perf_counter() - started) * 1000,
                detail=f"{type(error).__name__}: {error}",
            )
        return AdapterHealth(
            adapter=self.name,
            healthy=response.status_code == 200,  # noqa: PLR2004 - the one status health means
            checked_at=self.clock.now(),
            latency_ms=(time.perf_counter() - started) * 1000,
            detail=f"HTTP {response.status_code}",
        )

    async def fetch(self, request: RobotsFetchRequest) -> AdapterExecution:
        """Retrieve one robots.txt, returning the evidence whatever happened."""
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
        except OutOfScopeUrlError as error:
            return self._refused(builder, RetrievalStatus.BLOCKED_BY_POLICY, error, guard)
        except TooManyRedirectsError as error:
            return self._refused(builder, RetrievalStatus.TOO_MANY_REDIRECTS, error, guard)
        except HostResolutionError as error:
            return self._refused(builder, RetrievalStatus.DNS_FAILURE, error, guard)
        except SsrfBlockedError as error:
            return self._refused(builder, RetrievalStatus.BLOCKED_BY_POLICY, error, guard)
        except Exception as error:
            # curl_cffi raises CurlError and its own RequestsError; catching the
            # concrete types would mean importing them at module scope, which
            # the optional-dependency rule forbids. A transport failure is a
            # recorded result either way, so the classification is what matters.
            return self._refused(builder, _status_for_error(error), error, guard)

    async def aclose(self) -> None:
        """Nothing to close: a session is created and closed per hop."""

    # -- one attempt ------------------------------------------------------- #

    async def _attempt(
        self,
        request: RobotsFetchRequest,
        policy: RetrievalPolicy,
        guard: SsrfGuard,
        builder: ExecutionBuilder,
    ) -> AdapterExecution:
        policy.check_target(request.resource.url)
        current = request.resource.url

        for hop in range(request.max_redirects + 1):
            host, port = host_and_port(current)
            pinned = self._approve(guard, host, port)
            builder.note_addresses(pinned)
            if self.rate_limiter is not None:
                await self.rate_limiter.acquire(host)

            hop_started = time.perf_counter()
            # Two deadlines. ``timeout=`` alone does not bound a streamed transfer in
            # curl_cffi 0.17 (measured: a 1.5 s server answered under ``timeout=0.5``), so
            # ``_session`` sets ``CURLOPT_TIMEOUT_MS`` itself. That one fires first and is the
            # useful one: curl reports it with the response it had, so a 403 whose body
            # stalled is still a 403. ``asyncio.timeout`` cancels and can report nothing, so
            # it is only the backstop, a little later.
            async with (
                asyncio.timeout(request.timeout_seconds + BACKSTOP_SECONDS),
                self._session(host, port, pinned, timeout_seconds=request.timeout_seconds) as session,
            ):
                failure: Exception | None = None
                try:
                    response = await session.request(
                        "GET",
                        current,
                        headers=self._headers(request),
                        impersonate=self.impersonate,
                        allow_redirects=False,
                        timeout=request.timeout_seconds,
                        verify=self.verify_tls,
                        stream=True,
                        discard_cookies=True,
                    )
                except Exception as error:
                    # ``request`` returns with the first body byte, so a transfer that fails
                    # before one (a body libcurl cannot decode, a 403 that stalls or is dropped
                    # right after its headers) fails here. curl_cffi attaches the response it
                    # had: when a status line arrived, that is an answer (issue 42, ADR 0036).
                    answered = _answered_response(error)
                    if answered is None:
                        raise
                    response, failure = answered, error
                try:
                    headers = redact_header_pairs(response.headers.multi_items())
                    location = response.headers.get("location")
                    if response.status_code in REDIRECT_STATUSES and location:
                        target = urljoin(current, location)
                        builder.add_hop(
                            index=hop,
                            url=current,
                            status=response.status_code,
                            location=location,
                            headers=headers,
                            resolved_ip=pinned[0] if pinned else None,
                            elapsed_ms=(time.perf_counter() - hop_started) * 1000,
                        )
                        policy.check_redirect(current, target, hop + 1)
                        current = target
                        continue
                    return await self._finish(
                        response=response,
                        headers=headers,
                        request=request,
                        builder=builder,
                        guard=guard,
                        host=host,
                        hop_started=hop_started,
                        final_url=current,
                        failure=failure,
                    )
                finally:
                    await response.aclose()

        raise TooManyRedirectsError(current, request.max_redirects + 1, request.max_redirects)

    async def _finish(
        self,
        *,
        response: Response,
        headers: tuple[tuple[str, str], ...],
        request: RobotsFetchRequest,
        builder: ExecutionBuilder,
        guard: SsrfGuard,
        host: str,
        hop_started: float,
        final_url: str,
        failure: Exception | None = None,
    ) -> AdapterExecution:
        ttfb_ms = (time.perf_counter() - hop_started) * 1000
        if failure is not None:
            decode_error = _is_decode_error(failure)
            interrupted = None if decode_error else failure
            body = _empty_body(response, truncated=interrupted is not None)
        else:
            body, decode_error, interrupted = await _read_capped(response, request.max_bytes)
        self._verify_peer(guard, response, host)

        content_type = response.headers.get("content-type")
        classification = classify_content(body.content, content_type)
        challenge = detect_challenge(headers, body.content)
        status = classify_outcome(
            response.status_code,
            classification,
            body,
            challenge=challenge,
            confirmed=confirmed_challenge(headers),
            redirected=bool(builder.hops),
        )
        if decode_error:
            status = undecodable(status)
        if interrupted is not None and needs_whole_body(status, response.status_code, classification):
            return builder.refused(
                self.clock.now(),
                _status_for_error(interrupted),
                interrupted,
                addresses=approved_addresses(guard),
                http_status=response.status_code,
                headers=headers,
                final_url=final_url,
                ttfb_ms=ttfb_ms,
            )
        if status is RetrievalStatus.RATE_LIMITED and self.rate_limiter is not None:
            retry_after = retry_after_seconds(response.headers.get("retry-after"), now=self.clock.now())
            if retry_after is not None:
                self.rate_limiter.note_retry_after(host, retry_after)

        return builder.completed(
            finished_at=self.clock.now(),
            final_url=final_url,
            status=status,
            http_status=response.status_code,
            headers=headers,
            body=body,
            classification=classification,
            tls=None,
            ttfb_ms=ttfb_ms,
            challenge_detail=challenge,
            addresses=approved_addresses(guard),
            interrupted=interrupted,
        )

    # -- the pieces -------------------------------------------------------- #

    def _session(
        self,
        host: str,
        port: int | None,
        pinned: tuple[str, ...],
        *,
        timeout_seconds: float | None = None,
    ) -> AsyncSession[Response]:
        """A session for one hop, pinned to the address the guard approved.

        ``CURLOPT_RESOLVE`` rather than a rewritten URL, so the ``Host`` header
        and the TLS SNI stay correct without being patched back afterwards.
        ``CURLINFO_PRIMARY_IP`` is requested so the address actually connected
        to can be compared with the approved one.
        """
        from curl_cffi import CurlInfo, CurlOpt  # noqa: PLC0415 - optional dependency, imported where it is used
        from curl_cffi.requests import AsyncSession  # noqa: PLC0415 - optional dependency, imported where it is used

        # No ambient proxy: libcurl reads http_proxy/HTTPS_PROXY/ALL_PROXY on its own, and
        # curl_cffi adds the environment again unless trust_env is off. Both are switched off,
        # so this rung always connects directly to the address the guard approved.
        options: dict[Any, Any] = {CurlOpt.NOPROXY: "*"}
        if timeout_seconds is not None:
            # The whole transfer, body included; curl_cffi applies these options last.
            options[CurlOpt.TIMEOUT_MS] = max(1, int(timeout_seconds * 1000))
        if pinned and port is not None:
            options[CurlOpt.RESOLVE] = [f"{host}:{port}:{address}" for address in pinned]
        return AsyncSession(
            curl_options=options,
            curl_infos=[CurlInfo.PRIMARY_IP],
            discard_cookies=True,
            trust_env=False,
        )

    def _headers(self, request: RobotsFetchRequest) -> dict[str, str]:
        """The profile's header set, with our own User-Agent put back on top.

        The impersonation profile supplies a Chrome User-Agent; overriding it
        is what makes this rung honest. Everything else about the profile —
        header order, TLS fingerprint, HTTP/2 settings — is left alone, because
        that is the compatibility this adapter exists to provide.
        """
        headers = {"user-agent": request.user_agent}
        if request.accept_language:
            headers["accept-language"] = request.accept_language
        return headers

    @staticmethod
    def _approve(guard: SsrfGuard, host: str, port: int | None) -> tuple[str, ...]:
        """A seam as well as a delegate: a test fakes it to prove the pin binds."""
        return approve_host(guard, host, port)

    @staticmethod
    def _verify_peer(guard: SsrfGuard, response: Response, host: str) -> None:
        """Check the address curl really used against the approved set.

        The pin should make this impossible to fail, which is exactly why it is
        worth asserting: a silently ignored ``CURLOPT_RESOLVE`` would otherwise
        turn DNS pinning into a comment.
        """
        from curl_cffi import CurlInfo  # noqa: PLC0415 - optional dependency, imported where it is used

        # curl_cffi annotates ``Response.infos`` as ``dict[str, Any]`` but keys it
        # with the ``CurlInfo`` member itself (``session.py``: ``rsp.infos[info] =
        # c.getinfo(info)``). The cast follows the runtime, not the annotation.
        infos = cast("dict[Any, Any]", response.infos)
        raw = infos.get(CurlInfo.PRIMARY_IP)
        if raw is None:
            return
        peer = raw.decode("ascii", "replace") if isinstance(raw, bytes) else str(raw)
        guard.check_pinned(host, [peer])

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


# --------------------------------------------------------------------------- #


_DECODE_ERROR_MARKERS: Final = ("(61)", "unencoding", "content encoding", "decompress")
"""curl error 61, CURLE_BAD_CONTENT_ENCODING, in the wording libcurl and curl_cffi use."""
_BAD_CONTENT_ENCODING: Final = 61


def _is_decode_error(error: BaseException) -> bool:
    if getattr(error, "code", None) == _BAD_CONTENT_ENCODING:
        return True
    message = str(error).lower()
    return any(marker in message for marker in _DECODE_ERROR_MARKERS)


_FIRST_HTTP_STATUS: Final = 100


def _answered_response(error: BaseException) -> Response | None:
    """The response curl_cffi attached to a failed transfer, if a status line had arrived.

    curl_cffi attaches one to every failure, a refused connection included, where its status is
    ``0``: that is no answer, and the failure stands.
    """
    response = getattr(error, "response", None)
    status = getattr(response, "status_code", None)
    if response is None or not isinstance(status, int) or status < _FIRST_HTTP_STATUS:
        return None
    return cast("Response", response)


def _empty_body(response: Response, *, truncated: bool) -> RawBody:
    declared = response.headers.get("content-length")
    return digest_body(
        b"", truncated=truncated, declared_length=int(declared) if declared and declared.isdigit() else None
    )


async def _read_capped(response: Response, max_bytes: int) -> tuple[RawBody, bool, Exception | None]:
    """Read at most ``max_bytes`` of the *decoded* body; say whether decoding failed or it was cut off.

    libcurl decodes gzip/deflate/br as it reads, so every chunk here is decoded and the cap
    bounds the decoded total: a gzip bomb costs at most ``max_bytes`` and stops the transfer.
    ``Content-Length`` is the *encoded* size, so it is compared with what was read only when
    the body was not content-encoded (open issue 42: a 94-byte file sent as 99 gzipped bytes
    was called truncated, then ``oversize``). A body libcurl cannot decode is reported to the
    caller instead of raised, because the server did answer; see ``evidence.undecodable``. So is
    a body that was dropped, stalled or timed out (``evidence.needs_whole_body``).

    Streamed and capped rather than read whole: an origin that answers a
    robots.txt request with a 2 GB file must cost us 500 KiB, and the declared
    length is kept so a report can say how much was left.

    No ``chunk_size``: curl_cffi warns that it is ignored, because libcurl
    hands over whatever the write callback received and there is no way to ask
    it for a size. The cap is therefore enforced on the running total, which is
    where it has to be anyway — a chunk size would only change how often the
    total is checked, not whether it is.
    """
    chunks: list[bytes] = []
    total = 0
    truncated = False
    # aiter_content is untyped in curl_cffi 0.17; the chunks are bytes.
    decode_error = False
    interrupted: Exception | None = None
    try:
        async for chunk in response.aiter_content():  # type: ignore[no-untyped-call]
            chunks.append(chunk)
            total += len(chunk)
            if total >= max_bytes:
                truncated = True
                break
    except Exception as error:
        decode_error = _is_decode_error(error)
        interrupted = None if decode_error else error
    content = b"".join(chunks)[:max_bytes]
    declared = response.headers.get("content-length")
    declared_length = int(declared) if declared is not None and declared.isdigit() else None
    short = (
        declared_length is not None
        and not is_content_encoded(response.headers.get("content-encoding"))
        and declared_length > len(content)
    )
    body = digest_body(
        content, truncated=truncated or short or interrupted is not None, declared_length=declared_length
    )
    return body, decode_error, interrupted


def _status_for_error(error: Exception) -> RetrievalStatus:
    """Which failure was it? Read from curl's own message.

    curl reports its failures as a code and a message rather than as a type
    hierarchy, so the text is what there is to go on. Matching is on the stable
    parts of curl's wording, and anything unrecognised is
    ``CONNECTION_FAILURE`` — the honest default, since the alternative is
    inventing a more specific diagnosis than the evidence supports.
    """
    if isinstance(error, TimeoutError):
        # ``asyncio.timeout``'s own, raised with an empty message, so it has to
        # be recognised by type before the text matching below.
        return RetrievalStatus.TIMEOUT
    message = str(error).lower()
    if "timed out" in message or "timeout" in message:
        return RetrievalStatus.TIMEOUT
    if "ssl" in message or "certificate" in message or "verify" in message:
        return RetrievalStatus.TLS_FAILURE
    if "could not resolve" in message or "resolve host" in message:
        return RetrievalStatus.DNS_FAILURE
    return RetrievalStatus.CONNECTION_FAILURE
