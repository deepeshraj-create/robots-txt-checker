"""Tunnel interfaces, from the operating system's own adapter list (ADR 0030).

Windows only: ``Get-NetAdapter`` through a fixed PowerShell command with no input
from a request, a file or a setting. It reads; it changes nothing. Elsewhere the
answer is ``None`` ("cannot tell"), which a required tunnel treats as not verified.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import shutil
import sys
from dataclasses import dataclass
from typing import Any

from robots_intel.domain.egress import TunnelInterface, is_tunnel

__all__ = ["SystemNetworkInterfaces", "parse_adapters"]

_COMMAND = (
    "Get-NetAdapter -IncludeHidden | Select-Object Name,InterfaceDescription,Status "
    "| ConvertTo-Json -Compress"
)


def parse_adapters(text: str) -> tuple[TunnelInterface, ...]:
    """``Get-NetAdapter`` JSON (an object or a list) to the tunnel interfaces in it."""
    if not text.strip():
        return ()
    data: Any = json.loads(text)
    items = data if isinstance(data, list) else [data]
    found: list[TunnelInterface] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("Name") or "")
        description = str(item.get("InterfaceDescription") or "")
        if is_tunnel(name, description):
            found.append(TunnelInterface(name=name, description=description, up=item.get("Status") == "Up"))
    return tuple(found)


@dataclass(slots=True)
class SystemNetworkInterfaces:
    timeout_seconds: float = 10.0

    async def tunnels(self) -> tuple[TunnelInterface, ...] | None:
        # Through a variable: mypy evaluates ``sys.platform`` itself, and on Linux it would report
        # everything below a direct comparison as unreachable instead of checking it.
        platform: str = sys.platform
        if platform != "win32":
            return None
        shell = shutil.which("powershell") or shutil.which("pwsh")
        if shell is None:
            return None
        try:
            process = await asyncio.create_subprocess_exec(
                shell,
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                _COMMAND,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                out, _ = await asyncio.wait_for(process.communicate(), self.timeout_seconds)
            finally:
                # Out of time or cancelled: end the command and read its pipe to the end, or both
                # stay open after this call has given up on them.
                if process.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        process.kill()
                    await process.communicate()
        except (OSError, TimeoutError):
            return None
        if process.returncode != 0:
            return None
        try:
            return parse_adapters(out.decode("utf-8", errors="replace"))
        except ValueError:
            return None
