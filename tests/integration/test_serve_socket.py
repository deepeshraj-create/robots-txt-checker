"""Open issue 46: ``robots-intel serve`` really binds loopback and answers there.

The one test that opens a real socket for the issue: a child process runs
``serve`` on an ephemeral loopback port with a scratch database, and the test asks
``/healthz`` over TCP from 127.0.0.1. Nothing binds a non-loopback interface.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.slow

START = "from robots_intel.interfaces.cli.main import main; raise SystemExit(main(['serve']))"


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _non_loopback_ipv4() -> list[str]:
    """This machine's own IPv4 addresses other than loopback, read locally (nothing is sent)."""
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return []
    return sorted({str(info[4][0]) for info in infos if not str(info[4][0]).startswith("127.")})


def _accepts(address: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(2)
        return probe.connect_ex((address, port)) == 0


def _scratch_env(tmp_path: Path, port: int) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("ROBOTS_INTEL__SERVER__")}
    env.update(
        {
            "ROBOTS_INTEL__SERVER__PORT": str(port),
            "ROBOTS_INTEL__SERVER__RUN_WORKER": "false",
            "ROBOTS_INTEL__DATABASE__URL": f"sqlite+aiosqlite:///{(tmp_path / 'serve.db').as_posix()}",
        }
    )
    return env


def test_serve_refuses_the_unspecified_address_and_binds_nothing(tmp_path: Path) -> None:
    """``0.0.0.0`` through the environment, with no ``allow_remote_bind`` and no key: the process
    exits with an error before uvicorn starts, and nothing listens on the port (issue 46)."""
    port = _free_loopback_port()
    env = _scratch_env(tmp_path, port)
    env["ROBOTS_INTEL__SERVER__HOST"] = "0.0.0.0"  # noqa: S104 - refused, never bound
    child = subprocess.run(  # noqa: S603 - our own interpreter and a fixed argument list
        [sys.executable, "-c", START], cwd=tmp_path, env=env, capture_output=True, timeout=60, check=False
    )
    assert child.returncode != 0
    assert "allow_remote_bind" in (child.stdout + child.stderr).decode("utf-8", "replace")
    assert not _accepts("127.0.0.1", port)
    for address in _non_loopback_ipv4():
        assert not _accepts(address, port), address


def test_serve_binds_loopback_and_answers_healthz(tmp_path: Path) -> None:
    """Also proves X-Forwarded-For is ignored on the real socket: with uvicorn's proxy headers
    on and ``FORWARDED_ALLOW_IPS=*``, a loopback request claiming to be 203.0.113.9 would be
    rewritten to that client and refused 403. ``serve`` turns proxy headers off, so it is 200."""
    port = _free_loopback_port()
    env = {key: value for key, value in os.environ.items() if not key.startswith("ROBOTS_INTEL__SERVER__")}
    env.update(
        {
            "ROBOTS_INTEL__SERVER__PORT": str(port),
            "ROBOTS_INTEL__SERVER__RUN_WORKER": "false",
            "FORWARDED_ALLOW_IPS": "*",
            "ROBOTS_INTEL__DATABASE__URL": f"sqlite+aiosqlite:///{(tmp_path / 'serve.db').as_posix()}",
        }
    )
    child = subprocess.Popen(  # noqa: S603 - our own interpreter and a fixed argument list
        [sys.executable, "-c", START],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 60
        response: httpx.Response | None = None
        while time.monotonic() < deadline and child.poll() is None:
            try:
                response = httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=2)
                break
            except httpx.TransportError:
                time.sleep(0.25)
        assert child.poll() is None, child.stdout.read().decode("utf-8", "replace") if child.stdout else ""
        assert response is not None, "serve did not answer within 60 s"
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        spoofed = httpx.get(
            f"http://127.0.0.1:{port}/healthz", headers={"X-Forwarded-For": "203.0.113.9"}, timeout=5
        )
        assert spoofed.status_code == 200, "X-Forwarded-For changed the client the guard saw"
        assert "server" not in spoofed.headers
        # The real socket: none of this machine's other interfaces accepts a connection.
        for address in _non_loopback_ipv4():
            assert not _accepts(address, port), f"{address}:{port} accepted a connection"
    finally:
        child.terminate()
        try:
            child.wait(timeout=15)
        except subprocess.TimeoutExpired:  # pragma: no cover - defensive
            child.kill()
            child.wait(timeout=15)
        if child.stdout:
            child.stdout.close()
