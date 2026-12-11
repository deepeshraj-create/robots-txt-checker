"""The one HTTP client for third-party discovery evidence (Stage 7b, ADR 0016).

Discovery sources are not the origin and not an archive: Certificate
Transparency and the Common Crawl URL index are asked *about* a site, and the
site itself is never contacted here. They still get a scope rule of their own,
because a client that can GET any URL is the first piece of a crawler:

* ``check_evidence_request`` is an allow-list of exactly two request shapes —
  the crt.sh JSON search for ``%.<domain>``, and a Common Crawl index query
  that is restricted, by its own ``filter`` parameter, to robots.txt URLs and
  returns only the ``url`` and ``status`` fields — plus the collection list;
* https only, a byte cap enforced while streaming, a timeout. No redirect is
  followed unless the client was built with ``max_redirects``, and then each
  target must pass the same check (the history client, ADR 0017, needs this:
  a Wayback ``id_`` replay redirects to the nearest capture's own timestamp);
* the check is a parameter: discovery uses ``check_evidence_request``, history
  ``check_archive_request``. A byte range is part of what is checked;
* every request waits on the run's one ``RateLimiter`` (AUDIT R-13), and a
  429's ``Retry-After`` is handed back to it;
* every failure is an answer (``EvidenceResponse.error``), never an exception,
  so a flaky source makes discovery say "unavailable" rather than end a run;
* answers are cached for ``cache_seconds``: these services are slow and shared.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Final
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import httpx

from robots_intel.application.ports.system import Clock, RateLimiter
from robots_intel.domain.diagnostics.http_headers import parse_retry_after
from robots_intel.domain.errors import OutOfScopeUrlError

__all__ = [
    "CC_INDEX_HOST",
    "CC_ROBOTS_FILTER",
    "CRT_SH_HOST",
    "EvidenceClient",
    "EvidenceResponse",
    "RequestCheck",
    "check_evidence_request",
    "is_domain_name",
]

CRT_SH_HOST: Final = "crt.sh"
CC_INDEX_HOST: Final = "index.commoncrawl.org"
CC_ROBOTS_FILTER: Final = r"~url:.*/robots\.txt$"
"""The Common Crawl index filter that keeps only robots.txt captures."""

_CC_COLLECTION_PATH: Final = re.compile(r"^/CC-MAIN-\d{4}-\d{2}-index$")
_DOMAIN: Final = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$")


def is_domain_name(value: str) -> bool:
    """A dotted DNS name with a letter-led last label; never an IP address or a single label."""
    return bool(_DOMAIN.match(value)) and not value.rsplit(".", 1)[-1].isdigit()


def _one(query: Mapping[str, list[str]], key: str) -> str | None:
    values = query.get(key)
    return values[0] if values is not None and len(values) == 1 else None


RequestCheck = Callable[[str, tuple[int, int] | None], str | None]
"""``(url, byte_range) -> None`` when the request is allowed, else the reason it is not."""


def check_evidence_request(  # noqa: PLR0911 - one return per refusal
    url: str, byte_range: tuple[int, int] | None = None
) -> str | None:
    """``None`` when the URL is one of the allowed shapes, else the reason it is not."""
    if byte_range is not None:
        return "discovery evidence is never asked for a byte range"
    parts = urlsplit(url)
    if parts.scheme != "https":
        return "evidence sources are asked over https only"
    if parts.username or parts.password or parts.fragment or parts.port is not None:
        return "credentials, a fragment or an explicit port in an evidence URL"
    host = (parts.hostname or "").lower()
    query = parse_qs(parts.query, keep_blank_values=True)

    if host == CRT_SH_HOST:
        if parts.path != "/":
            return f"crt.sh path {parts.path!r} is not the search endpoint"
        q = _one(query, "q")
        if set(query) - {"q", "output", "exclude"} or _one(query, "output") != "json":
            return "crt.sh query has parameters other than q, output=json and exclude"
        if q is None or not q.startswith("%.") or not is_domain_name(q[2:]):
            return "crt.sh query is not a subdomain search for one domain"
        return None

    if host == CC_INDEX_HOST:
        if parts.path == "/collinfo.json":
            return None if not parts.query else "the collection list takes no query"
        if not _CC_COLLECTION_PATH.match(parts.path):
            return f"Common Crawl path {parts.path!r} is not a collection index"
        allowed = {"url", "matchType", "output", "fl", "filter", "limit"}
        if set(query) - allowed:
            return "Common Crawl query has parameters outside the allowed set"
        domain = _one(query, "url")
        if (
            domain is None
            or not is_domain_name(domain)
            or _one(query, "matchType") != "domain"
            or _one(query, "output") != "json"
            or _one(query, "fl") != "url,status"
            or _one(query, "filter") != CC_ROBOTS_FILTER
        ):
            return "Common Crawl query is not a robots.txt-only domain query"
        return None

    return f"{host or 'no host'} is not an evidence source"


@dataclass(frozen=True, slots=True)
class EvidenceResponse:
    """One answer, or why there was none. Never raised."""

    url: str
    status: int | None = None
    content: bytes = b""
    error: str | None = None
    cached: bool = False
    rate_limited: bool = False
    final_url: str = ""
    """Where the answer came from, after any allowed redirect; ``url`` when there was none."""

    @property
    def ok(self) -> bool:
        return self.error is None and self.status in {httpx.codes.OK, httpx.codes.PARTIAL_CONTENT}

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")


_REDIRECTS: Final = frozenset({301, 302, 303, 307, 308})


@dataclass(slots=True)
class EvidenceClient:
    clock: Clock
    rate_limiter: RateLimiter | None = None
    user_agent: str = ""
    timeout_seconds: float = 60.0
    max_bytes: int = 4 * 1024 * 1024
    cache_seconds: float = 86_400.0
    transport: httpx.AsyncBaseTransport | None = None
    check: RequestCheck = check_evidence_request
    max_redirects: int = 0
    _client: httpx.AsyncClient | None = field(default=None, init=False, repr=False)
    _cache: dict[tuple[str, tuple[int, int] | None], tuple[float, EvidenceResponse]] = field(
        default_factory=dict, init=False, repr=False
    )

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            headers = {"accept": "application/json, text/plain;q=0.9, */*;q=0.1"}
            if self.user_agent:
                headers["user-agent"] = self.user_agent
            self._client = httpx.AsyncClient(
                headers=headers,
                timeout=self.timeout_seconds,
                follow_redirects=False,
                trust_env=False,  # an ambient proxy variable never reroutes this client
                transport=self.transport,
            )
        return self._client

    async def get(
        self,
        base: str,
        params: Mapping[str, str] | None = None,
        *,
        byte_range: tuple[int, int] | None = None,
    ) -> EvidenceResponse:
        """GET one allowed URL. Refuses, by raising, a request outside the allowed shapes.

        A redirect target outside them is not raised: the source answered, and
        the answer is "it pointed somewhere this system may not go".
        """
        url = f"{base}?{urlencode(params)}" if params else base
        reason = self.check(url, byte_range)
        if reason is not None:
            raise OutOfScopeUrlError(url, reason=reason)

        now = self.clock.now().timestamp()
        hit = self._cache.get((url, byte_range))
        if hit is not None and hit[0] > now:
            cached = hit[1]
            return EvidenceResponse(
                cached.url,
                cached.status,
                cached.content,
                cached.error,
                cached=True,
                final_url=cached.final_url,
            )

        target = url
        for hop in range(self.max_redirects + 1):
            answer, location = await self._once(target, byte_range)
            if location is None:
                break
            if hop == self.max_redirects:
                return EvidenceResponse(url, answer.status, error=f"more than {self.max_redirects} redirects")
            following = urljoin(target, location)
            refused = self.check(following, byte_range)
            if refused is not None:
                return EvidenceResponse(url, answer.status, error=f"redirected out of scope: {refused}")
            target = following

        answer = EvidenceResponse(
            url,
            answer.status,
            answer.content,
            answer.error,
            rate_limited=answer.rate_limited,
            final_url=target,
        )
        if answer.ok:
            self._cache[(url, byte_range)] = (now + self.cache_seconds, answer)
        return answer

    async def _once(  # noqa: PLR0911 - one return per outcome
        self, url: str, byte_range: tuple[int, int] | None
    ) -> tuple[EvidenceResponse, str | None]:
        """One request. Returns the answer and, for a redirect this client may follow, its target."""
        host = urlsplit(url).hostname or ""
        if self.rate_limiter is not None:
            await self.rate_limiter.acquire(host)
        headers = {"range": f"bytes={byte_range[0]}-{byte_range[1]}"} if byte_range else {}
        try:
            async with self._ensure_client().stream("GET", url, headers=headers) as response:
                status = response.status_code
                if status in _REDIRECTS and self.max_redirects and response.headers.get("location"):
                    return EvidenceResponse(url, status), response.headers["location"]
                if status == httpx.codes.TOO_MANY_REQUESTS:
                    delay = parse_retry_after(response.headers.get("retry-after"), now=self.clock.now())
                    if delay is not None and self.rate_limiter is not None:
                        self.rate_limiter.note_retry_after(host, delay)
                    error = "rate limited by the source (HTTP 429)"
                    return EvidenceResponse(url, 429, error=error, rate_limited=True), None
                expected = httpx.codes.PARTIAL_CONTENT if byte_range else httpx.codes.OK
                if status != expected:
                    return EvidenceResponse(url, status, error=f"HTTP {status}"), None
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > self.max_bytes:
                        return EvidenceResponse(
                            url, status, error=f"answer larger than {self.max_bytes} bytes"
                        ), None
        except httpx.TimeoutException:
            return EvidenceResponse(url, error=f"timeout after {self.timeout_seconds:g} s"), None
        except httpx.HTTPError as error:
            return EvidenceResponse(url, error=type(error).__name__), None
        return EvidenceResponse(url, status, bytes(body)), None

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
