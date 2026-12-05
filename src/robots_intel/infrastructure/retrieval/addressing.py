"""Splitting a URL and asking the guard about it, once for every adapter.

Three small functions, shared for the same reason ``evidence.py`` exists: each
adapter has to turn a URL into a host and a port, ask the SSRF guard which
addresses that host may be reached at, and report which addresses the guard
allowed. Four private copies would be four chances for one of them to quietly
stop asking, and the no-crawl suite would still pass.

They are not in ``evidence.py`` because that module deliberately knows nothing
about the guard: what counts as an approved address is the guard's business,
and the execution builder should not have to know the guard exists.
"""

from __future__ import annotations

from typing import Final
from urllib.parse import urlsplit

from robots_intel.infrastructure.network.ssrf import SsrfGuard

__all__ = ["approve_host", "approved_addresses", "host_and_port"]

HTTP_PORT: Final = 80
HTTPS_PORT: Final = 443


def host_and_port(url: str) -> tuple[str, int | None]:
    """The host and the port that will actually be connected to.

    The scheme's default port is filled in rather than left as ``None``: the
    guard refuses unprivileged ports, and "no port given" is not a port.
    """
    split = urlsplit(url)
    host = split.hostname or ""
    port = split.port
    if port is None:
        port = HTTPS_PORT if split.scheme == "https" else HTTP_PORT
    return host, port


def approve_host(guard: SsrfGuard, host: str, port: int | None) -> tuple[str, ...]:
    """Which addresses may this host be reached at? Raises if none may.

    An IP literal is checked as a literal rather than resolved. Handing ``::1``
    to a resolver is how a guard ends up approving an address it never looked
    at.
    """
    if host.startswith("[") or ":" in host:
        return guard.check_literal(host.strip("[]"), port=port)
    return guard.resolve_and_check(host, port=port)


def approved_addresses(guard: SsrfGuard) -> tuple[str, ...]:
    """Every address this attempt's guard allowed, in the order it allowed them.

    The fallback for ``resolved_ips`` when no hop recorded one — a refusal
    before the first socket, for instance.
    """
    return tuple(decision.address for decision in guard.decisions if decision.allowed)
