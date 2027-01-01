"""Why no HTTP answer arrived — classified from the words the client gave us.

CF-09 and CF-10 in ``docs/AUDIT.md`` §5.2, ported from
``cloudflare-master-agent/src/diagnostics/network.js`` (``classifyNetworkError``,
``analyzeReportedNetworkError``).

**What this module is for, and what it is not.** The three retrieval adapters
already classify their own failures, and they do it from *typed exceptions* —
``ssl.SSLError`` through a cause chain for httpx, curl's own codes, Chromium's
``net::`` codes. That is better evidence than text and it stays where it is.
This module classifies an error *string*: one reported by a caller who made the
request elsewhere (CF-10 — "no request made" is the point of it), or one raised
by the active probe, which has no exception hierarchy of its own to offer.

So the two live side by side on purpose, and
``tests/unit/test_network_diagnosis.py`` asserts they agree: every message the
adapters produce for a given ``RetrievalStatus`` must classify here to a
``NetworkFailureClass`` that maps back to the same status. A fine
classification that contradicted the coarse one the ladder acts on would be
worse than no fine classification at all.

**One departure from the legacy regexes.** They match bare substrings — ``dns``,
``cert``, ``reset`` — anywhere in the message, so "connection reset by the DNS
server's proxy" classified as a DNS failure and "an uncertain outcome" as TLS.
The patterns here are bounded, and the test file carries the sentences that used
to be misread.

Nothing here performs I/O, reads a clock or raises.
"""

from __future__ import annotations

import re
from typing import Final

from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.diagnostics.observation import Observation, ResponseObservation
from robots_intel.domain.status import (
    Confidence,
    EvidenceBasis,
    NetworkFailureClass,
    RetrievalStatus,
    RootCause,
    Severity,
)

MODULE: Final = "network"

EVIDENCE_LIMIT: Final = 200
"""How much of an error message is quoted. Long enough to identify it, short
enough that a stack trace in the text cannot fill a report."""


# --------------------------------------------------------------------------- #
# the patterns
# --------------------------------------------------------------------------- #
# Order is the classification. A message naming two things is read as the
# earlier one, so the list runs from the most specific cause to the least:
# a name that never resolved, then a refused certificate, then the ways a
# connection fails, then "the bytes were not HTTP".
#
# Bounded, not bare substrings. ``\b`` around short tokens such as ``dns``,
# ``tls`` and ``reset`` is the whole difference between this and the legacy
# regexes; see the module docstring.

_PATTERNS: Final[tuple[tuple[NetworkFailureClass, re.Pattern[str]], ...]] = (
    (
        NetworkFailureClass.DNS_FAILURE,
        re.compile(
            r"\benotfound\b|\beai_again\b|\beai_noname\b|\bnxdomain\b|\bservfail\b"
            r"|\bgetaddrinfo\b|\bdns\s+(?:lookup|resolution|query)\b"
            r"|name or service not known|temporary failure in name resolution"
            r"|could not resolve|resolve host|name not resolved|name_not_resolved"
            r"|name_resolution_failed|domain name not found|no such host"
        ),
    ),
    (
        NetworkFailureClass.TLS_FAILURE,
        re.compile(
            # ``openssl`` and ``boringssl`` spelled out: ``\bssl\b`` does not
            # match inside them, and curl's own wording is "OpenSSL/3.0: ...".
            r"\bssl\b|openssl|boringssl|\btls\b|tlsv1|\bcertificate\b|\bcert_"
            r"|err_cert|err_ssl|\beproto\b|self.signed|unable_to_verify"
            r"|unable to get local issuer|certificate verify failed"
            r"|\bhandshake\b|\baltname\b|wrong_version_number"
            # Python's ``ssl.CertificateError`` says "hostname 'a' doesn't
            # match 'b'" and names neither TLS nor a certificate.
            r"|hostname\b[^|]{0,80}?(?:mismatch|does ?n[o']?t match)"
            r"|hostname/ip does not match"
        ),
    ),
    (
        NetworkFailureClass.CONNECT_TIMEOUT,
        re.compile(r"\betimedout\b|\btimed out\b|\btimeout\b|connect_timeout"),
    ),
    (
        NetworkFailureClass.CONNECTION_REFUSED,
        re.compile(r"\beconnrefused\b|connection refused|\brefused\b|connection_refused"),
    ),
    (
        NetworkFailureClass.CONNECTION_RESET,
        re.compile(
            r"\beconnreset\b|connection reset|\bepipe\b|broken pipe"
            r"|socket hang up|und_err_socket|connection_reset|connection_closed"
            r"|server (?:closed|disconnected)|peer closed"
        ),
    ),
    (
        NetworkFailureClass.NETWORK_UNREACHABLE,
        re.compile(
            r"\benetunreach\b|\behostunreach\b|network is unreachable"
            r"|host is unreachable|no route to host|network_changed|internet_disconnected"
        ),
    ),
    (
        NetworkFailureClass.MALFORMED_RESPONSE,
        re.compile(
            r"\bhpe_|parse error|invalid header|malformed|invalid_http_response"
            r"|invalid_chunked_encoding|protocol error"
        ),
    ),
)

