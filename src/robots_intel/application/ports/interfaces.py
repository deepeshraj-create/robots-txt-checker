"""The machine's network interfaces, read for tunnel detection only (ADR 0030)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from robots_intel.domain.egress import TunnelInterface

__all__ = ["NetworkInterfaces"]


@runtime_checkable
class NetworkInterfaces(Protocol):
    async def tunnels(self) -> tuple[TunnelInterface, ...] | None:
        """The VPN tunnel interfaces present, up or not. ``None``: cannot tell here.

        Reads local state only. Never connects, disconnects or configures anything.
        """
        ...
