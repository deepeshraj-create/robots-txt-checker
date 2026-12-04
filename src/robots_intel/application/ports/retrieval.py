"""The retrieval port, and the evidence record every adapter must produce.

Four adapters implement this: plain HTTP (httpx), curl_cffi, Playwright and
Camoufox. The application layer never names any of them; it asks the registry
for the next adapter in the ladder and reads back an ``AdapterExecution``.

Two invariants hold for every implementation:

* Every request — including each redirect hop and, in a browser, every
  sub-resource the page would otherwise pull — passes through
  ``RetrievalPolicy``. A browser adapter must intercept and **abort** anything
  that is not the target robots.txt, favicons and preconnects included.
* The adapter reports what happened. It never retries past a refusal, never
  solves or waits out a challenge, never rotates an identity, and never keeps a
  cookie.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol, runtime_checkable

from robots_intel.domain.origins.models import RobotsResourceRef
from robots_intel.domain.status import AdapterName, ContentValidity, RetrievalStatus

__all__ = [
    "AdapterAvailability",
    "AdapterExecution",
    "AdapterHealth",
    "ContentValidation",
    "RawBody",
    "RedirectHop",
    "RetrievalAdapter",
    "RetrievalPolicy",
    "RobotsFetchRequest",
    "TimingBreakdown",
    "TlsInfo",
]


@dataclass(frozen=True, slots=True)
class RobotsFetchRequest:
    """What an adapter is asked to do. Exactly one robots.txt URL.

    There is no method, body or arbitrary-header field by design: the only
    request this system makes is a GET for a robots.txt, with the configured
    honest User-Agent.
    """

    resource: RobotsResourceRef
    user_agent: str
    timeout_seconds: float
    max_bytes: int
    max_redirects: int = 5
    correlation_id: str = ""
    accept_language: str | None = None


@dataclass(frozen=True, slots=True)
class RedirectHop:
    """One hop of a redirect chain, with the facts needed to audit it.

    ``policy_checked`` and ``ssrf_checked`` must both be true for every hop in a
    successful execution; an integration test asserts it, because an unchecked
    hop is how DNS rebinding and scope escapes get in.
    """

    index: int
    url: str
    status: int
    location: str | None
    headers: tuple[tuple[str, str], ...]
    resolved_ip: str | None
    elapsed_ms: float
    policy_checked: bool = True
    ssrf_checked: bool = True


@dataclass(frozen=True, slots=True)
class TimingBreakdown:
    """Where the time went. All values in milliseconds; ``None`` if not reached."""

    dns_ms: float | None = None
    connect_ms: float | None = None
    tls_ms: float | None = None
    ttfb_ms: float | None = None
    total_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class TlsInfo:
    """A summary of the TLS session. Never the raw certificate."""

    version: str | None = None
    cipher: str | None = None
    alpn: str | None = None
    certificate_subject: str | None = None
    certificate_issuer: str | None = None
    subject_alt_names: tuple[str, ...] = field(default_factory=tuple)
    not_before: str | None = None
    not_after: str | None = None


@dataclass(frozen=True, slots=True)
class RawBody:
    """Immutable, content-addressed raw evidence.

    ``sha256`` is of ``content`` as stored. ``truncated`` means the response was
    longer than ``max_bytes`` and the tail was discarded; ``declared_length`` is
    what the server claimed, so the two can be compared in a report.
    """

    content: bytes
    sha256: str
    truncated: bool
    declared_length: int | None = None

    @property
    def length(self) -> int:
        return len(self.content)


@dataclass(frozen=True, slots=True)
class ContentValidation:
    """Was this actually a robots.txt, and does the content type agree?"""

    validity: ContentValidity
    content_type: str | None
    declared_charset: str | None
    detected_charset: str | None
    looks_like_html: bool
    notes: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class AdapterExecution:
    """The complete record of one attempt by one adapter.

    Identical in shape whichever adapter produced it, so attempts are
    comparable, the benchmark is fair, and a report can explain any outcome
    without knowing which client was used.

    ``headers`` has cookie values redacted before it reaches here. The adapter,
    not the caller, is responsible for that redaction.
    """

    adapter: AdapterName
    adapter_version: str
    profile: str
    """The single fixed client profile in use, recorded for auditability.

    Never rotated per request or per launch; see ADR 0003.
    """
    requested_url: str
    final_url: str
    started_at: datetime
    finished_at: datetime
    status: RetrievalStatus
    http_status: int | None
    headers: tuple[tuple[str, str], ...]
    redirect_chain: tuple[RedirectHop, ...]
    resolved_ips: tuple[str, ...]
    timing: TimingBreakdown
    tls: TlsInfo | None
    body: RawBody | None
    validation: ContentValidation | None
    error_class: str | None = None
    error_detail: str | None = None
    aborted_requests: tuple[str, ...] = field(default_factory=tuple)
    """URLs a browser adapter intercepted and aborted.

    Expected to be non-empty for browsers and is itself evidence for the
    no-crawl report: it shows what the page *would* have fetched.
    """

    @property
    def succeeded(self) -> bool:
        return self.status in (RetrievalStatus.SUCCESS, RetrievalStatus.REDIRECTED_SUCCESS)

    @property
    def redirect_count(self) -> int:
        return len(self.redirect_chain)


@dataclass(frozen=True, slots=True)
class AdapterAvailability:
    """Can this adapter run here at all?

    Checked without touching the network: is the library importable, is a
    browser binary present, what version. An unavailable adapter is skipped and
    recorded, never a run-ending error.
    """

    adapter: AdapterName
    installed: bool
    version: str | None = None
    browser_present: bool | None = None
    browser_path: str | None = None
    reason: str | None = None
    install_hint: str | None = None

    @property
    def usable(self) -> bool:
        return self.installed and self.browser_present is not False


@dataclass(frozen=True, slots=True)
class AdapterHealth:
    """Did a live self-test against the local fixture server pass?

    Deliberately never run against a real origin: health is our problem, not a
    reason to send traffic to someone else's server.
    """

    adapter: AdapterName
    healthy: bool
    checked_at: datetime
    latency_ms: float | None = None
    detail: str | None = None


@runtime_checkable
class RetrievalPolicy(Protocol):
    """The single scope guard every adapter must pass through.

    One implementation, used everywhere. It rejects any URL whose path is not
    exactly ``/robots.txt``, except for the approved archive endpoints, and it
    is applied to the initial request and to every redirect hop.
    """

    def check_target(self, url: str) -> None:
        """Raise ``OutOfScopeUrlError`` if this URL may not be requested."""
        ...

    def check_redirect(self, from_url: str, to_url: str, hop: int) -> None:
        """Raise if this hop may not be followed, or the limit is exceeded."""
        ...

    def allows_subresource(self, url: str) -> bool:
        """Always ``False`` outside the archive endpoints. Browsers abort the rest."""
        ...


@runtime_checkable
class RetrievalAdapter(Protocol):
    """One way of asking an origin for its robots.txt."""

    name: AdapterName

    async def availability(self) -> AdapterAvailability:
        """Is this adapter installed and usable? No network access."""
        ...

    async def health(self) -> AdapterHealth:
        """Live self-test against the local fixture server."""
        ...

    async def fetch(self, request: RobotsFetchRequest) -> AdapterExecution:
        """Make the one permitted request and return the evidence.

        Returns an execution even on failure: a refusal, a challenge or a
        timeout is a recorded result, not an exception. Only a programming error
        or a policy violation raises.
        """
        ...

    async def aclose(self) -> None:
        """Release browsers, connection pools and subprocesses."""
        ...