RETRIEVAL_STATUS_FOR_NETWORK_FAILURE: Final[dict[NetworkFailureClass, RetrievalStatus]] = {
    NetworkFailureClass.DNS_FAILURE: RetrievalStatus.DNS_FAILURE,
    NetworkFailureClass.TLS_FAILURE: RetrievalStatus.TLS_FAILURE,
    NetworkFailureClass.CONNECT_TIMEOUT: RetrievalStatus.TIMEOUT,
    NetworkFailureClass.CONNECTION_REFUSED: RetrievalStatus.CONNECTION_FAILURE,
    NetworkFailureClass.CONNECTION_RESET: RetrievalStatus.CONNECTION_FAILURE,
    NetworkFailureClass.NETWORK_UNREACHABLE: RetrievalStatus.CONNECTION_FAILURE,
    NetworkFailureClass.MALFORMED_RESPONSE: RetrievalStatus.INVALID_CONTENT,
    NetworkFailureClass.UNCLASSIFIED: RetrievalStatus.CONNECTION_FAILURE,
}
"""The coarse status each fine class belongs to.

Total by construction, and a test asserts it covers the enum: a new
``NetworkFailureClass`` without a status here would otherwise be a silent
``KeyError`` in a report.
"""

ROOT_CAUSE_FOR_NETWORK_FAILURE: Final[dict[NetworkFailureClass, RootCause]] = {
    NetworkFailureClass.DNS_FAILURE: RootCause.DNS_PROBLEM,
    NetworkFailureClass.TLS_FAILURE: RootCause.TLS_PROBLEM,
    NetworkFailureClass.CONNECT_TIMEOUT: RootCause.NETWORK_PROBLEM,
    NetworkFailureClass.CONNECTION_REFUSED: RootCause.NETWORK_PROBLEM,
    NetworkFailureClass.CONNECTION_RESET: RootCause.NETWORK_PROBLEM,
    NetworkFailureClass.NETWORK_UNREACHABLE: RootCause.NETWORK_PROBLEM,
    NetworkFailureClass.MALFORMED_RESPONSE: RootCause.ORIGIN_ERROR,
    NetworkFailureClass.UNCLASSIFIED: RootCause.NETWORK_PROBLEM,
}


# --------------------------------------------------------------------------- #
# what to tell the operator
# --------------------------------------------------------------------------- #
# None of these proposes a way around a refusal, because none of these *is* a
# refusal: every class here happened before the origin had the chance to decide
# anything. That is the single most useful thing a report can say about them,
# and ``EXPLANATIONS`` says it in each one.

NEVER_DISABLE_VERIFICATION: Final = (
    "Check the certificate itself — expired, wrong host, or a chain this client "
    "does not trust — and this client's CA store. Do not disable certificate "
    "verification, and do not pass an unverified connection to a retrieval."
)

EXPLANATIONS: Final[dict[NetworkFailureClass, tuple[str, str]]] = {
    NetworkFailureClass.DNS_FAILURE: (
        "The host name did not resolve, so nothing reached the site or any provider "
        "in front of it. This is not an access decision.",
        "Check the spelling and the resolver. The site may no longer exist; if so, "
        "stop asking rather than retrying.",
    ),
    NetworkFailureClass.TLS_FAILURE: (
        "The connection opened and TLS refused it. A site-side or client-side "
        "certificate problem, decided before any HTTP request was sent.",
        NEVER_DISABLE_VERIFICATION,
    ),
    NetworkFailureClass.CONNECT_TIMEOUT: (
        "Nothing answered in time. The origin may be down, or a firewall may be "
        "dropping the connection without replying.",
        "Retry later with bounded backoff. Do not shorten the interval.",
    ),
    NetworkFailureClass.CONNECTION_REFUSED: (
        "Something answered the connection attempt with a refusal, which means "
        "nothing is listening on that port.",
        "Check the scheme and port. A refusal here is a configuration fact, so "
        "retrying immediately will get the same answer.",
    ),
    NetworkFailureClass.CONNECTION_RESET: (
        "An established connection was dropped before an answer arrived. A "
        "middlebox, a load balancer or the origin itself closed it.",
        "Retry later with bounded backoff. If it repeats at the same point, report it to the site owner.",
    ),
    NetworkFailureClass.NETWORK_UNREACHABLE: (
        "There was no route to the host. This is usually local to us and says nothing about the origin.",
        "Check local connectivity, routing and any proxy before concluding anything about the site.",
    ),
    NetworkFailureClass.MALFORMED_RESPONSE: (
        "Bytes arrived that are not valid HTTP. A server or gateway defect, not a "
        "decision about this client.",
        "Retry later, and report it to the site owner if it persists.",
    ),
    NetworkFailureClass.UNCLASSIFIED: (
        "The request failed before an HTTP answer and the error text does not say "
        "how. Recorded as unclassified rather than guessed.",
        "Run the active probe to find out where it fails: DNS, TCP or TLS.",
    ),
}

