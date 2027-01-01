"""The parts of an attempt's evidence that do not depend on the client.

Four adapters produce an ``AdapterExecution``, and the port promises they are
"identical in shape whichever adapter produced it, so attempts are comparable,
the benchmark is fair, and a report can explain any outcome without knowing
which client was used". Four copies of the classifier would make that promise
false within a release: one of them would start treating a 403 with a
``cf-mitigated`` header differently from the others, the benchmark would
compare adapters on their classifiers rather than on their reach, and nobody
would notice because each copy's own tests would pass.

So the classification, the challenge detection, the header redaction and the
record assembly live here once, parameterised by the two things that genuinely
differ — the adapter's version and its single fixed profile — and every adapter
imports them. What stays in an adapter module is only what is specific to its
client: how a request is made, how a redirect is driven, how TLS details are
read off the socket.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from robots_intel.application.ports.retrieval import (
    AdapterExecution,
    ContentValidation,
    RawBody,
    RedirectHop,
    TimingBreakdown,
    TlsInfo,
)
from robots_intel.domain.diagnostics.challenges import CONFIRMING_HEADER, confirms_challenge
from robots_intel.domain.diagnostics.http_headers import parse_retry_after
from robots_intel.domain.robots.models import MAX_ROBOTS_BYTES
from robots_intel.domain.robots.validation import ContentClassification
from robots_intel.domain.status import AdapterName, RetrievalStatus
from robots_intel.infrastructure.observability.logging import get_logger

__all__ = [
    "CHALLENGE_BODY_MARKERS",
    "CHALLENGE_HEADERS",
    "CHALLENGE_STATUSES",
    "DENIED",
    "NOT_FOUND",
    "REDIRECT_STATUSES",
    "SENSITIVE_HEADERS",
    "TOO_MANY_REQUESTS",
    "ExecutionBuilder",
    "classify_outcome",
    "confirmed_challenge",
    "detect_challenge",
    "digest_body",
    "error_text",
    "needs_whole_body",
    "redact_cookie",
    "redact_header_pairs",
    "retry_after_seconds",
]

REDIRECT_STATUSES: Final = frozenset({301, 302, 303, 307, 308})
CLIENT_ERROR_FLOOR: Final = 400
SERVER_ERROR_FLOOR: Final = 500
SUCCESS_FLOOR: Final = 200
REDIRECT_FLOOR: Final = 300
NOT_FOUND: Final = frozenset({404, 410})
DENIED: Final = frozenset({401, 403, 407, 451})
TOO_MANY_REQUESTS: Final = 429
CHALLENGE_STATUSES: Final = frozenset({403, 429, 503})

SENSITIVE_HEADERS: Final = frozenset({"set-cookie", "cookie", "authorization", "proxy-authorization"})

CHALLENGE_HEADERS: Final = frozenset({"cf-mitigated", "x-datadome", "x-iinfo"})
"""Headers that only appear when an interstitial was served.

``cf-mitigated`` is the only one Cloudflare documents as unambiguous, which is
why a match here is treated as conclusive and everything else needs the body
too (``docs/AUDIT.md`` CF-01 keeps that discipline).
"""

CHALLENGE_BODY_MARKERS: Final[tuple[bytes, ...]] = (
    b"just a moment",
    b"challenge-running",
    b"cf-challenge",
    b"/cdn-cgi/challenge-platform/",
    b"challenges.cloudflare.com/turnstile",
    b"enable javascript and cookies to continue",
    b"checking your browser before accessing",
    b"__cf_chl_",
    b"ddm-captcha",
    b"_imperva_",
)
"""Markers an interstitial carries in its own body.

