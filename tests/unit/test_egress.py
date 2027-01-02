"""ADR 0030: the egress-region check. Pure verdicts, the adapter parser, settings, the use case.

Everything here is local: the IP provider and the interfaces are fakes, and the one test of
the real adapter only reads this machine's adapter list (Windows), never the network.
"""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from robots_intel.application.ports.ip import IpLookup
from robots_intel.application.use_cases.check_egress import CheckEgress
from robots_intel.config import Settings
from robots_intel.domain.diagnostics.ip import IpRecord
from robots_intel.domain.egress import EgressStatus, TunnelInterface, assess_egress, is_tunnel
from robots_intel.infrastructure.network.interfaces import SystemNetworkInterfaces, parse_adapters

UP = (TunnelInterface("Local Area Connection", "TAP-Windows Adapter V9", up=True),)
DOWN = (TunnelInterface("Local Area Connection", "TAP-Windows Adapter V9", up=False),)


def verdict(**changes: object) -> EgressStatus:
    facts: dict[str, object] = {
        "required_country": "US",
        "require_tunnel": True,
        "tunnels": UP,
        "egress_ip": "198.51.100.7",
        "observed_country": "us",
    }
    facts.update(changes)
    return assess_egress(**facts).status  # type: ignore[arg-type]


def test_the_verdict_table() -> None:
    assert verdict() is EgressStatus.VERIFIED
    assert verdict(required_country=None, require_tunnel=False) is EgressStatus.NOT_CHECKED
    assert verdict(tunnels=DOWN) is EgressStatus.DISCONNECTED
    assert verdict(tunnels=()) is EgressStatus.DISCONNECTED
    assert verdict(tunnels=None) is EgressStatus.UNKNOWN
    assert verdict(observed_country="DE") is EgressStatus.MISMATCH
    assert verdict(observed_country=None) is EgressStatus.UNKNOWN
    assert verdict(egress_ip=None) is EgressStatus.UNKNOWN
    assert verdict(required_country=None) is EgressStatus.VERIFIED, "tunnel only"
    assert verdict(require_tunnel=False, tunnels=None) is EgressStatus.VERIFIED, "country only"


def test_only_verified_or_not_checked_allows_requests_and_the_record_has_no_address() -> None:
    allowed = assess_egress(
        required_country="us",
        require_tunnel=False,
        tunnels=None,
        egress_ip="198.51.100.7",
        observed_country="US",
    )
    assert allowed.allows_requests
    record = allowed.as_record()
    assert record["required_country"] == "US"
    assert "198.51.100.7" not in json.dumps(record)
    refused = assess_egress(
        required_country="US",
        require_tunnel=False,
        tunnels=None,
        egress_ip="198.51.100.7",
        observed_country=None,
        lookup_error="provider timed out",
    )
    assert not refused.allows_requests
    assert "provider timed out" in refused.reason


@pytest.mark.parametrize(
    ("name", "description", "tunnel"),
    [
        ("Local Area Connection", "TAP-Windows Adapter V9", True),
        ("wg0", "WireGuard Tunnel", True),
        ("x", "Wintun Userspace Tunnel", True),
        ("Wi-Fi", "MediaTek MT7921 Wi-Fi 6 802.11ax PCIe Adapter", False),
        ("vEthernet (WSL)", "Hyper-V Virtual Ethernet Adapter", False),
        ("Teredo Tunneling Pseudo-Interface", "", False),
        ("isatap.local", "Microsoft ISATAP Adapter", False),
    ],
)
def test_tunnel_markers(name: str, description: str, tunnel: bool) -> None:
    assert is_tunnel(name, description) is tunnel


def test_get_netadapter_json_is_parsed_whether_one_object_or_a_list() -> None:
    many = json.dumps(
        [
            {"Name": "Wi-Fi", "InterfaceDescription": "MediaTek Wi-Fi", "Status": "Up"},
            {
                "Name": "Local Area Connection",
                "InterfaceDescription": "TAP-Windows Adapter V9",
                "Status": "Up",
            },
        ]
    )
    assert parse_adapters(many) == UP
    one = json.dumps(
        {"Name": "LAC", "InterfaceDescription": "TAP-Windows Adapter V9", "Status": "Disconnected"}
    )
    assert parse_adapters(one) == (TunnelInterface("LAC", "TAP-Windows Adapter V9", up=False),)
    assert parse_adapters("") == ()
    assert parse_adapters("[1, null]") == ()


@pytest.mark.skipif(sys.platform != "win32", reason="Get-NetAdapter is Windows only")
async def test_the_system_adapter_reads_this_machine_and_changes_nothing() -> None:
    found = await SystemNetworkInterfaces().tunnels()
    assert found is None or all(isinstance(t, TunnelInterface) for t in found)