BEFORE_ANY_DECISION: Final = (
    "No HTTP answer arrived, so the origin never decided anything about this "
    "client. Nothing here is a challenge, a block or a robots.txt rule."
)


def classify_network_error(text: str | None) -> NetworkFailureClass | None:
    """Which kind of failure the message describes, or ``None`` if there is none.

    ``None`` for an empty or whitespace-only input, because "no error" and "an
    error I could not classify" are different facts and
    ``NetworkFailureClass.UNCLASSIFIED`` is the second one.
    """
    if text is None:
        return None
    message = text.strip().lower()
    if not message:
        return None
    for failure, pattern in _PATTERNS:
        if pattern.search(message):
            return failure
    return NetworkFailureClass.UNCLASSIFIED


def _finding(
    failure: NetworkFailureClass,
    *,
    source: str,
    evidence: str,
    basis: EvidenceBasis,
    confidence: Confidence,
) -> Finding:
    explanation, remediation = EXPLANATIONS[failure]
    return Finding(
        module=MODULE,
        code=f"network_{failure.value}",
        severity=Severity.ERROR,
        confidence=confidence,
        basis=basis,
        summary=f"{explanation} {BEFORE_ANY_DECISION}",
        evidence=f"{source}: {evidence[:EVIDENCE_LIMIT]}",
        remediation=remediation,
    )


def diagnose_reported_error(
    text: str | None,
    *,
    source: str = "reported",
) -> tuple[NetworkFailureClass | None, tuple[Finding, ...]]:
    """CF-10: classify an error somebody else's client reported.

    No request is made and none is needed — which is the capability. The
    confidence is ``INDICATED`` and never higher: the text is a description of
    a failure, not the failure itself, and a caller can mis-report or truncate
    it.
    """
    failure = classify_network_error(text)
    if failure is None:
        return None, ()
    finding = _finding(
        failure,
        source=source,
        evidence=(text or "").strip(),
        basis=EvidenceBasis.ADAPTER_ERROR,
        confidence=Confidence.INDICATED,
    )
    return failure, (finding,)


def diagnose_observed_errors(observation: Observation) -> tuple[Finding, ...]:
    """Every network failure visible in an observation, across both clients.

    A plain client and a browser failing differently on the same URL is itself
    evidence, so both are classified and both findings are kept.
    """
    findings: list[Finding] = []
    for response in observation.responses:
        if response.interrupted:
            # An answer did arrive, so none of this module's explanations holds. The HTTP module
            # says what happened (``http_answer_interrupted``).
            continue
        _, found = diagnose_reported_error(response.error, source=response.source)
        findings.extend(found)
    if observation.reported_error is not None:
        _, found = diagnose_reported_error(observation.reported_error, source="reported")
        findings.extend(found)
    return tuple(findings)


def answered(response: ResponseObservation | None) -> bool:
    """Did this client get an HTTP answer at all?

    The question every caller of this module should ask first: a status, however
    unwelcome, means the network worked and nothing in this module applies.
    """
    return response is not None and response.answered


PROBEABLE_STATUSES: Final[frozenset[RetrievalStatus]] = frozenset(
    {
        RetrievalStatus.DNS_FAILURE,
        RetrievalStatus.TLS_FAILURE,
        RetrievalStatus.CONNECTION_FAILURE,
        RetrievalStatus.TIMEOUT,
    }
)
"""The four statuses that mean no HTTP answer arrived.

Every other status is an answer, and an answer makes the probe pointless — so
it would be nothing but an extra connection to an origin that already spoke.
"""


def should_probe(status: RetrievalStatus) -> bool:
    """May the active probe run after this status?

    Allow-list, for the same reason ``may_escalate`` is one: the probe opens a
    TCP connection and a TLS handshake, and that is only ever justified when
    the retrieval got *no answer*. After any answer from the origin — a 403, a
    challenge, a 404, a 500 — the question the probe asks has already been
    answered, and asking it again is traffic the origin did not invite.

    Deliberately narrower than ``ESCALATABLE_STATUSES``: ``DNS_FAILURE`` is in
    this set and not in that one, because a probe *explains* a name that does
    not resolve while a second adapter would only fail at it again.
    """
    return status in PROBEABLE_STATUSES
