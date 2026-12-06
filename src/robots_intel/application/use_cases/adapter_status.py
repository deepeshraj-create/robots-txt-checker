"""What each retrieval rung can do here (Stage 9b, open issue 36; shared with the CLI).

The API's ``GET /adapters`` and ``robots-intel adapters`` answer the same
question from this one use case, so they cannot disagree.

* **Availability** always: importable, browser present, version, why not.
  Nothing is launched and nothing is requested.
* **Health** only when asked, and only for a browser rung whose browser is
  present: the browser is *launched* and nothing else (``health()`` with no
  fixture URL). That is the check that matters — Camoufox's build is present on
  this host and will not start (open issue 19). The plain rungs' health needs a
  local fixture server to aim at and is reported as not run, never guessed.
* **One health check at a time**, so an authenticated caller cannot launch
  browsers in a loop through this route.
* Every rung is listed, enabled or not, and ``enabled`` says which: the question
  is "would this rung work if I turned it on", and this route cannot turn it on.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field

from robots_intel.application.ports.retrieval import AdapterAvailability, RetrievalAdapter
from robots_intel.domain.status import AdapterName

__all__ = ["AdapterStatus", "ReportAdapters"]

NOT_RUN_PLAIN = "health is checked against a local fixture server; not run for a plain HTTP rung here"
NOT_RUN_NO_BROWSER = "no browser is present, so there is nothing to launch"


@dataclass(frozen=True, slots=True)
class AdapterStatus:
    availability: AdapterAvailability
    enabled: bool
    profile: str | None = None
    healthy: bool | None = None
    health_detail: str | None = None
    latency_ms: float | None = None


@dataclass(slots=True)
class ReportAdapters:
    build: Callable[[], Awaitable[Sequence[RetrievalAdapter]]]
    """Every rung, constructed and never asked to fetch; closed after the report."""
    enabled: Mapping[AdapterName, bool]
    _health_lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)

    async def __call__(self, *, check_health: bool = False) -> tuple[AdapterStatus, ...]:
        adapters = await self.build()
        try:
            found: list[AdapterStatus] = []
            for adapter in adapters:
                availability = await adapter.availability()
                status = AdapterStatus(
                    availability=availability,
                    enabled=self.enabled.get(adapter.name, False),
                    profile=getattr(adapter, "profile", None),
                )
                if check_health:
                    status = await self._health(adapter, status)
                found.append(status)
            return tuple(found)
        finally:
            for adapter in adapters:
                await adapter.aclose()

    async def _health(self, adapter: RetrievalAdapter, status: AdapterStatus) -> AdapterStatus:
        availability = status.availability
        if availability.browser_present is None:
            return _replace(status, health_detail=NOT_RUN_PLAIN)
        if not availability.browser_present:
            return _replace(status, healthy=False, health_detail=availability.reason or NOT_RUN_NO_BROWSER)
        async with self._health_lock:
            health = await adapter.health()
        return _replace(
            status, healthy=health.healthy, health_detail=health.detail, latency_ms=health.latency_ms
        )


def _replace(status: AdapterStatus, **changes: object) -> AdapterStatus:
    import dataclasses  # noqa: PLC0415 - local to keep the module's surface small

    return dataclasses.replace(status, **changes)  # type: ignore[arg-type]
