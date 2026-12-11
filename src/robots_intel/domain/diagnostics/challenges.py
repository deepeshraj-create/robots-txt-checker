"""What kind of interstitial was served instead of robots.txt.

One rule governs this module, and it is the reason the legacy agent was worth
porting rather than rewriting from the brief alone:

    ``cf-mitigated: challenge`` is the **only** confirming signal.

``server: cloudflare``, a 403, a 503, a page that says "Just a moment" — none of
them confirms a challenge, separately or together. They produce an *indicator*.
``docs/AUDIT.md`` CF-01, ported from
``cloudflare-master-agent/src/diagnostics/challenge.js`` ``classifyAccess``.

Why it matters more than it looks: a 403 that is really an ordinary access
restriction has a different remedy from a challenge — check the crawler's
configuration, then ask the site owner — and calling it a challenge sends a
caller looking for a way through something that was never there. Which is how
a diagnostic tool becomes a circumvention tool by accident.

Nothing here is ever solved, waited out, clicked or retried. The output is a
classification and its evidence.
"""

from __future__ import annotations

import re
from typing import Final

from robots_intel.domain.diagnostics.markup import readable_text
from robots_intel.domain.diagnostics.models import ChallengeDiagnosis, Finding
from robots_intel.domain.diagnostics.observation import Observation, ResponseObservation
from robots_intel.domain.status import (
    ChallengeClass,
    Confidence,
    EvidenceBasis,
    Severity,
)

__all__ = [
    "CLOUDFLARE_ERROR_CODES",
    "CONFIRMING_HEADER",
    "CONFIRMING_VALUE",
    "GATE_TEXT_LIMIT",
    "MODULE",
    "NO_IDENTITY_WORKAROUND",
    "NO_LOCATION_WORKAROUND",
    "ORDINARY_RESTRICTION",
    "REFUSAL_STATUSES",
    "SLOW_DOWN",
    "STOP_AND_ASK",
    "classify_challenge",
    "confirming_header_value",
    "confirms_challenge",
    "gate_page_reason",
]

MODULE: Final = "challenge"

CONFIRMING_HEADER: Final = "cf-mitigated"
CONFIRMING_VALUE: Final = "challenge"
"""``cf-mitigated`` may in theory carry several comma-separated tokens; any
``challenge`` token confirms. Ported verbatim from ``detector.js``
``hasChallengeHeader``, including that detail."""

REFUSAL_STATUSES: Final = frozenset({401, 403, 429, 451, 503})
"""Statuses on which a body marker is worth reading as an interstitial.

A marker on a 200 is handled separately — see :func:`gate_page_reason` — and a
marker on a 404 is a themed error page, not a refusal.
"""

TOO_MANY_REQUESTS: Final = 429
UNAVAILABLE_FOR_LEGAL_REASONS: Final = 451
FORBIDDEN: Final = 403
SERVICE_UNAVAILABLE: Final = 503

MANAGED_MARKERS: Final = (
    "/cdn-cgi/challenge-platform/",
    '"ctype":"managed"',
    "ctype: 'managed'",
    'ctype: "managed"',
)
JS_MARKERS: Final = (
    "just a moment",
    "checking your browser",
    "cf-chl-",
    "enable javascript and cookies to continue",
    "cloudflare ray id",
)
TURNSTILE_MARKERS: Final = ("cf-turnstile", "challenges.cloudflare.com/turnstile")
CAPTCHA_MARKERS: Final = ("g-recaptcha", "recaptcha/api", "hcaptcha", "h-captcha", "px-captcha")
BLOCK_MARKERS: Final = (
    "sorry, you have been blocked",
    "attention required! | cloudflare",
    "you are unable to access",
    "access denied | ",
)
GEO_MARKERS: Final = (
    "has banned the country or region",
    "not available in your country",
    "not available in your region",
)