Checked only in the first 8 KiB, and only as a fallback when no challenge
header was sent. Matching further into a document would start matching the
*content* of pages that merely discuss challenges.
"""

_logger = get_logger(__name__)


def digest_body(content: bytes, *, truncated: bool, declared_length: int | None) -> RawBody:
    """Content-address the bytes exactly as they will be stored (ADR 0007)."""
    return RawBody(
        content=content,
        sha256=hashlib.sha256(content).hexdigest(),
        truncated=truncated,
        declared_length=declared_length,
    )


def error_text(error: BaseException) -> str:
    """The error's own message, without the call log Playwright appends to it.

    The log lists every response header, cookie values included, so it must not reach stored
    evidence. Nor may a failure be classified from it: ``keep-alive: timeout=5`` is not a timeout.
    """
    return str(error).partition("\nCall log:")[0].strip()


@dataclass(slots=True)
class ExecutionBuilder:
    """Accumulates one attempt's evidence.

    Separate from the adapters so that every success path and every failure
    path produces the same record shape. Twenty places constructing an
    ``AdapterExecution`` by hand is how one of them ends up missing the
    redirect chain — and the one that does will be a failure path, because
    those are the ones nobody looks at.

    ``aborted_requests`` is empty for the HTTP clients and populated by the
    browser adapters, where it is itself evidence: it is the list of URLs the
    page *would* have fetched had interception not stopped it.
    """

    adapter: AdapterName
    adapter_version: str
    profile: str
    requested_url: str
    started_at: datetime
    started: float
    user_agent: str = ""
    """The identity this attempt sent, so every log line names both the adapter and the bot."""
    hops: list[RedirectHop] = field(default_factory=list)
    addresses: list[str] = field(default_factory=list)
    aborted: list[str] = field(default_factory=list)

    def note_addresses(self, pinned: Iterable[str]) -> None:
        for address in pinned:
            if address not in self.addresses:
                self.addresses.append(address)

    def note_aborted(self, url: str) -> None:
        """Record a request interception stopped. Order and repeats are kept.

        Not deduplicated: a page asking for the same subresource five times is
        a different fact from asking once, and the count is part of what the
        no-crawl report shows.
        """
        self.aborted.append(url)

    def add_hop(
        self,
        *,
        index: int,
        url: str,
        status: int,
        location: str | None,
        headers: tuple[tuple[str, str], ...],
        resolved_ip: str | None,
        elapsed_ms: float,
    ) -> None:
        """Record a hop that both guards approved.

        ``policy_checked`` and ``ssrf_checked`` default to ``True`` on
        ``RedirectHop`` and are correct here because this method is only
        reachable after both checks ran. Tests assert both flags on every hop
        of every successful chain, per adapter.
        """
        self.hops.append(
            RedirectHop(
                index=index,
                url=url,
                status=status,
                location=location,
                headers=headers,
                resolved_ip=resolved_ip,
                elapsed_ms=elapsed_ms,
            )
        )

    def refused(
        self,
        finished_at: datetime,
        status: RetrievalStatus,
        error: Exception,
        *,
        addresses: Iterable[str] = (),
        http_status: int | None = None,
        headers: tuple[tuple[str, str], ...] = (),
        final_url: str | None = None,
        ttfb_ms: float | None = None,
    ) -> AdapterExecution:
        """A failure, recorded with the same fields a success would carry.

        ``http_status``, ``headers``, ``final_url`` and ``ttfb_ms`` are given when the status
        line and headers did arrive and only the body was lost (``needs_whole_body``): they are
        evidence, and dropping them would make the record say nothing answered. The partial body
        is not kept, so nothing can later read it as the whole file.
        """
        detail = error_text(error)
        if http_status is not None:
            detail = f"HTTP {http_status} arrived, then its body was interrupted: {detail}"
        _logger.info(
            "retrieval_failed",
            adapter=str(self.adapter),
            user_agent=self.user_agent,
            status=str(status),
            http_status=http_status,
            error_class=type(error).__name__,
        )
        return self.build(
            finished_at=finished_at,
            final_url=final_url or (self.hops[-1].url if self.hops else self.requested_url),
            status=status,
            http_status=http_status,
            headers=headers,
            body=None,
            validation=None,
            tls=None,
            ttfb_ms=ttfb_ms,
            error_class=type(error).__name__,
            error_detail=detail,
            addresses=addresses,
        )

    def completed(
        self,
        *,
        finished_at: datetime,
        final_url: str,
        status: RetrievalStatus,
        http_status: int,
        headers: tuple[tuple[str, str], ...],
        body: RawBody,
        classification: ContentClassification,
        tls: TlsInfo | None,
        ttfb_ms: float | None,
        challenge_detail: str | None,
        detected_charset: str | None = None,
        addresses: Iterable[str] = (),
        interrupted: Exception | None = None,
    ) -> AdapterExecution:
        """An answer. ``interrupted`` is what cut its body short, when something did.

        It is recorded as a validation note and not as ``error_detail``: the origin answered, and
        an error there is read by the diagnosis as a request that got no answer at all.
        """
        notes = classification.notes
        if interrupted is not None:
            notes = (
                f"the body was interrupted ({type(interrupted).__name__}: {error_text(interrupted)[:200]}); "
                f"the status line and headers arrived and decide the result",
                *notes,
            )
        lowered = {name.lower(): value for name, value in headers}
        _logger.info(
            "retrieval_answered",
            adapter=str(self.adapter),
            user_agent=self.user_agent,
            status=str(status),
            http_status=http_status,
            content_type=classification.content_type,
            cf_ray=lowered.get("cf-ray"),
            cf_mitigated=lowered.get("cf-mitigated"),
            body_interrupted=interrupted is not None,
        )
        return self.build(
            finished_at=finished_at,
            final_url=final_url,
            status=status,
            http_status=http_status,
            headers=headers,
            body=body,
            validation=ContentValidation(
                validity=classification.validity,
                content_type=classification.content_type,
                declared_charset=classification.declared_charset,
                detected_charset=detected_charset,
                looks_like_html=classification.looks_like_html,
                notes=notes,
            ),
            tls=tls,
            ttfb_ms=ttfb_ms,
            error_class=None,
            error_detail=challenge_detail,
            addresses=addresses,
        )

    def build(
        self,
        *,
        finished_at: datetime,
        final_url: str,
        status: RetrievalStatus,
        http_status: int | None,
        headers: tuple[tuple[str, str], ...],
        body: RawBody | None,
        validation: ContentValidation | None,
        tls: TlsInfo | None,
        ttfb_ms: float | None,
        error_class: str | None,
        error_detail: str | None,
        addresses: Iterable[str] = (),
    ) -> AdapterExecution:
        total_ms = (time.perf_counter() - self.started) * 1000
        return AdapterExecution(
            adapter=self.adapter,
            adapter_version=self.adapter_version,
            profile=self.profile,
            requested_url=self.requested_url,
            final_url=final_url,
            started_at=self.started_at,
            finished_at=finished_at,
            status=status,
            http_status=http_status,
            headers=headers,
            redirect_chain=tuple(self.hops),
            resolved_ips=tuple(self.addresses or list(addresses)),
            timing=TimingBreakdown(ttfb_ms=ttfb_ms, total_ms=total_ms),
            tls=tls,
            body=body,
            validation=validation,
            error_class=error_class,
            error_detail=error_detail,
            aborted_requests=tuple(self.aborted),
        )


# --------------------------------------------------------------------------- #
# classification
# --------------------------------------------------------------------------- #


def detect_challenge(headers: Iterable[tuple[str, str]], body: bytes) -> str | None:
    """Was an interstitial served instead of the file? Returns why, or ``None``.

    Minimal and conservative on purpose. A header only a challenge sets is
    conclusive; otherwise the body must carry an interstitial's own marker. A
    bare 403 with no marker is **not** called a challenge here — it is
    ``ACCESS_DENIED``, which is a different fact with a different remedy, and
    guessing between them is what the Master Agent's evidence-weighted
    classification exists to do properly in Stage 6.
    """
    for name, value in headers:
        if name.lower() in CHALLENGE_HEADERS:
            return f"{name}: {value}"
    haystack = body[:8192].lower()
    for marker in CHALLENGE_BODY_MARKERS:
        if marker in haystack:
            return f"the body contains {marker.decode('ascii')!r}"
    return None


def confirmed_challenge(headers: Iterable[tuple[str, str]]) -> str | None:
    """The ``cf-mitigated`` value when it confirms a challenge, else ``None``.

    Read with the Master Agent's own rule (``confirms_challenge``), so retrieval and diagnosis
    agree on what confirms.
    """
    for name, value in headers:
        if name.lower() == CONFIRMING_HEADER and confirms_challenge(value):
            return value
    return None


_ANSWER_STATUSES: Final = frozenset(
    {RetrievalStatus.SUCCESS, RetrievalStatus.REDIRECTED_SUCCESS, RetrievalStatus.OVERSIZE}
)


def is_content_encoded(content_encoding: str | None) -> bool:
    """Whether the body on the wire was content-encoded (gzip, deflate, br...), not identity."""
    if content_encoding is None:
        return False
    codings = [c.strip().lower() for c in content_encoding.split(",") if c.strip()]
    return any(c != "identity" for c in codings)


def undecodable(status: RetrievalStatus) -> RetrievalStatus:
    """The status of an answer whose body could not be decoded (open issue 42).

    The server answered, so this is never a connection failure: that would escalate to the next
    rung, and a second client decodes the same bytes the same way. A body that would have been
    read as a file is ``INVALID_CONTENT``; any other status (a challenge, a 404, a 5xx) stands,
    because it is decided by the status line and headers, which did arrive.
    """
    return RetrievalStatus.INVALID_CONTENT if status in _ANSWER_STATUSES else status


def needs_whole_body(
    status: RetrievalStatus, http_status: int, classification: ContentClassification
) -> bool:
    """Does this outcome rest on a body that never finished arriving? (ADR 0036)

    Asked only when a body was cut off, stalled or timed out after its status line and headers
    had arrived. Almost every outcome is decided by those alone, and then it stands: a 403 is a
    refusal, a 429 a rate limit, ``cf-mitigated: challenge`` a challenge and a 404 an absence,
    however much of the page that came with it was lost. Reporting one of those as a connection
    failure would escalate past a refusal, which ``may_escalate`` exists to prevent.

    Only a 2xx needs its body, because the body is the file. Half a robots.txt is not one: its
    missing half may hold the ``Disallow``. So it is the transport failure it was, which is not a
    refusal. Markup is the exception, since no missing half turns an HTML page into a robots.txt.
    """
    if status in _ANSWER_STATUSES:
        return True
    return (
        status is RetrievalStatus.INVALID_CONTENT
        and SUCCESS_FLOOR <= http_status < REDIRECT_FLOOR
        and not classification.looks_like_html
    )


def classify_outcome(  # noqa: PLR0911 - a flat status map, one return per outcome
    http_status: int,
    classification: ContentClassification,
    body: RawBody,
    *,
    challenge: str | None,
    confirmed: str | None = None,
    redirected: bool = False,
) -> RetrievalStatus:
    """Map one answer onto the retrieval axis. The same map for every adapter.

    The content outranks the status code: a 200 carrying a homepage is
    ``INVALID_CONTENT``, not a success, because treating it as a robots.txt
    would report a file with no rules — indistinguishable from a permissive
    one.

    ``confirmed`` (``cf-mitigated: challenge``) outranks the status code too: at any status the
    answer is a challenge. Without it a challenged 404 became ``NOT_FOUND`` — full allow — and a
    challenged 200 became ``INVALID_CONTENT`` (the Master Agent's defects
    ``CHALLENGE_TREATED_AS_MISSING_ROBOTS`` and ``CHALLENGE_PARSED_AS_CONTENT``). A forged header
    can only make this system stop, the safe direction. Body markers alone still count only on
    403/429/503: a real robots.txt commonly disallows ``/cdn-cgi/challenge-platform/``.
    """
    if confirmed is not None:
        return RetrievalStatus.CHALLENGE_DETECTED
    if challenge is not None and http_status in CHALLENGE_STATUSES:
        return RetrievalStatus.CHALLENGE_DETECTED
    if http_status == TOO_MANY_REQUESTS:
        return RetrievalStatus.RATE_LIMITED
    if http_status in DENIED:
        return RetrievalStatus.ACCESS_DENIED
    if http_status in NOT_FOUND:
        return RetrievalStatus.NOT_FOUND
    if http_status >= SERVER_ERROR_FLOOR:
        return RetrievalStatus.SERVER_ERROR
    if http_status >= CLIENT_ERROR_FLOOR:
        return RetrievalStatus.CLIENT_ERROR
    if http_status < SUCCESS_FLOOR or http_status >= REDIRECT_FLOOR:
        # A 1xx or a 3xx with no Location: neither is an answer.
        return RetrievalStatus.INVALID_CONTENT
    if not classification.parseable:
        return RetrievalStatus.INVALID_CONTENT
    if body.truncated and body.length < MAX_ROBOTS_BYTES:
        # Cut off below RFC 9309 section 2.5's 500 KiB parse minimum, so not
        # even a compliant crawler's required reading was obtained. Above the
        # minimum a truncated body is a success carrying a `truncated` flag:
        # the rules do apply, and the parser warns about the tail.
        return RetrievalStatus.OVERSIZE
    if redirected:
        # The file was read, but not from the URL that was asked for. Reported
        # separately because the distinction is load-bearing: the rules came
        # from whatever origin the chain ended at, and an analysis that said
        # plain "success" would attribute another origin's policy to this one.
        return RetrievalStatus.REDIRECTED_SUCCESS
    return RetrievalStatus.SUCCESS


# --------------------------------------------------------------------------- #
# redaction
# --------------------------------------------------------------------------- #


def redact_header_pairs(headers: Iterable[tuple[str, str]]) -> tuple[tuple[str, str], ...]:
    """Response headers with credential values removed, names lower-cased.

    A cookie *name* survives, because ``__cf_bm`` being present is how a
    provider is identified and the diagnosis needs it. The value never does: it
    is a session credential, and replaying one is forbidden anyway (ADR 0003).

    Takes pairs rather than any one client's header type, so the same redaction
    runs over httpx's multi-items, curl_cffi's list and Playwright's dict. A
    second implementation for a second client is a second chance to forget
    ``set-cookie``.
    """
    out: list[tuple[str, str]] = []
    for name, value in headers:
        lowered = name.lower()
        if lowered not in SENSITIVE_HEADERS:
            out.append((lowered, value))
            continue
        if lowered in ("set-cookie", "cookie"):
            out.append((lowered, redact_cookie(value)))
        else:
            out.append((lowered, "[redacted]"))
    return tuple(out)


def redact_cookie(value: str) -> str:
    """Keep the cookie's name and its flag attributes; drop the value."""
    name, separator, _ = value.partition("=")
    if not separator:
        return "[redacted]"
    attributes = [part.strip() for part in value.split(";")[1:] if "=" not in part]
    suffix = f"; {'; '.join(attributes)}" if attributes else ""
    return f"{name.strip()}=[redacted]{suffix}"


def retry_after_seconds(value: str | None, *, now: datetime) -> float | None:
    """Parse ``Retry-After`` in either RFC 9110 form, via the domain parser.

    Delta-seconds and all three HTTP-date forms (CF-18). ``now`` comes from the
    adapter's injected clock, never ``datetime.now()``. The value is not capped
    here: the bound belongs to the limiter (``max_retry_after_seconds``).
    """
    return parse_retry_after(value, now=now)
