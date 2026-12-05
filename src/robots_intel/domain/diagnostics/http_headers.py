"""Header hygiene, on both sides of one attempt.

Two halves, and the first is the unusual one.

**The request half is a self-check** (``docs/AUDIT.md`` CF-16). The legacy
module analysed *a crawler's* headers because it was a service other crawlers
reported to. Here we are the crawler, so every request finding is about
something this deployment controls and would have to fix: an absent or
dishonest ``User-Agent``, a ``Host`` that does not match the URL, a cookie we
had no business sending, a control character that will get the request refused.
A finding on this side is never about the origin.

**The response half reports framing and hygiene only.** It deliberately does
*not* report ``server: cloudflare``, ``cf-ray`` or ``cf-mitigated``, which the
legacy ``headers.js`` did alongside ``detector.js`` and the challenge
classifier — three modules, three findings, one header. Who sits in front of an
origin is ``providers.py``'s answer and what the interstitial is is
``challenges.py``'s; this module reads the headers that say whether the
*response* is well formed and whether it can be read as robots.txt at all.

``Retry-After`` (CF-18) lives here because it is a header, and because its
parse is the one piece of header reading that something acts on: the rate
limiter holds a host off by whatever this function returns.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Final

from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.diagnostics.observation import (
    Observation,
    RequestObservation,
    ResponseObservation,
)
from robots_intel.domain.errors import UrlNormalizationError
from robots_intel.domain.status import Confidence, EvidenceBasis, Severity
from robots_intel.domain.urls.models import NormalizedUrl
from robots_intel.domain.urls.normalization import normalize_url

__all__ = [
    "CONTACT_MARKERS",
    "EVIDENCE_LIMIT",
    "MODULE",
    "POLITE_METHODS",
    "PROXY_HEADERS",
    "REDIRECT_RANGE",
    "RETRY_AFTER_SANE_LIMIT",
    "header_findings",
    "parse_retry_after",
    "request_findings",
    "response_findings",
]

MODULE: Final = "http_headers"
EVIDENCE_LIMIT: Final = 200

RETRY_AFTER_SANE_LIMIT: Final = 86_400.0
"""A day. Past this, the header is reported as unreasonable rather than obeyed.

Not a cap — :func:`parse_retry_after` returns what the header said, because a
parser that quietly shortened a wait would make the limiter impolite. The cap
belongs to the limiter (``max_retry_after_seconds``), and this constant only
decides when a human is told that the two numbers will differ.
"""

POLITE_METHODS: Final = frozenset({"GET", "HEAD"})
"""The only methods this system has any reason to use.

``HEAD`` because asking whether a robots.txt changed without downloading it is
the politer question; nothing else, because nothing else is reading a file.
"""

CONTACT_MARKERS: Final = ("+http", "+ http", "http://", "https://", "@")
"""What makes a ``User-Agent`` reachable rather than merely named.

An operator who wants to ask us to stop needs a URL or an address in the
string. ``MyCrawler/1.0`` tells them nothing they can act on.
"""

LIBRARY_USER_AGENTS: Final[tuple[re.Pattern[str], ...]] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"^node(-fetch)?\b",
        r"^undici",
        r"^python-requests",
        r"^python-urllib",
        r"^python-httpx",
        r"^httpx/",
        r"^aiohttp/",
        r"^curl/",
        r"^wget/",
        r"^go-http-client",
        r"^java/",
        r"^okhttp",
        r"^axios/",
        r"^libwww-perl",
        r"^scrapy/",
    )
)
"""HTTP library defaults. Honest, but anonymous: nobody can be contacted."""

BROWSER_USER_AGENTS: Final[tuple[re.Pattern[str], ...]] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (r"\bmozilla/\d", r"\bapplewebkit/", r"\bchrome/\d", r"\bsafari/\d", r"\bgecko/")
)
"""A browser's own strings. Sending one is impersonation, and this system does
not do it — ``config.py`` refuses to boot on a browser-like ``User-Agent``
(ADR 0003). A finding here means one got past the validator, which is why the
severity is ``ERROR`` rather than a note."""

PROXY_HEADERS: Final = (
    "via",
    "x-cache",
    "x-squid-error",
    "proxy-connection",
    "x-bluecoat-via",
    "x-iinfo",
)
"""Headers a middlebox adds. Worth reporting before anything is blamed on the
origin: a corporate or ISP proxy in the path answers, rewrites and refuses.