STOP_AND_ASK: Final = (
    "Stop automated access to this origin. Ask the site owner for authorized access "
    "(an API, a feed, allow-listing, or human verification where they permit it). Do not "
    "retry with another client, identity or address."
)
ORDINARY_RESTRICTION: Final = (
    "Treat this as an ordinary access restriction, not a challenge: check the crawler's "
    "own configuration, then ask the site owner if access is needed. Do not retry around it."
)
NO_LOCATION_WORKAROUND: Final = (
    "Do not use a VPN, a proxy or another address to get around a location restriction. "
    "Ask the site owner whether access from your region is possible."
)
NO_IDENTITY_WORKAROUND: Final = (
    "Do not change the client's identity, User-Agent or fingerprint to get around this. "
    "Ask the site owner for authorized access."
)
SLOW_DOWN: Final = (
    "Wait for the interval the origin asked for, bounded, then slow down. "
    "Do not raise concurrency or change address."
)


CLOUDFLARE_ERROR_CODES: Final[dict[str, tuple[ChallengeClass, str, str]]] = {
    "1009": (
        ChallengeClass.BLOCK_PAGE,
        "the owner has blocked the request's country or region",
        NO_LOCATION_WORKAROUND,
    ),
    "1010": (
        ChallengeClass.BLOCK_PAGE,
        "the owner has blocked this client's browser signature",
        NO_IDENTITY_WORKAROUND,
    ),
    "1012": (ChallengeClass.BLOCK_PAGE, "access denied by the site owner", STOP_AND_ASK),
    "1015": (
        ChallengeClass.RATE_LIMIT_PAGE,
        "the client is being rate limited by the site owner",
        SLOW_DOWN,
    ),
    "1020": (ChallengeClass.BLOCK_PAGE, "access denied by a firewall rule", STOP_AND_ASK),
}
"""Cloudflare error codes this system recognises, with the meaning and the answer.

Deliberately short. These five are documented by Cloudflare and were seen in
the legacy agent's own fixtures; guessing at the rest of the range would put
invented meanings into reports — which is why an uncatalogued code falls
through to the ordinary branches rather than being described.

The remediation travels with the code because two of these have an obvious
technical workaround that is exactly what this system must not propose: 1009 is
answered with a proxy and 1010 with a different client identity. Naming the
refusal next to the code is how that stays true as the table grows.
"""

_ERROR_CODE = re.compile(r"""error code:?\s*(\d{4})|cf-error-code['"]?>\s*(\d{4})""")
_GATE_TITLE = re.compile(
    r"<title[^>]*>[^<]*(?:verify you are (?:a )?human|are you (?:a )?(?:robot|human)"
    r"|human verification|security check|captcha|just a moment|checking your browser)",
    re.IGNORECASE,
)

GATE_TEXT_LIMIT: Final = 300
"""Below this much readable text, a page carrying a widget *is* the widget.

The distinction the legacy agent drew and this keeps: a CAPTCHA inside a page
with real content is usually a login or contact form, and calling that a
challenge would stop a crawl that nothing was blocking. A widget on a page with
nothing else to read is a gate, and some services serve one with status 200.
"""


def confirms_challenge(raw: str | None) -> bool:
    """Does this ``cf-mitigated`` value confirm a challenge? A token list, read in any case.

    The one reading of the confirming header, shared by the Master Agent and by the retrieval
    layer's status map, so the two can never disagree about what confirms.
    """
    if raw is None:
        return False
    return CONFIRMING_VALUE in {token.strip().lower() for token in raw.split(",")}


def confirming_header_value(response: ResponseObservation) -> str | None:
    """The confirming header's value when it confirms, else ``None``."""
    raw = response.header(CONFIRMING_HEADER)
    return raw if confirms_challenge(raw) else None


def gate_page_reason(body: str) -> str | None:
    """Is this page little more than its widget? Returns why, or ``None``."""
    if _GATE_TITLE.search(body):
        return "a verification title"
    text = readable_text(body)  # linear: the old pattern was quadratic on unclosed tags
    if len(text) < GATE_TEXT_LIMIT:
        return f"{len(text)} characters of readable text"
    return None


