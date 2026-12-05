"""The IP-information port. CF-44 in ``docs/AUDIT.md``.

Three implementations in ``infrastructure/network/ip_intel.py``, chosen by
``diagnostics.ip_intel_provider``: ``none`` (the default — answers "no
provider"), ``mock`` (a local JSON file, for offline tests) and ``http`` (an
IP-information service the operator is authorised to use, by URL template).

**It looks up this system's own address, never the origin's.** The address is
the one the operator configured as the run's egress address; nothing here
discovers it by asking a third party. And the lookup is never a request to the
origin, so it is outside the robots.txt-only scope rule by construction — it
is a question about us, put to a service the operator chose.

Never raises for a provider failure: a lookup that failed is a result that
says so, because a diagnosis that threw would have nothing to report.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from robots_intel.domain.diagnostics.ip import IpRecord

__all__ = ["IpIntelligence", "IpLookup"]


@dataclass(frozen=True, slots=True)
class IpLookup:
    """One answer. ``record`` is ``None`` exactly when ``error`` says why."""

    provider: str
    source: str
    record: IpRecord | None = None
    error: str | None = None
    cached: bool = False

    @property
    def ok(self) -> bool:
        return self.record is not None


@runtime_checkable
class IpIntelligence(Protocol):
    @property
    def provider(self) -> str:
        """``none``, ``mock`` or ``http`` — named in every report."""
        ...

    async def lookup(self, ip: str) -> IpLookup:
        """What the provider says about ``ip``. Never raises for a provider failure."""
        ...

    async def aclose(self) -> None: ...