``x-forwarded-for`` is deliberately absent, unlike the legacy list. Plenty of
origins echo it from their own load balancer, so on a response it says nothing
about the path between us and them.
"""

CONTROL_CHARACTERS: Final = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")
"""Everything a header value may not contain. Tab (``\\x09``) is allowed as
whitespace; CR and LF are the response-splitting characters and are not."""

HTML_CONTENT_TYPE: Final = re.compile(r"\bx?html\b", re.IGNORECASE)

STATUS_NO_CONTENT: Final = 204
STATUS_NOT_MODIFIED: Final = 304
REDIRECT_RANGE: Final = range(300, 400)
"""The 3xx family, named once so no module compares against a bare 300."""
_DELTA_SECONDS: Final = re.compile(r"^\d+$")
_ROBOTS_PATH: Final = "/robots.txt"


def parse_retry_after(value: str | None, *, now: datetime) -> float | None:
    """``Retry-After`` as a number of seconds, or ``None`` when it is unusable.

    Both forms RFC 9110 §10.2.3 allows, which is the point: the legacy parser
    gated the date form on ``/^[A-Za-z]{3},\\s/`` and so accepted only
    IMF-fixdate, silently rejecting the two obsolete formats §5.6.7 says a
    recipient **must** accept — ``Sunday, 06-Nov-94 08:49:37 GMT`` and
    ``Sun Nov  6 08:49:37 1994``. A rejected header means no wait is recorded,
    which is the impolite direction, so the stricter parser was the less
    respectful one.

    A date already past gives ``0.0``: the server named an instant and it has
    arrived. That is distinct from ``None``, which means the header could not
    be read at all and the limiter's own interval applies instead.

    ``now`` is a parameter because this is the domain and there is no clock
    here. A naive date is read as UTC, as RFC 9110 §5.6.7 requires of every
    HTTP date.
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if _DELTA_SECONDS.match(text):
        return float(text)
    moment = _parse_http_date(text)
    if moment is None:
        return None
    return max((moment - now).total_seconds(), 0.0)


def _parse_http_date(text: str) -> datetime | None:
    """One of the three HTTP date formats, as an aware UTC datetime.

    ``email.utils.parsedate_to_datetime`` reads all three — measured, including
    the two-digit year of the obsolete RFC 850 form and the zoneless asctime
    form. It raises ``ValueError`` on anything else, and on a date that parses
    but cannot exist (``32 Oct``), which is the answer we want for both.
    """
    try:
        moment = parsedate_to_datetime(text)
    except (ValueError, TypeError):
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def target_url(url: str) -> NormalizedUrl | None:
    """The attempt's URL, parsed, or ``None`` when it cannot be.

    A diagnosis is reached by way of a retrieval, so the URL has already been
    normalised once and will parse again. ``None`` is handled anyway, and
    silently: a diagnosis is run on a failure and must not fail itself, and the
    URL being unreadable is the retrieval's finding to report, not this
    module's.
    """
    try:
        return normalize_url(url)
    except UrlNormalizationError:
        return None


def _finding(
    code: str,
    *,
    severity: Severity,
    confidence: Confidence,
    basis: EvidenceBasis,
    summary: str,
    evidence: str,
    remediation: str | None = None,
) -> Finding:
    return Finding(
        module=MODULE,
        code=code,
        severity=severity,
        confidence=confidence,
        basis=basis,
        summary=summary,
        evidence=evidence[:EVIDENCE_LIMIT],
        remediation=remediation,
    )


def _our_own(
    code: str,
    *,
    summary: str,
    evidence: str,
    remediation: str,
    severity: Severity = Severity.ERROR,
) -> Finding:
    """A finding about our own request. Always ``OUR_OWN_BEHAVIOUR``, always
    ``CONFIRMED``: we know what we sent, because we sent it."""
    return _finding(
        code,
        severity=severity,
        confidence=Confidence.CONFIRMED,
        basis=EvidenceBasis.OUR_OWN_BEHAVIOUR,
        summary=summary,
        evidence=evidence,
        remediation=remediation,
    )


def request_findings(request: RequestObservation, *, url: str) -> tuple[Finding, ...]:
    """What is wrong with the request we sent. CF-16, the request half.

    Only problems. The legacy module emitted a finding per header checked —
    "User-Agent is set.", "Not required for crawlers; noted for completeness."
    — and a reader had to sort the four notes from the one error. A clean
    request produces an empty tuple here, and an empty tuple is the good news.
    """
    found: list[Finding] = []
    target = target_url(url)
    found.extend(_method_findings(request))
    found.extend(_user_agent_findings(request))
    found.extend(_identity_findings(request, target))
    found.extend(_hygiene_findings(request))
    return tuple(found)