@pytest.mark.skipif(sys.platform != "win32", reason="Get-NetAdapter is Windows only")
async def test_a_slow_adapter_command_is_ended_not_left_running(monkeypatch: pytest.MonkeyPatch) -> None:
    """On a busy machine PowerShell outlived the timeout, and its open pipe failed a later test."""
    started: list[asyncio.subprocess.Process] = []
    start = asyncio.create_subprocess_exec

    async def recorded(*args: str, **kwargs: Any) -> asyncio.subprocess.Process:
        process = await start(*args, **kwargs)
        started.append(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", recorded)
    assert await SystemNetworkInterfaces(timeout_seconds=0.001).tunnels() is None
    assert [process.returncode is not None for process in started] == [True]


async def test_the_system_adapter_cannot_tell_without_a_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: None)
    if sys.platform == "win32":
        assert await SystemNetworkInterfaces().tunnels() is None
    monkeypatch.setattr("sys.platform", "linux")
    assert await SystemNetworkInterfaces().tunnels() is None


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #


def test_egress_is_off_by_default() -> None:
    settings = Settings()
    assert settings.egress.required_country is None
    assert settings.egress.require_tunnel is False


def test_a_required_country_must_be_alpha_2_and_checkable(tmp_path: object) -> None:
    with pytest.raises(ValidationError, match="alpha-2"):
        Settings(egress={"required_country": "USA"})  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match=r"needs diagnostics\.egress_ip"):
        Settings(egress={"required_country": "us"})  # type: ignore[arg-type]
    settings = Settings(
        egress={"required_country": "us"},  # type: ignore[arg-type]
        diagnostics={
            "egress_ip": "198.51.100.7",
            "ip_intel_provider": "mock",
            "ip_intel_mock_file": "x.json",
        },  # type: ignore[arg-type]
    )
    assert settings.egress.required_country == "US"
    assert Settings(egress={"require_tunnel": True}).egress.require_tunnel  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# The use case
# --------------------------------------------------------------------------- #


@dataclass
class FakeInterfaces:
    answer: tuple[TunnelInterface, ...] | None = UP
    calls: int = 0

    async def tunnels(self) -> tuple[TunnelInterface, ...] | None:
        self.calls += 1
        return self.answer


@dataclass
class FakeIp:
    country: str | None = "US"
    asked: list[str] = field(default_factory=list)

    @property
    def provider(self) -> str:
        return "mock"

    async def lookup(self, ip: str) -> IpLookup:
        self.asked.append(ip)
        if self.country is None:
            return IpLookup(provider="mock", source="fake", error="no answer")
        return IpLookup(provider="mock", source="fake", record=IpRecord(country=self.country))

    async def aclose(self) -> None:
        return None


@dataclass
class Clock:
    at: datetime = datetime(2026, 12, 10, tzinfo=UTC)

    def now(self) -> datetime:
        return self.at

    async def sleep(self, seconds: float) -> None:  # pragma: no cover - never waited on here
        self.at += timedelta(seconds=seconds)


def check(interfaces: FakeInterfaces, ip: FakeIp, clock: Clock, **changes: object) -> CheckEgress:
    return CheckEgress(
        interfaces=interfaces,
        ip_intelligence=ip,
        clock=clock,
        required_country=str(changes.get("required_country", "US")),
        require_tunnel=bool(changes.get("require_tunnel", True)),
        egress_ip="198.51.100.7",
        cache_seconds=30,
    )


async def test_the_check_asks_about_the_configured_address_only_and_caches() -> None:
    interfaces, ip, clock = FakeInterfaces(), FakeIp(), Clock()
    egress = check(interfaces, ip, clock)
    assert (await egress()).status is EgressStatus.VERIFIED
    assert ip.asked == ["198.51.100.7"], "the configured address, never a discovered one"
    interfaces.answer = DOWN
    assert (await egress()).status is EgressStatus.VERIFIED, "cached for cache_seconds"
    assert (await egress(fresh=True)).status is EgressStatus.DISCONNECTED
    interfaces.answer = UP
    clock.at += timedelta(seconds=31)
    assert (await egress()).status is EgressStatus.VERIFIED
    ip.country = "DE"
    assert (await egress(fresh=True)).status is EgressStatus.MISMATCH
    ip.country = None
    unknown = await egress(fresh=True)
    assert unknown.status is EgressStatus.UNKNOWN
    assert "no answer" in unknown.reason


async def test_an_unconfigured_check_still_reports_interfaces_when_asked_fresh() -> None:
    interfaces = FakeInterfaces()
    egress = CheckEgress(interfaces=interfaces, ip_intelligence=FakeIp(), clock=Clock())
    assert not egress.enabled
    assert (await egress()).tunnels is None
    report = await egress(fresh=True)
    assert report.status is EgressStatus.NOT_CHECKED
    assert report.tunnel_up is True
