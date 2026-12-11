"""Check the egress region before a run and before each queued origin (ADR 0030)."""

from __future__ import annotations

from dataclasses import dataclass, field

from robots_intel.application.ports.interfaces import NetworkInterfaces
from robots_intel.application.ports.ip import IpIntelligence
from robots_intel.application.ports.system import Clock
from robots_intel.domain.egress import EgressAssessment, assess_egress

__all__ = ["CheckEgress"]


@dataclass(slots=True)
class CheckEgress:
    """Reads the tunnel interfaces and asks the IP provider about the configured address.

    Cached for ``cache_seconds`` so a run of many origins does not ask once per origin;
    ``fresh=True`` (the pre-run check, the CLI) always asks again.
    """

    interfaces: NetworkInterfaces
    ip_intelligence: IpIntelligence
    clock: Clock
    required_country: str | None = None
    require_tunnel: bool = False
    egress_ip: str | None = None
    cache_seconds: float = 30.0
    _last: tuple[float, EgressAssessment] | None = field(default=None, repr=False)

    @property
    def enabled(self) -> bool:
        return self.required_country is not None or self.require_tunnel

    async def __call__(self, *, fresh: bool = False) -> EgressAssessment:
        now = self.clock.now().timestamp()
        if not fresh and self._last is not None and now - self._last[0] < self.cache_seconds:
            return self._last[1]
        # Read when a check is required, and on a fresh report so the operator sees them.
        tunnels = await self.interfaces.tunnels() if self.enabled or fresh else None
        observed: str | None = None
        error: str | None = None
        if self.required_country is not None and self.egress_ip is not None:
            lookup = await self.ip_intelligence.lookup(self.egress_ip)
            if lookup.record is not None:
                observed = lookup.record.country
            else:
                error = lookup.error
        assessment = assess_egress(
            required_country=self.required_country,
            require_tunnel=self.require_tunnel,
            tunnels=tunnels,
            egress_ip=self.egress_ip,
            observed_country=observed,
            provider=self.ip_intelligence.provider,
            lookup_error=error,
        )
        self._last = (now, assessment)
        return assessment