def _method_findings(request: RequestObservation) -> tuple[Finding, ...]:
    method = request.method.strip().upper()
    if method in POLITE_METHODS:
        return ()
    return (
        _our_own(
            "request_method_not_a_read",
            summary=(
                f"We sent {method} for a robots.txt. This system reads one file and only "
                "GET and HEAD can do that; anything else asks the origin to change state."
            ),
            evidence=f"method: {method}",
            remediation="Send GET, or HEAD when only the freshness of the file is in question.",
        ),
    )


def _user_agent_findings(request: RequestObservation) -> tuple[Finding, ...]:
    user_agent = request.header("user-agent")
    if user_agent is None:
        return (
            _our_own(
                "request_user_agent_missing",
                summary=(
                    "We sent no User-Agent. An operator reading their logs cannot tell who "
                    "asked or how to reach us, and many origins refuse the request outright."
                ),
                evidence="user-agent: absent",
                remediation=(
                    "Set an honest User-Agent naming this system and a contact URL, e.g. "
                    "'RobotsIntel/1.0 (+https://example.org/bot)'."
                ),
            ),
        )
    if not user_agent.strip():
        return (
            _our_own(
                "request_user_agent_empty",
                summary="We sent an empty User-Agent, which is the same anonymity as none.",
                evidence=f"user-agent: {user_agent!r}",
                remediation="Set an honest User-Agent naming this system and a contact URL.",
            ),
        )
    if any(pattern.search(user_agent) for pattern in BROWSER_USER_AGENTS):
        return (
            _our_own(
                "request_user_agent_imitates_a_browser",
                summary=(
                    "We sent a browser's User-Agent. That is impersonation, this system does "
                    "not do it, and config.py refuses to start on one — so this string was "
                    "set past the validator and the deployment is not the one that was "
                    "reviewed."
                ),
                evidence=f"user-agent: {user_agent}",
                remediation=(
                    "Restore the configured identifying User-Agent and find what overrode it. "
                    "Do not keep the browser string: see ADR 0003."
                ),
            ),
        )
    if any(pattern.match(user_agent) for pattern in LIBRARY_USER_AGENTS):
        return (
            _our_own(
                "request_user_agent_is_a_library_default",
                severity=Severity.WARNING,
                summary=(
                    "We sent an HTTP library's default User-Agent. It is honest but anonymous: "
                    "an operator who wants us to slow down or stop has nobody to write to."
                ),
                evidence=f"user-agent: {user_agent}",
                remediation="Set an honest User-Agent naming this system and a contact URL.",
            ),
        )
    if not any(marker in user_agent.lower() for marker in CONTACT_MARKERS):
        return (
            _our_own(
                "request_user_agent_has_no_contact",
                severity=Severity.WARNING,
                summary=(
                    "Our User-Agent names us but gives no way to reach us. Being identifiable "
                    "and being contactable are different things, and an operator needs the "
                    "second one."
                ),
                evidence=f"user-agent: {user_agent}",
                remediation="Add a contact URL or address in parentheses, e.g. '(+https://example.org/bot)'.",
            ),
        )
    return ()


def _identity_findings(request: RequestObservation, target: NormalizedUrl | None) -> tuple[Finding, ...]:
    """``Host``, ``Referer`` and ``Origin``: the headers that claim a provenance."""
    found: list[Finding] = []
    host = request.header("host")
    if host is not None and target is not None and host.strip().lower() != target.authority:
        found.append(
            _our_own(
                "request_host_mismatch",
                summary=(
                    "Our Host header names a different origin than the URL. Virtual hosting "
                    "and CDNs route on Host, so this request reached some other site's "
                    "robots.txt or was refused — and either way the answer is not the "
                    "origin's."
                ),
                evidence=f"host: {host} / url authority: {target.authority}",
                remediation="Let the HTTP client derive Host from the URL; never set it by hand.",
            )
        )
    for name in ("referer", "origin"):
        value = request.header(name)
        if value is None:
            continue
        found.append(
            _our_own(
                f"request_{name}_sent",
                severity=Severity.WARNING,
                summary=(
                    f"We sent {name.title()}. Nothing linked us to this robots.txt — we were "
                    "given the origin — so the header states a provenance that did not happen, "
                    "and cross-site values trigger hotlink and CSRF rules."
                ),
                evidence=f"{name}: {value}",
                remediation=f"Do not send {name.title()} on a robots.txt request.",
            )
        )
    return tuple(found)


