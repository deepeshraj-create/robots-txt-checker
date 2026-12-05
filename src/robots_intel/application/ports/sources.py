"""External evidence sources: discovery, history and provider IP ranges.

All three are optional and off by default. Each is rate-limited and cached, and
in CI each is exercised through recorded cassettes rather than live calls.

None of them ever touches the target origin: discovery reads third-party
evidence, history reads the archive's own servers, and provider ranges come from
the provider's published list.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol, runtime_checkable

from robots_intel.domain.origins.models import DiscoveredHost, Origin
from robots_intel.domain.status import DiscoverySource, HistoricalStatus, ProviderName

__all__ = [
    "DiscoveryResult",
    "HistorySource",
    "HostDiscoverySource",
    "ProviderRange",
    "ProviderRangeSource",
    "SnapshotRef",
    "SnapshotResult",
]


@dataclass(frozen=True, slots=True)
class DiscoveryResult:
    source: DiscoverySource
    hosts: tuple[DiscoveredHost, ...]
    queried_at: datetime
    truncated: bool = False
    unavailable_reason: str | None = None
    rate_limited: bool = False
    """The source answered 429. Recorded so discovery can say so (``RATE_LIMITED``)."""

    @property
    def available(self) -> bool:
        return self.unavailable_reason is None


@runtime_checkable
class HostDiscoverySource(Protocol):
    """Finds additional hosts from third-party evidence.

    Implementations: Certificate Transparency, passive DNS (only when a key is
    configured), and the Common Crawl URL index for host enumeration.
    Brute-forcing subdomains is forbidden and is not an implementable option
    here: every result must carry the evidence that mentioned it.
    """

    source: DiscoverySource

    async def is_configured(self) -> bool:
        """``False`` when the source needs a key that is not set."""
        ...

    async def discover(self, origin: Origin, *, limit: int = 100) -> DiscoveryResult: ...


@dataclass(frozen=True, slots=True)
class SnapshotRef:
    """One archived capture of the exact robots.txt URL."""

    timestamp: datetime
    archive_url: str
    original_url: str
    status: int
    digest: str
    length: int | None = None


@dataclass(frozen=True, slots=True)
class SnapshotResult:
    status: HistoricalStatus
    snapshots: tuple[SnapshotRef, ...] = field(default_factory=tuple)
    unavailable_reason: str | None = None


@runtime_checkable
class HistorySource(Protocol):
    """Archived copies of one robots.txt URL, from the archive's own servers.

    Opt-in and off by default. A historical copy never overrides or alters a
    live result; it is additional evidence, always labelled with its date.
    """

    name: str

    async def list_snapshots(
        self, robots_url: str, *, limit: int = 50, status_filter: int = 200
    ) -> SnapshotResult:
        """Index lookup. Collapsed by digest and sampled evenly across time."""
        ...

    async def fetch_snapshot(self, snapshot: SnapshotRef) -> bytes:
        """Fetch the raw capture — for Wayback, the ``id_`` replay mode.

        Raw mode matters: the normal replay injects the archive's own banner
        markup, which would corrupt the document.
        """
        ...


@dataclass(frozen=True, slots=True)
class ProviderRange:
    provider: ProviderName
    cidrs: tuple[str, ...]
    version: str
    fetched_at: datetime
    source_url: str


@runtime_checkable
class ProviderRangeSource(Protocol):
    """Published IP ranges for CDN and WAF providers.

    Refreshed periodically and cached, with the version recorded on every
    detection that used it, so an old conclusion stays explainable after the
    lists change.
    """

    async def current(self, providers: Sequence[ProviderName]) -> tuple[ProviderRange, ...]: ...

    async def refresh(self, *, force: bool = False) -> tuple[ProviderRange, ...]: ...
