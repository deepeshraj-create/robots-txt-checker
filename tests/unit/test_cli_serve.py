"""Open issue 46, layer 2: ``robots-intel serve`` binds only the validated ``server.host``.

``uvicorn.run`` is replaced by a recorder, so no socket is opened. A non-loopback host
without ``allow_remote_bind`` and a key is refused by the settings validator *before*
uvicorn is called, and there is no ``--host`` flag to bypass the validated setting.
"""

from __future__ import annotations

from typing import Any

import pytest
import uvicorn

from robots_intel.interfaces.cli import main as cli

KEY = "k3y-for-tests-only-" + "Z7cV2nB5mQ8xL1pR4tY6wK9s"  # pragma: allowlist secret


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    recorded: list[dict[str, Any]] = []

    def fake_run(app: str, **kwargs: Any) -> None:
        recorded.append({"app": app, **kwargs})

    monkeypatch.setattr(uvicorn, "run", fake_run)
    for name in ("HOST", "PORT", "API_KEY", "ALLOW_REMOTE_BIND"):
        monkeypatch.delenv(f"ROBOTS_INTEL__SERVER__{name}", raising=False)
    return recorded


def test_serve_binds_loopback_by_default(calls: list[dict[str, Any]]) -> None:
    assert cli.main(["serve"]) == 0
    assert len(calls) == 1
    call = calls[0]
    assert call["app"] == "robots_intel.interfaces.api.app:create_app"
    assert call["factory"] is True
    assert call["host"] == "127.0.0.1"
    assert call["port"] == 8000
    assert call["reload"] is False
    # Issue 46: uvicorn's proxy-header middleware would let a trusted peer's X-Forwarded-For
    # rewrite the client address the remote-access guard checks. Off, always.
    assert call["proxy_headers"] is False
    assert call["server_header"] is False


def test_serve_uses_the_configured_port_and_reload(
    calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ROBOTS_INTEL__SERVER__PORT", "8123")
    assert cli.main(["serve", "--reload"]) == 0
    assert calls[0]["port"] == 8123
    assert calls[0]["reload"] is True


def test_serve_refuses_a_remote_host_without_a_key(
    calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ROBOTS_INTEL__SERVER__HOST", "0.0.0.0")  # noqa: S104 - refused, never bound
    assert cli.main(["serve"]) == cli.EXIT_CONFIGURATION
    assert calls == []
    assert "allow_remote_bind" in capsys.readouterr().err


def test_serve_refuses_a_remote_host_with_a_key_but_no_allow(
    calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ROBOTS_INTEL__SERVER__HOST", "0.0.0.0")  # noqa: S104 - refused, never bound
    monkeypatch.setenv("ROBOTS_INTEL__SERVER__API_KEY", KEY)
    assert cli.main(["serve"]) == cli.EXIT_CONFIGURATION
    assert calls == []


def test_serve_refuses_a_remote_host_with_allow_but_no_key(
    calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ROBOTS_INTEL__SERVER__HOST", "0.0.0.0")  # noqa: S104 - refused, never bound
    monkeypatch.setenv("ROBOTS_INTEL__SERVER__ALLOW_REMOTE_BIND", "true")
    assert cli.main(["serve"]) == cli.EXIT_CONFIGURATION
    assert calls == []


def test_serve_binds_a_remote_host_only_when_fully_configured(
    calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ROBOTS_INTEL__SERVER__HOST", "0.0.0.0")  # noqa: S104 - recorded, never bound
    monkeypatch.setenv("ROBOTS_INTEL__SERVER__API_KEY", KEY)
    monkeypatch.setenv("ROBOTS_INTEL__SERVER__ALLOW_REMOTE_BIND", "true")
    assert cli.main(["serve"]) == 0
    assert calls[0]["host"] == "0.0.0.0"  # noqa: S104


@pytest.mark.parametrize("flag", ["--host", "--bind"])
def test_serve_has_no_host_flag(calls: list[dict[str, Any]], flag: str) -> None:
    with pytest.raises(SystemExit) as raised:
        cli.main(["serve", flag, "0.0.0.0"])  # noqa: S104 - must be rejected by argparse
    assert raised.value.code == 2
    assert calls == []