def _hygiene_findings(request: RequestObservation) -> tuple[Finding, ...]:
    """Cookies, control characters and the headers whose absence changes answers."""
    found: list[Finding] = []
    cookie = request.header("cookie")
    if cookie is not None:
        count = len([part for part in cookie.split(";") if part.strip()])
        found.append(
            _our_own(
                "request_cookie_sent",
                severity=Severity.WARNING,
                summary=(
                    "We sent cookies with a robots.txt request. Reading a public file needs "
                    "none, and replaying a cookie to get past a challenge is forbidden here, "
                    "so a cookie on the way out is worth explaining."
                ),
                evidence=f"cookie: {count} cookie(s), values not recorded",
                remediation=(
                    "Send no cookies. If a jar is being reused between attempts, clear it: "
                    "cookie replay is circumvention, not politeness."
                ),
            )
        )
    for name, value in request.headers:
        if CONTROL_CHARACTERS.search(value):
            found.append(
                _our_own(
                    "request_header_has_control_characters",
                    summary=(
                        f"Our {name!r} header value contains a control character. A CR or LF in "
                        "a header is a malformed request and a request-splitting shape; servers "
                        "and proxies refuse it."
                    ),
                    evidence=f"{name}: contains a control character (value not quoted)",
                    remediation="Sanitise header values at the point they are built.",
                )
            )
    if not request.has("accept"):
        found.append(
            _our_own(
                "request_accept_missing",
                severity=Severity.WARNING,
                summary=(
                    "We sent no Accept header. Some origins answer differently or refuse "
                    "without one, so its absence can be the whole reason an attempt failed."
                ),
                evidence="accept: absent",
                remediation="Send 'Accept: text/plain, */*;q=0.1' — robots.txt is text/plain.",
            )
        )
    return tuple(found)


def response_findings(
    response: ResponseObservation,
    *,
    url: str,
    now: datetime,
) -> tuple[Finding, ...]:
    """Framing and hygiene of one answer. CF-16, the response half, and CF-18.

    Not who answered and not what the interstitial was: ``providers.py`` and
    ``challenges.py`` own those, and a header read by three modules produces
    three findings about one fact.
    """
    if not response.answered and not response.headers:
        return ()
    found: list[Finding] = []
    found.extend(_retry_after_findings(response, now=now))
    found.extend(_content_type_findings(response, target=target_url(url)))
    found.extend(_framing_findings(response))
    found.extend(_proxy_findings(response))
    return tuple(found)


def _retry_after_findings(response: ResponseObservation, *, now: datetime) -> tuple[Finding, ...]:
    raw = response.header("retry-after")
    if raw is None:
        return ()
    seconds = parse_retry_after(raw, now=now)
    if seconds is None:
        return (
            _finding(
                "response_retry_after_malformed",
                severity=Severity.WARNING,
                confidence=Confidence.CONFIRMED,
                basis=EvidenceBasis.RESPONSE_HEADER,
                summary=(
                    "Retry-After is neither a number of seconds nor an HTTP date, so the "
                    "origin's instruction cannot be followed and our own per-host interval "
                    "applies instead."
                ),
                evidence=f"retry-after: {raw}",
                remediation=(
                    "Nothing to fix here; the wait falls back to the configured interval. "
                    "Quote the header if you report the origin's bug to its owner."
                ),
            ),
        )
    if seconds > RETRY_AFTER_SANE_LIMIT:
        return (
            _finding(
                "response_retry_after_unreasonable",
                severity=Severity.WARNING,
                confidence=Confidence.CONFIRMED,
                basis=EvidenceBasis.RESPONSE_HEADER,
                summary=(
                    f"Retry-After asks for {seconds:.0f} s, longer than a day. The limiter "
                    "bounds the wait it will actually hold, so the origin's request is "
                    "honoured only up to that bound."
                ),
                evidence=f"retry-after: {raw} ({seconds:.0f} s)",
                remediation=(
                    "Do not retry this origin in this run. A wait this long is the origin "
                    "saying 'not today', whatever the limiter's bound allows."
                ),
            ),
        )
    return (
        _finding(
            "response_retry_after_honoured",
            severity=Severity.INFO,
            confidence=Confidence.CONFIRMED,
            basis=EvidenceBasis.RESPONSE_HEADER,
            summary=f"The origin asked us to wait {seconds:.0f} s before trying again.",
            evidence=f"retry-after: {raw} ({seconds:.0f} s)",
            remediation="Wait at least that long. The limiter holds this host off for the interval.",
        ),
    )


