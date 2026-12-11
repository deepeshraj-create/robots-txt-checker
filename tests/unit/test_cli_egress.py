"""``robots-intel egress`` (ADR 0030): reports, never connects; exit 1 when not verified."""

from __future__ import annotations

import pytest

from robots_intel.domain.egress import TunnelInterface
from robots_intel.infrastructure.network.interfaces import SystemNetworkInterfaces
from robots_intel.interfaces.cli import main as cli

UP = (TunnelInterface("Local Area Connection", "TAP-Windows Adapter V9", up=True),)
DOWN = (TunnelInterface("Local Area Connection", "TAP-Windows Adapter V9", up=False),)


def answer(monkeypatch: pytest.MonkeyPatch, found: tuple[TunnelInterface, ...] | None) -> None:
    async def tunnels(_self: SystemNetworkInterfaces) -> tuple[TunnelInterface, ...] | None:
        return found

    monkeypatch.setattr(SystemNetworkInterfaces, "tunnels", tunnels)


def test_off_by_default_reports_and_exits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    answer(monkeypatch, DOWN)
    assert cli.main(["egress"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "egress: not_checked" in out
    assert "TAP-Windows Adapter V9): down" in out


def test_a_required_tunnel_that_is_down_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ROBOTS_INTEL__EGRESS__REQUIRE_TUNNEL", "true")
    answer(monkeypatch, DOWN)
    assert cli.main(["egress"]) == cli.EXIT_INCOMPLETE
    assert "egress: disconnected" in capsys.readouterr().out
    answer(monkeypatch, UP)
    assert cli.main(["egress"]) == cli.EXIT_OK


def test_unreadable_interfaces_are_said_so(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    answer(monkeypatch, None)
    assert cli.main(["egress"]) == cli.EXIT_OK
    assert "could not be read" in capsys.readouterr().out
    answer(monkeypatch, ())
    cli.main(["egress"])
    assert "none found" in capsys.readouterr().out