def _hits(body: str, markers: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(marker for marker in markers if marker in body)


def _finding(
    code: str,
    summary: str,
    evidence: str,
    *,
    confidence: Confidence,
    basis: EvidenceBasis,
    severity: Severity = Severity.WARNING,
    remediation: str | None = None,
) -> Finding:
    return Finding(
        module=MODULE,
        code=code,
        severity=severity,
        confidence=confidence,
        basis=basis,
        summary=summary,
        evidence=evidence,
        remediation=remediation,
    )


def _error_code(body: str) -> str | None:
    match = _ERROR_CODE.search(body)
    if match is None:
        return None
    return match.group(1) or match.group(2)


def _classify_one(response: ResponseObservation) -> ChallengeDiagnosis:  # noqa: PLR0911, PLR0912
    """One response, classified. The order of the branches is the discipline."""
    body = response.body
    status = response.status or 0
    findings: list[Finding] = []

    confirming = confirming_header_value(response)
    code = _error_code(body)
    managed = _hits(body, MANAGED_MARKERS)
    turnstile = _hits(body, TURNSTILE_MARKERS)
    captcha = _hits(body, CAPTCHA_MARKERS)
    js = _hits(body, JS_MARKERS)
    block = _hits(body, BLOCK_MARKERS)
    geo = _hits(body, GEO_MARKERS)
    redirected_to_challenge = tuple(
        location
        for location in response.redirect_locations
        if "/cdn-cgi/challenge-platform" in location.lower() or "/cdn-cgi/l/chk" in location.lower()
    )

    # -- confirmed ---------------------------------------------------------- #
    if confirming is not None:
        findings.append(
            _finding(
                "challenge_confirmed",
                "The response is a challenge, not the requested file.",
                f"{response.source}: {CONFIRMING_HEADER}: {confirming}",
                confidence=Confidence.CONFIRMED,
                basis=EvidenceBasis.RESPONSE_HEADER,
                severity=Severity.ERROR,
                remediation=STOP_AND_ASK,
            )
        )
        kind, reason = _confirmed_kind(managed, turnstile, captcha, js)
        if reason is not None:
            findings.append(
                _finding(
                    "challenge_kind",
                    f"The challenge is {kind.value.replace('_', ' ')}.",
                    f"{response.source}: {reason}",
                    confidence=Confidence.INDICATED,
                    basis=EvidenceBasis.RESPONSE_BODY,
                )
            )
        return ChallengeDiagnosis(
            challenge_class=kind,
            confidence=Confidence.CONFIRMED,
            findings=tuple(findings),
            error_code=code,
            confirming_header=f"{CONFIRMING_HEADER}: {confirming}",
        )

    # -- a provider error code names itself --------------------------------- #
    if code is not None and code in CLOUDFLARE_ERROR_CODES:
        kind, meaning, remediation = CLOUDFLARE_ERROR_CODES[code]
        findings.append(
            _finding(
                "provider_error_code",
                f"Cloudflare error {code}: {meaning}.",
                f"{response.source}: body contains error code {code}",
                confidence=Confidence.INDICATED,
                basis=EvidenceBasis.RESPONSE_BODY,
                severity=Severity.ERROR,
                remediation=remediation,
            )
        )
        return ChallengeDiagnosis(
            challenge_class=kind,
            confidence=Confidence.INDICATED,
            findings=tuple(findings),
            error_code=code,
        )

    refused = status in REFUSAL_STATUSES

    # -- geography ---------------------------------------------------------- #
    if status == UNAVAILABLE_FOR_LEGAL_REASONS or (geo and refused):
        evidence = (
            f"{response.source}: HTTP 451"
            if status == UNAVAILABLE_FOR_LEGAL_REASONS
            else f"{response.source}: body says {geo[0]!r}"
        )
        findings.append(
            _finding(
                "geographic_restriction",
                "Access appears to depend on where the request came from.",
                evidence,
                confidence=Confidence.INDICATED,
                basis=EvidenceBasis.RESPONSE_BODY,
                severity=Severity.ERROR,
                remediation=NO_LOCATION_WORKAROUND,
            )
        )
        return ChallengeDiagnosis(
            challenge_class=ChallengeClass.BLOCK_PAGE,
            confidence=Confidence.INDICATED,
            findings=tuple(findings),
            error_code=code,
        )

    # -- widgets, on a refusal and on a 200 --------------------------------- #
    widget = _widget_class(turnstile, captcha)
    if widget is not None and refused:
        findings.append(
            _finding(
                "widget_on_a_refusal",
                f"A {widget.value.replace('_', ' ')} widget was served with HTTP {status}.",
                f"{response.source}: {(turnstile or captcha)[0]!r}, no {CONFIRMING_HEADER} header",
                confidence=Confidence.INDICATED,
                basis=EvidenceBasis.RESPONSE_BODY,
                severity=Severity.ERROR,
                remediation=STOP_AND_ASK,
            )
        )
        return ChallengeDiagnosis(widget, Confidence.INDICATED, tuple(findings), error_code=code)

    if widget is not None and 200 <= status < 400:  # noqa: PLR2004 - the success range
        gate = gate_page_reason(body)
        if gate is not None:
            findings.append(
                _finding(
                    "widget_is_the_page",
                    f"A {widget.value.replace('_', ' ')} widget is the whole page.",
                    f"{response.source}: {gate}, HTTP {status}",
                    confidence=Confidence.POSSIBLE,
                    basis=EvidenceBasis.RESPONSE_BODY,
                    remediation=STOP_AND_ASK,
                )
            )
            return ChallengeDiagnosis(widget, Confidence.POSSIBLE, tuple(findings), error_code=code)
        findings.append(
            _finding(
                "widget_on_an_ordinary_page",
                "A verification widget sits on a page with other content, so it is probably a form.",
                f"{response.source}: {(turnstile or captcha)[0]!r} with readable content around it",
                confidence=Confidence.POSSIBLE,
                basis=EvidenceBasis.RESPONSE_BODY,
                severity=Severity.INFO,
            )
        )
        return ChallengeDiagnosis(ChallengeClass.NONE, Confidence.UNKNOWN, tuple(findings))

    # -- block pages -------------------------------------------------------- #
    if block and status in (FORBIDDEN, SERVICE_UNAVAILABLE):
        findings.append(
            _finding(
                "block_page",
                "A firewall block page was served.",
                f"{response.source}: body says {block[0]!r}, HTTP {status}",
                confidence=Confidence.INDICATED,
                basis=EvidenceBasis.RESPONSE_BODY,
                severity=Severity.ERROR,
                remediation=STOP_AND_ASK,
            )
        )
        return ChallengeDiagnosis(
            ChallengeClass.BLOCK_PAGE, Confidence.INDICATED, tuple(findings), error_code=code
        )

    # -- the unconfirmed middle --------------------------------------------- #
    if managed and refused:
        findings.append(
            _finding(
                "managed_challenge_indicated",
                "Managed-challenge markers were served, but no header confirms a challenge.",
                f"{response.source}: {managed[0]!r} on HTTP {status}, no {CONFIRMING_HEADER}",
                confidence=Confidence.POSSIBLE,
                basis=EvidenceBasis.RESPONSE_BODY,
                remediation=ORDINARY_RESTRICTION,
            )
        )
        return ChallengeDiagnosis(
            ChallengeClass.MANAGED_CHALLENGE, Confidence.POSSIBLE, tuple(findings), error_code=code
        )

    if redirected_to_challenge:
        findings.append(
            _finding(
                "redirect_to_a_challenge_path",
                "A redirect pointed at a challenge path.",
                f"{response.source}: {redirected_to_challenge[0][:120]}",
                confidence=Confidence.POSSIBLE,
                basis=EvidenceBasis.RESPONSE_BODY,
                remediation=ORDINARY_RESTRICTION,
            )
        )
        return ChallengeDiagnosis(ChallengeClass.JS_CHALLENGE, Confidence.POSSIBLE, tuple(findings))

    if js and refused:
        findings.append(
            _finding(
                "challenge_text_without_the_header",
                "The page reads like a challenge, but no header confirms one.",
                f"{response.source}: {js[0]!r} on HTTP {status}, no {CONFIRMING_HEADER}",
                confidence=Confidence.POSSIBLE,
                basis=EvidenceBasis.RESPONSE_BODY,
                remediation=ORDINARY_RESTRICTION,
            )
        )
        return ChallengeDiagnosis(ChallengeClass.JS_CHALLENGE, Confidence.POSSIBLE, tuple(findings))

    if status == TOO_MANY_REQUESTS:
        retry_after = response.header("retry-after")
        findings.append(
            _finding(
                "rate_limited",
                "The origin is rate limiting this client.",
                f"{response.source}: HTTP 429"
                + (f", retry-after: {retry_after}" if retry_after else ", no retry-after"),
                confidence=Confidence.INDICATED,
                basis=EvidenceBasis.STATUS_CODE,
                remediation=SLOW_DOWN,
            )
        )
        return ChallengeDiagnosis(ChallengeClass.RATE_LIMIT_PAGE, Confidence.INDICATED, tuple(findings))

    if refused:
        findings.append(
            _finding(
                "refusal_without_a_challenge",
                f"HTTP {status} with nothing confirming a challenge: an ordinary access restriction.",
                f"{response.source}: HTTP {status}, no {CONFIRMING_HEADER}, no interstitial markers",
                confidence=Confidence.INDICATED,
                basis=EvidenceBasis.STATUS_CODE,
                remediation=ORDINARY_RESTRICTION,
            )
        )
        return ChallengeDiagnosis(ChallengeClass.NONE, Confidence.UNKNOWN, tuple(findings))

    return ChallengeDiagnosis(ChallengeClass.NONE, Confidence.UNKNOWN, ())


def _confirmed_kind(
    managed: tuple[str, ...],
    turnstile: tuple[str, ...],
    captcha: tuple[str, ...],
    js: tuple[str, ...],
) -> tuple[ChallengeClass, str | None]:
    """Which kind of confirmed challenge, or ``UNSPECIFIED`` when the body is silent."""
    if managed:
        return ChallengeClass.MANAGED_CHALLENGE, f"managed-challenge marker {managed[0]!r}"
    if turnstile:
        return ChallengeClass.TURNSTILE, f"Turnstile marker {turnstile[0]!r}"
    if captcha:
        return ChallengeClass.INTERACTIVE_CAPTCHA, f"CAPTCHA marker {captcha[0]!r}"
    if js:
        return ChallengeClass.JS_CHALLENGE, f"interstitial text {js[0]!r}"
    return ChallengeClass.UNSPECIFIED, None


def _widget_class(turnstile: tuple[str, ...], captcha: tuple[str, ...]) -> ChallengeClass | None:
    if turnstile:
        return ChallengeClass.TURNSTILE
    if captcha:
        return ChallengeClass.INTERACTIVE_CAPTCHA
    return None


def classify_challenge(observation: Observation) -> ChallengeDiagnosis:
    """Classify the strongest evidence across the responses observed.

    A browser's answer and a plain client's answer may differ, and when they do
    the stronger classification wins — a confirmed challenge in either is a
    confirmed challenge for the origin. The findings from both are kept, so the
    difference itself stays readable.
    """
    diagnoses = [_classify_one(response) for response in observation.responses]
    if not diagnoses:
        return ChallengeDiagnosis(ChallengeClass.NONE, Confidence.UNKNOWN, ())

    rank = {
        Confidence.CONFIRMED: 0,
        Confidence.INDICATED: 1,
        Confidence.POSSIBLE: 2,
        Confidence.UNKNOWN: 3,
    }
    best = min(diagnoses, key=lambda diagnosis: rank[diagnosis.confidence])
    findings = tuple(finding for diagnosis in diagnoses for finding in diagnosis.findings)
    return ChallengeDiagnosis(
        challenge_class=best.challenge_class,
        confidence=best.confidence,
        findings=findings,
        error_code=next((d.error_code for d in diagnoses if d.error_code), None),
        confirming_header=next((d.confirming_header for d in diagnoses if d.confirming_header), None),
    )