def _content_type_findings(
    response: ResponseObservation,
    *,
    target: NormalizedUrl | None,
) -> tuple[Finding, ...]:
    content_type = response.header("content-type")
    status = response.status or 0
    no_body = {STATUS_NO_CONTENT, STATUS_NOT_MODIFIED}
    expects_body = bool(status) and status not in no_body and status not in REDIRECT_RANGE
    if content_type is None:
        if not expects_body:
            return ()
        return (
            _finding(
                "response_content_type_missing",
                severity=Severity.WARNING,
                confidence=Confidence.CONFIRMED,
                basis=EvidenceBasis.RESPONSE_HEADER,
                summary=(
                    "The answer carries a body and no Content-Type. The bytes still parse as "
                    "robots.txt or they do not, but a minimal gateway rather than the origin "
                    "may have produced them."
                ),
                evidence=f"status {status}, content-type: absent",
                remediation="Judge the body by its content, not by a type it did not declare.",
            ),
        )
    asked_for_robots = target is not None and target.path.lower() == _ROBOTS_PATH
    if asked_for_robots and HTML_CONTENT_TYPE.search(content_type):
        return (
            _finding(
                "response_html_served_for_robots_txt",
                severity=Severity.WARNING,
                confidence=Confidence.INDICATED,
                basis=EvidenceBasis.RESPONSE_HEADER,
                summary=(
                    "An HTML document was served for robots.txt. It is an error page, a "
                    "challenge or a soft-404 — never a policy. This answer must never be read "
                    "as 'no robots.txt', which would mean 'crawl everything'."
                ),
                evidence=f"content-type: {content_type}",
                remediation=(
                    "Report the retrieval as unknown and classify the page (see the challenge "
                    "and provider diagnoses). An unreadable robots.txt is not permission."
                ),
            ),
        )
    return ()


def _framing_findings(response: ResponseObservation) -> tuple[Finding, ...]:
    """``Content-Length``: the header that says whether the body is all there."""
    raw = response.header("content-length")
    if raw is None:
        return ()
    text = raw.strip()
    if _DELTA_SECONDS.match(text):
        declared = int(text)
        if response.body_bytes is not None and response.body_bytes < declared:
            return (
                _finding(
                    "response_body_shorter_than_declared",
                    severity=Severity.WARNING,
                    confidence=Confidence.CONFIRMED,
                    basis=EvidenceBasis.RESPONSE_HEADER,
                    summary=(
                        "Fewer bytes arrived than Content-Length declared: the body is "
                        "truncated. A truncated robots.txt parses into a policy that the "
                        "origin never published."
                    ),
                    evidence=f"content-length: {declared}, received: {response.body_bytes}",
                    remediation="Treat the document as unreadable and retry; do not parse a partial file.",
                ),
            )
        return ()
    return (
        _finding(
            "response_content_length_malformed",
            severity=Severity.WARNING,
            confidence=Confidence.CONFIRMED,
            basis=EvidenceBasis.RESPONSE_HEADER,
            summary=(
                "Content-Length is not a non-negative integer, so the response framing is "
                "broken. That is a server or gateway bug, not an access decision."
            ),
            evidence=f"content-length: {text}",
            remediation="Treat the body length as unknown and the document as suspect.",
        ),
    )


def _proxy_findings(response: ResponseObservation) -> tuple[Finding, ...]:
    present = tuple(name for name in PROXY_HEADERS if response.has(name))
    if not present:
        return ()
    return (
        _finding(
            "response_via_an_intermediate_proxy",
            severity=Severity.INFO,
            confidence=Confidence.POSSIBLE,
            basis=EvidenceBasis.RESPONSE_HEADER,
            summary=(
                "Headers typical of an intermediate proxy are on this answer. A proxy between "
                "us and the origin can rewrite, cache or refuse a request, so it belongs in "
                "the explanation before the origin is blamed for anything."
            ),
            evidence=f"proxy headers: {', '.join(present)}",
            remediation=(
                "Check whether a corporate or ISP proxy is in the path from this host. "
                "Do not route around it: ask whoever runs it."
            ),
        ),
    )


def header_findings(observation: Observation, *, now: datetime) -> tuple[Finding, ...]:
    """Both halves, for every side of one attempt. The module's entry point.

    The request half runs once — one request produced every response here — and
    the response half runs per response, because a plain client and a browser
    getting different headers for one URL is the site's own decision about
    client types and is reported twice on purpose.
    """
    found: list[Finding] = []
    if observation.request is not None:
        found.extend(request_findings(observation.request, url=observation.url))
    for response in observation.responses:
        found.extend(response_findings(response, url=observation.url, now=now))
    return tuple(found)
