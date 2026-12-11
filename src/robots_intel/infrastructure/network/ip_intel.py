"""IP-information providers: ``none``, ``mock`` and ``http``. CF-44.

Reimplemented from ``cloudflare-master-agent/src/diagnostics/ip.js``
(``IpIntelligence``, ``ipConfig``). Each never raises for a provider failure;
the failure is the answer, and ``domain.diagnostics.ip.ip_findings`` turns it
into an explicit "unknown".

**Scope.** The ``http`` provider sends this system's *own* address to a
service the operator configured by URL template — never an origin, never a
URL taken from a page. There is no URL literal in this module: the template
comes from configuration, must be HTTPS, and must contain ``{ip}``.
``tests/nocrawl/test_tree_contains_no_crawler.py`` would fail on a literal.

**Dropped from the legacy:** discovering the public address by asking a
"what is my IP" service. That is a request this system would make on its own
initiative to a third party; the address is configured instead
(``diagnostics.egress_ip``), and absent means unknown.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final
from urllib.parse import quote, urlsplit

import httpx

from robots_intel.application.ports.ip import IpLookup
from robots_intel.application.ports.system import Clock
from robots_intel.domain.diagnostics.ip import normalise_provider_record
from robots_intel.domain.errors import ConfigurationError

__all__ = ["HttpIpIntelligence", "MockIpIntelligence", "NoIpIntelligence", "check_url_template"]

PLACEHOLDER: Final = "{ip}"


@dataclass(slots=True)
class NoIpIntelligence:
    """The default. Says, every time, that there is no provider."""

    @property
    def provider(self) -> str:
        return "none"

    async def lookup(self, ip: str) -> IpLookup:
        del ip
        return IpLookup("none", "none", error="no IP-information provider is configured")

    async def aclose(self) -> None:
        return None


@dataclass(slots=True)
class MockIpIntelligence:
    """Answers from a local JSON map of address to provider record. For offline tests.

    The file is read once at construction; a missing or malformed file is a
    lookup error on every call, not a crash at startup.
    """

    path: Path
    _records: dict[str, object] = field(default_factory=dict, init=False, repr=False)
    _load_error: str | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            self._load_error = f"{type(error).__name__}: {error}"
            return
        if not isinstance(loaded, dict):
            self._load_error = "the mock file is not a JSON object of address to record"
            return
        self._records = loaded

    @property
    def provider(self) -> str:
        return "mock"

    async def lookup(self, ip: str) -> IpLookup:
        if self._load_error is not None:
            return IpLookup("mock", "mock", error=self._load_error)
        raw = self._records.get(ip)
        if not isinstance(raw, dict):
            return IpLookup("mock", "mock", error="not in the mock data")
        return IpLookup("mock", "mock", record=normalise_provider_record(raw))

    async def aclose(self) -> None:
        return None


def check_url_template(template: str) -> str:
    """Refuse a template that is not HTTPS or does not say where the address goes."""
    parts = urlsplit(template.replace(PLACEHOLDER, "0.0.0.0"))  # noqa: S104  # nosec B104 - placeholder, never bound
    if parts.scheme != "https" or not parts.hostname:
        msg = "the IP-information URL template must be an https:// URL"
        raise ConfigurationError(msg)
    if PLACEHOLDER not in template:
        msg = f"the IP-information URL template must contain {PLACEHOLDER}"
        raise ConfigurationError(msg)
    return template


@dataclass(slots=True)
class HttpIpIntelligence:
    """Any JSON IP-information service the operator is authorised to use."""

    url_template: str
    clock: Clock
    token: str | None = None
    timeout_seconds: float = 3.0
    cache_seconds: float = 3600.0
    user_agent: str = ""
    transport: httpx.AsyncBaseTransport | None = None
    _client: httpx.AsyncClient | None = field(default=None, init=False, repr=False)
    _cache: dict[str, tuple[float, IpLookup]] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        check_url_template(self.url_template)

    @property
    def provider(self) -> str:
        return "http"

    @property
    def source(self) -> str:
        return urlsplit(self.url_template.replace(PLACEHOLDER, "x")).hostname or "http"

    def _now(self) -> float:
        return self.clock.now().timestamp()

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            headers = {"accept": "application/json"}
            if self.user_agent:
                headers["user-agent"] = self.user_agent
            if self.token:
                headers["authorization"] = f"Bearer {self.token}"
            self._client = httpx.AsyncClient(
                headers=headers,
                timeout=self.timeout_seconds,
                follow_redirects=False,
                trust_env=False,  # an ambient proxy variable never reroutes this client
                transport=self.transport,
            )
        return self._client

    async def lookup(self, ip: str) -> IpLookup:  # noqa: PLR0911 - one return per failure kind
        hit = self._cache.get(ip)
        if hit is not None and hit[0] > self._now():
            return IpLookup("http", self.source, record=hit[1].record, cached=True)
        url = self.url_template.replace(PLACEHOLDER, quote(ip, safe=""))
        try:
            response = await self._ensure_client().get(url)
        except httpx.TimeoutException:
            return IpLookup("http", self.source, error=f"provider timeout after {self.timeout_seconds:g} s")
        except httpx.HTTPError as error:
            return IpLookup("http", self.source, error=type(error).__name__)
        if response.status_code != httpx.codes.OK:
            return IpLookup("http", self.source, error=f"provider answered HTTP {response.status_code}")
        try:
            raw = response.json()
        except ValueError:
            return IpLookup("http", self.source, error="provider answer is not JSON")
        if not isinstance(raw, dict):
            return IpLookup("http", self.source, error="provider answer is not a JSON object")
        answer = IpLookup("http", self.source, record=normalise_provider_record(raw))
        self._cache[ip] = (self._now() + self.cache_seconds, answer)
        return answer

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
