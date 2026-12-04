"""Origin and host-discovery value objects."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from robots_intel.domain.status import DiscoverySource, ResourceKind
from robots_intel.domain.urls.models import InputProvenance

__all__ = ["DiscoveredHost", "Origin", "OriginVariant", "RobotsResourceRef"]


@dataclass(frozen=True, slots=True)
class Origin:
    """The (scheme, host, port) triple. Each origin is analysed on its own.

    ``host`` is the punycode form. ``port`` is ``None`` when it is the scheme's
    default, so ``https://example.com`` and ``https://example.com:443`` are one
    origin and deduplicate to one record.
    """

    scheme: str
    host: str
    port: int | None = None

    @property
    def authority(self) -> str:
        return self.host if self.port is None else f"{self.host}:{self.port}"

    @property
    def key(self) -> str:
        """The deduplication key, and the human-readable identity."""
        return f"{self.scheme}://{self.authority}"

    @property
    def robots_url(self) -> str:
        return f"{self.key}/robots.txt"

    def __str__(self) -> str:
        return self.key


@dataclass(frozen=True, slots=True)
class OriginVariant:
    """A related origin worth analysing too, when variants are enabled.

    Variants are http vs https, apex vs www, and any explicit non-default port
    seen in the input. They are *configured*, never guessed, and a variant is
    never treated as authoritative for the origin the operator asked about.
    """

    origin: Origin
    derived_from: Origin
    reason: str


@dataclass(frozen=True, slots=True)
class DiscoveredHost:
    """An additional host found through evidence, never through brute force.

    Subdomain enumeration by guessing is not implemented and must not be: every
    discovered host records the source that mentioned it, the evidence itself,
    when it was seen, and a confidence between 0 and 1.
    """

    host: str
    source: DiscoverySource
    evidence: str
    discovered_at: datetime
    confidence: float
    origin_hint: Origin | None = None

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            msg = f"confidence must be within 0..1, got {self.confidence!r}"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class RobotsResourceRef:
    """One robots.txt URL this system knows about, and why.

    Only ``ResourceKind.AUTHORITATIVE`` decides policy. A
    ``NON_STANDARD_CANDIDATE`` such as ``/shop/robots.txt`` is recorded when
    evidence mentions it, is not fetched by default, and is never authoritative.
    """

    url: str
    origin: Origin
    kind: ResourceKind
    provenance: InputProvenance | None = None
    discovered_from: DiscoveredHost | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_fetchable_by_default(self) -> bool:
        return self.kind in (ResourceKind.AUTHORITATIVE, ResourceKind.ADDITIONAL)
