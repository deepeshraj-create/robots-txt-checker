"""The browser itself: did it launch, load, crash, time out — and was it allowed?

``docs/AUDIT.md`` CF-27 and CF-28. The legacy agent spread this over
``browser/outcome.js`` (one outcome vocabulary for every adapter),
``diagnose/browser.js`` (a category summary) and ``browser/manager.js`` (the
operator allow-list). Here it is one pure module, because all three are
judgements about evidence an adapter already has.

What a browser outcome is *not* is a retrieval status. ``RetrievalStatus`` is
what the ladder acts on, and it describes the origin's answer. A crashed
browser, a browser that would not start and a host the operator never approved
are facts about *this system*: the origin said nothing, and recording any of
them as a transport failure would put words in its mouth. That is why
``BROWSER_CRASHED``, ``BROWSER_UNAVAILABLE`` and ``HOST_NOT_ALLOWED`` map to a
skipped rung in the ladder rather than to an attempt.

Every remediation here is about the browser or the configuration. None of them
proposes trying a different client after the origin refused, because the
ladder never does (``domain/status.py`` ``may_escalate``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum, unique
from typing import Final

from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.status import Confidence, EvidenceBasis, Severity

__all__ = [
    "MODULE",
    "BrowserOutcome",
    "BrowserVisit",
    "browser_findings",
    "classify_browser_failure",
    "host_allowed",
    "is_loopback_host",
    "normalise_allowed_hosts",
    "outcome_for_status",
]

MODULE: Final = "browser"
EVIDENCE_LIMIT: Final = 200


@unique
class BrowserOutcome(StrEnum):
    """What one browser visit came to, for every browser adapter alike."""

    OK = "ok"
    CHALLENGE = "challenge"
    ACCESS_RESTRICTED = "access_restricted"
    RATE_LIMITED = "rate_limited"
    SERVER_ERROR = "server_error"
    NOT_FOUND = "not_found"
    TIMEOUT = "timeout"
    NAVIGATION_ERROR = "navigation_error"
    BROWSER_CRASHED = "browser_crashed"
    BROWSER_UNAVAILABLE = "browser_unavailable"
    HOST_NOT_ALLOWED = "host_not_allowed"


OURS: Final = frozenset(
    {BrowserOutcome.BROWSER_CRASHED, BrowserOutcome.BROWSER_UNAVAILABLE, BrowserOutcome.HOST_NOT_ALLOWED}
)
"""Outcomes about this system, not about the origin. The origin said nothing."""

_STATUS_NOT_FOUND: Final = frozenset({404, 410})
_STATUS_REFUSED: Final = frozenset({401, 403, 451})
_STATUS_TOO_MANY_REQUESTS: Final = 429
_CLIENT_ERROR_FLOOR: Final = 400
_SERVER_ERROR_FLOOR: Final = 500


def outcome_for_status(status: int | None) -> BrowserOutcome:
    """The outcome a document status implies, before any challenge check.

    ``None`` — no document response at all — is a navigation error. A challenge
    is decided by ``challenges.py`` from the evidence, never from a status, so
    it is not returned here.
    """
    if status is None:
        return BrowserOutcome.NAVIGATION_ERROR
    if status == _STATUS_TOO_MANY_REQUESTS:
        return BrowserOutcome.RATE_LIMITED
    if status in _STATUS_NOT_FOUND:
        return BrowserOutcome.NOT_FOUND
    if status >= _SERVER_ERROR_FLOOR:
        return BrowserOutcome.SERVER_ERROR
    if status in _STATUS_REFUSED or status >= _CLIENT_ERROR_FLOOR:
        return BrowserOutcome.ACCESS_RESTRICTED
    return BrowserOutcome.OK


# Ordered: the first matching rule wins. A crash message often contains the
# word "closed", and a launch failure often mentions a timeout, so the more
# specific rules come first.
_FAILURE_RULES: Final[tuple[tuple[re.Pattern[str], BrowserOutcome], ...]] = (
    (
        re.compile(
            r"executable doesn't exist|failed to launch|browsertype\.launch|"
            r"side-by-side configuration|not installed|no such file or directory",
            re.IGNORECASE,
        ),
        BrowserOutcome.BROWSER_UNAVAILABLE,
    ),
    (
        re.compile(
            r"\btarget crashed\b|\bpage crashed\b|\bbrowser crashed\b|"
            r"target page, context or browser has been closed|"
            r"browser has been closed|browser has disconnected|\bsigsegv\b|\bsigkill\b",
            re.IGNORECASE,
        ),
        BrowserOutcome.BROWSER_CRASHED,
    ),
    (re.compile(r"\btimeout\b|\btimed out\b", re.IGNORECASE), BrowserOutcome.TIMEOUT),
    (re.compile(r"\bnet::ERR_[A-Z_]+\b|\bNS_ERROR_[A-Z_]+\b"), BrowserOutcome.NAVIGATION_ERROR),
)


def classify_browser_failure(message: str) -> BrowserOutcome:
    """Which kind of browser failure an error message describes.

    Playwright raises one ``Error`` type for everything, so the message is the
    evidence. Anything unrecognised is ``NAVIGATION_ERROR`` — the coarse
    answer — because claiming a crash or a broken install that the message
    does not show would send someone after the wrong problem.
    """
    for pattern, outcome in _FAILURE_RULES:
        if pattern.search(message):
            return outcome
    return BrowserOutcome.NAVIGATION_ERROR


# --------------------------------------------------------------------------- #
# The operator allow-list (CF-28)


_LOOPBACK_V4: Final = re.compile(r"^127(?:\.\d{1,3}){3}$")


def _bare(host: str) -> str:
    return host.strip().lower().removeprefix("[").removesuffix("]").rstrip(".")


def is_loopback_host(host: str) -> bool:
    """``localhost``, ``127.0.0.0/8`` or ``::1``, by name — no resolution.

    By name on purpose: this decides whether a browser may be pointed at the
    host at all, before anything resolves it. Whether the address is reachable
    is the SSRF guard's question, and it is asked separately.
    """
    bare = _bare(host)
    return bare in {"localhost", "::1"} or bool(_LOOPBACK_V4.match(bare))


def normalise_allowed_hosts(entries: tuple[str, ...] | list[str]) -> frozenset[str]:
    """Lower-case, bracket-free, trailing-dot-free entries; blanks dropped.

    An entry is ``host`` (any port) or ``host:port``. A scheme or a path is
    refused rather than stripped: an operator who wrote a URL meant something
    more specific than a host, and silently widening it to the host would
    approve more than they did.
    """
    out: set[str] = set()
    for raw in entries:
        entry = raw.strip()
        if not entry:
            continue
        if "/" in entry or "://" in entry:
            msg = f"an allowed-host entry is a host or host:port, not a URL (got {raw!r})"
            raise ValueError(msg)
        out.add(_bare(entry))
    return frozenset(out)


def host_allowed(host: str, port: int | None, allowed: frozenset[str] | None) -> bool:
    """May a browser rung be pointed at this host?

    * loopback is always allowed — it is where the self-test and the fixture
      servers live, and the SSRF guard still refuses it outside a test setup;
    * ``None`` means no list was configured for this rung, so any host;
    * otherwise the host, or ``host:port``, must be on the list.

    The list is the operator's own record. It is never taken from a request.
    """
    if is_loopback_host(host):
        return True
    if allowed is None:
        return True
    bare = _bare(host)
    return bare in allowed or (port is not None and f"{bare}:{port}" in allowed)


# --------------------------------------------------------------------------- #
# Findings for one visit, CF-27


@dataclass(frozen=True, slots=True)
class BrowserVisit:
    """What a browser adapter recorded about one visit.

    ``adapter_version`` is this tree's adapter version and ``browser_version``
    the engine's own; both are reported because "which Chromium" and "which
    version of our handler" are different questions after a regression.
    """

    adapter: str
    outcome: BrowserOutcome
    adapter_version: str | None = None
    browser_version: str | None = None
    http_status: int | None = None
    error: str | None = None
    elapsed_ms: float | None = None
    redirect_count: int = 0
    aborted_requests: int = 0


_REMEDIATION: Final[dict[BrowserOutcome, str]] = {
    BrowserOutcome.BROWSER_UNAVAILABLE: (
        "Install or repair the browser for this rung (see `robots-intel adapters`), or disable the rung. "
        "The origin was not contacted."
    ),
    BrowserOutcome.BROWSER_CRASHED: (
        "Retry the origin later; if the crash repeats, report the browser build. "
        "This is a fault in the browser, not an answer from the origin."
    ),
    BrowserOutcome.HOST_NOT_ALLOWED: (
        "retrieval.browser_allowed_hosts limits the browser rungs to the hosts it names. Add this host only "
        "if the operator wants a browser to be used for it. "
        "No request was made."
    ),
    BrowserOutcome.TIMEOUT: "Retry later at the normal interval. Do not shorten the interval to compensate.",
    BrowserOutcome.NAVIGATION_ERROR: "See the network and TLS findings for the layer that failed.",
}

_SUMMARY: Final[dict[BrowserOutcome, str]] = {
    BrowserOutcome.OK: "The browser loaded the document.",
    BrowserOutcome.CHALLENGE: "The browser met a challenge and stopped without interacting.",
    BrowserOutcome.ACCESS_RESTRICTED: "The browser worked; the origin refused the request.",
    BrowserOutcome.RATE_LIMITED: "The browser worked; the origin asked for fewer requests.",
    BrowserOutcome.SERVER_ERROR: "The browser worked; the origin answered with a server error.",
    BrowserOutcome.NOT_FOUND: "The browser worked; the origin publishes no robots.txt.",
    BrowserOutcome.TIMEOUT: "The document did not finish loading in time.",
    BrowserOutcome.NAVIGATION_ERROR: "Navigation failed before a document arrived.",
    BrowserOutcome.BROWSER_CRASHED: "The browser process stopped unexpectedly.",
    BrowserOutcome.BROWSER_UNAVAILABLE: "The browser could not be started.",
    BrowserOutcome.HOST_NOT_ALLOWED: (
        "The host is not on the operator's browser allow-list; nothing was requested."
    ),
}

_SEVERITY: Final[dict[BrowserOutcome, Severity]] = {
    BrowserOutcome.OK: Severity.INFO,
    BrowserOutcome.NOT_FOUND: Severity.INFO,
    BrowserOutcome.HOST_NOT_ALLOWED: Severity.INFO,
    BrowserOutcome.CHALLENGE: Severity.WARNING,
    BrowserOutcome.ACCESS_RESTRICTED: Severity.WARNING,
    BrowserOutcome.RATE_LIMITED: Severity.WARNING,
    BrowserOutcome.TIMEOUT: Severity.WARNING,
    BrowserOutcome.SERVER_ERROR: Severity.WARNING,
    BrowserOutcome.NAVIGATION_ERROR: Severity.ERROR,
    BrowserOutcome.BROWSER_CRASHED: Severity.ERROR,
    BrowserOutcome.BROWSER_UNAVAILABLE: Severity.ERROR,
}
"""``HOST_NOT_ALLOWED`` is INFO: the configuration did what the operator asked."""


def _clip(text: str) -> str:
    return text if len(text) <= EVIDENCE_LIMIT else text[: EVIDENCE_LIMIT - 1] + "…"


def browser_findings(visit: BrowserVisit) -> tuple[Finding, ...]:
    """One finding for the outcome, carrying adapter and version, plus one per extra fact."""
    adapter_part = f"adapter {visit.adapter_version}" if visit.adapter_version else None
    identity = " ".join(part for part in (visit.adapter, visit.browser_version, adapter_part) if part)
    detail = [identity, f"outcome {visit.outcome.value}"]
    if visit.http_status is not None:
        detail.append(f"HTTP {visit.http_status}")
    if visit.elapsed_ms is not None:
        detail.append(f"{visit.elapsed_ms:.0f} ms")
    if visit.error:
        detail.append(visit.error)

    ours = visit.outcome in OURS
    findings = [
        Finding(
            module=MODULE,
            code=f"browser_{visit.outcome.value}",
            severity=_SEVERITY[visit.outcome],
            confidence=Confidence.CONFIRMED if ours else Confidence.INDICATED,
            basis=EvidenceBasis.OUR_OWN_BEHAVIOUR if ours else EvidenceBasis.ADAPTER_ERROR,
            summary=_SUMMARY[visit.outcome],
            evidence=_clip("; ".join(detail)),
            remediation=_REMEDIATION.get(visit.outcome),
        )
    ]
    if visit.redirect_count:
        findings.append(
            Finding(
                module=MODULE,
                code="browser_redirects_checked",
                severity=Severity.INFO,
                confidence=Confidence.CONFIRMED,
                basis=EvidenceBasis.OUR_OWN_BEHAVIOUR,
                summary="Every redirect was checked hop by hop before it was requested.",
                evidence=f"{visit.redirect_count} hop(s)",
            )
        )
    if visit.aborted_requests:
        findings.append(
            Finding(
                module=MODULE,
                code="browser_requests_aborted",
                severity=Severity.INFO,
                confidence=Confidence.CONFIRMED,
                basis=EvidenceBasis.OUR_OWN_BEHAVIOUR,
                summary="The rendered document asked for more; every such request was aborted unsent.",
                evidence=f"{visit.aborted_requests} request(s) aborted",
            )
        )
    return tuple(findings)
