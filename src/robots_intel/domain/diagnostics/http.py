"""The HTTP layer: what the status, the timing, the size and the chain say.

``docs/AUDIT.md`` CF-17. The legacy ``diagnose/http_request.js`` wrote this as a
category summary — one status, one sentence, one recommendation — and left the
redirect chain as a joined string of destinations. Here it is findings, one per
observation, because the chain is where the interesting failures are and a
joined string cannot carry a per-hop judgement.

The division of labour matters as much as the content. This module says what
happened at the HTTP layer; it does not decide *why* a 403 was a 403. A refusal
status gets a finding that records the refusal and names the module that
explains it — ``challenges.py`` for an interstitial, ``providers.py`` for who
answered, ``rate_limit.py`` for a 429. Nothing here is ever an accusation
against an origin.

Two findings in here exist only because this system reads one file:

* a redirect whose target is not a ``/robots.txt`` has left the only document
  we are allowed to read, and whatever is at the end of that chain must never
  be parsed as a policy;
* 404 and 410 are **INFO**, not errors. RFC 9309 §2.3.1.3 says an unavailable
  robots.txt means the crawler may access anything, so "no robots.txt" is a
  complete and correct answer rather than a failed retrieval.
"""

from __future__ import annotations

from typing import Final

from robots_intel.domain.diagnostics.http_headers import REDIRECT_RANGE, target_url
from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.diagnostics.observation import Observation, RedirectHop, ResponseObservation
from robots_intel.domain.robots.models import MAX_ROBOTS_BYTES
from robots_intel.domain.status import Confidence, EvidenceBasis, Severity
from robots_intel.domain.urls.models import NormalizedUrl

__all__ = [
    "ABSENT_STATUSES",
    "AUTHORIZATION_PATHS",
    "CHALLENGE_PATHS",
    "CLIENT_REQUEST_DEFECTS",
    "MAX_POLITE_REDIRECTS",
    "MODULE",
    "REFUSAL_STATUSES",
    "SLOW_RESPONSE_MS",
    "http_findings",
    "redirect_findings",
    "status_findings",
]

MODULE: Final = "http"
EVIDENCE_LIMIT: Final = 200

STATUS_OK: Final = 200
STATUS_TOO_MANY_REQUESTS: Final = 429
CLIENT_ERROR_FLOOR: Final = 400
SERVER_ERROR_FLOOR: Final = 500

REFUSAL_STATUSES: Final = frozenset({401, 403, 451})
"""Answered and refused: unauthorized, forbidden, unavailable for legal reasons."""

ABSENT_STATUSES: Final = frozenset({404, 410})
"""No such document. Under RFC 9309 section 2.3.1.3 that is an answer, not a failure."""

CLIENT_REQUEST_DEFECTS: Final = frozenset({400, 405, 411, 413, 414, 415, 431})
"""Statuses that mean the request itself was wrong, not that access was refused.

A 400 or a 431 on a GET for one short URL is our bug: a malformed header, a
method the origin does not implement, headers larger than it accepts. Reported
as ``ERROR`` and attributed to us, because retrying an unchanged bad request is
how a crawler earns a block.
"""

SLOW_RESPONSE_MS: Final = 10_000.0
"""When an answer is slow enough to be worth saying so.

Ten seconds. Not a failure — the attempt succeeded — but an origin taking this
long is under load or deliberately tarpitting, and the only decent response to
either is to ask it for less.
"""

MAX_POLITE_REDIRECTS: Final = 5
"""The hop budget, matching ``RobotsOnlyPolicy``'s own and RFC 9309 §2.3.1.2."""

CHALLENGE_PATHS: Final = ("/cdn-cgi/challenge-platform", "/cdn-cgi/l/chk", "/.well-known/captcha")
AUTHORIZATION_PATHS: Final = ("/login", "/signin", "/sign-in", "/auth", "/sso", "/account/login")

_ROBOTS_PATH: Final = "/robots.txt"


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


def _status(
    code: str,
    *,
    severity: Severity,
    summary: str,
    evidence: str,
    remediation: str | None = None,
    confidence: Confidence = Confidence.CONFIRMED,
) -> Finding:
    """A finding read off the status line.

    ``CONFIRMED`` by default and not a contradiction of the confirmation
    discipline: the number is not in doubt and the finding claims nothing
    beyond it. What the number *means* about the origin's intent is another
    module's answer, at another module's confidence.
    """
    return _finding(
        code,
        severity=severity,
        confidence=confidence,
        basis=EvidenceBasis.STATUS_CODE,
        summary=summary,
        evidence=evidence,
        remediation=remediation,
    )


def status_findings(response: ResponseObservation) -> tuple[Finding, ...]:
    """What the status line says, and nothing it does not say.

    One finding, always: every answer gets a line in the report, including the
    successful one, because a diagnosis that is silent about the HTTP layer
    reads the same whether the layer was fine or was never looked at.
    """
    if not response.answered:
        return (
            _finding(
                "http_no_answer",
                severity=Severity.ERROR,
                confidence=Confidence.CONFIRMED,
                basis=EvidenceBasis.ADAPTER_ERROR,
                summary=(
                    "No HTTP answer arrived, so there is no access decision to explain. "
                    "Whatever stopped this is below HTTP: DNS, routing, TCP or TLS."
                ),
                evidence=f"{response.source}: {response.error or 'no status and no error text'}",
                remediation=(
                    "Read the network and TLS diagnoses; this is the one case where a probe is invited."
                ),
            ),
        )
    status = response.status or 0
    timing = f" in {response.elapsed_ms:.0f} ms" if response.elapsed_ms is not None else ""
    size = f", {response.body_bytes} bytes" if response.body_bytes is not None else ""
    evidence = f"{response.source}: HTTP {status}{timing}{size}"
    if response.interrupted:
        return (
            _status(
                "http_answer_interrupted",
                severity=Severity.WARNING,
                summary=(
                    f"HTTP {status} arrived, but its body was cut off or never finished. "
                    "No complete robots.txt was read, and the partial one is not used."
                ),
                evidence=evidence,
                remediation="Retry later with bounded backoff, at most the configured retry budget.",
            ),
        )
    return (_refusal(status, evidence) or _outcome(status, evidence),)


def _refusal(status: int, evidence: str) -> Finding | None:
    """The statuses that are a decision about us, or a verdict on our request.

    Separated from the rest because they share one rule: none of them is
    retried unchanged. A refusal is not a transient error, and a malformed
    request stays malformed.
    """
    if status in CLIENT_REQUEST_DEFECTS:
        return _status(
            "http_request_rejected_as_malformed",
            severity=Severity.ERROR,
            summary=(
                f"HTTP {status}: the origin rejected the request itself rather than refusing "
                "access. On a plain GET for one short URL that is almost always our bug — a "
                "bad header, an unsupported method, headers it will not accept."
            ),
            evidence=evidence,
            remediation=(
                "Fix the request before retrying. Read the request self-check findings "
                "first; an unchanged retry of a malformed request is what earns a block."
            ),
        )
    if status == STATUS_TOO_MANY_REQUESTS:
        return _status(
            "http_rate_limited",
            severity=Severity.WARNING,
            summary="HTTP 429: the origin is refusing because we asked too often.",
            evidence=evidence,
            remediation="Read the rate-limit diagnosis: it owns the wait and the stop condition.",
        )
    if status in REFUSAL_STATUSES:
        return _status(
            "http_access_refused",
            severity=Severity.WARNING,
            summary=(
                f"HTTP {status}: the origin answered and refused. A refusal is not a "
                "transient error and is never retried — what it means is the provider and "
                "challenge diagnoses' answer, not this one's."
            ),
            evidence=evidence,
            remediation=(
                "Stop automated access to this origin and record the refusal. Report the "
                "robots.txt as unknown, which is not permission to crawl."
            ),
        )
    return None


def _outcome(status: int, evidence: str) -> Finding:
    """Everything else: the answer, the absence, the error, the unfinished chain."""
    if status in ABSENT_STATUSES:
        return _status(
            "http_robots_not_published",
            severity=Severity.INFO,
            summary=(
                f"HTTP {status}: this origin publishes no robots.txt. RFC 9309 section "
                "2.3.1.3 makes that a complete answer — an unavailable robots.txt allows "
                "access — and not a failed retrieval."
            ),
            evidence=evidence,
            remediation="Record 'no robots.txt' and do not retry. The absence is the answer.",
        )
    if status >= SERVER_ERROR_FLOOR:
        return _status(
            "http_server_error",
            severity=Severity.WARNING,
            summary=(
                f"HTTP {status}: the origin failed to answer properly. Usually transient, "
                "and the one refusal-shaped exception is a challenge served with a 5xx, "
                "which the challenge diagnosis would have found."
            ),
            evidence=evidence,
            remediation="Retry later with bounded backoff, at most the configured retry budget.",
        )
    if status >= CLIENT_ERROR_FLOOR:
        return _status(
            "http_client_error",
            severity=Severity.WARNING,
            summary=f"HTTP {status}: the request was not served, and the status does not say why.",
            evidence=evidence,
            remediation="Read the provider and challenge diagnoses before deciding anything.",
        )
    if status in REDIRECT_RANGE:
        return _status(
            "http_redirect_not_followed",
            severity=Severity.WARNING,
            summary=(
                f"HTTP {status} came back to the caller, so the chain was not followed to "
                "an answer — the hop budget ran out, a hop was out of scope, or the "
                "adapter was told not to follow."
            ),
            evidence=evidence,
            remediation="Read the redirect findings: the chain says which it was.",
        )
    return _status(
        "http_answered",
        severity=Severity.INFO,
        summary=f"HTTP {status}: the origin served the document.",
        evidence=evidence,
    )


def body_findings(response: ResponseObservation) -> tuple[Finding, ...]:
    """Timing and size. Facts about the answer, not judgements of the origin."""
    found: list[Finding] = []
    if response.elapsed_ms is not None and response.elapsed_ms > SLOW_RESPONSE_MS:
        found.append(
            _finding(
                "http_slow_answer",
                severity=Severity.INFO,
                confidence=Confidence.CONFIRMED,
                basis=EvidenceBasis.TIMING,
                summary=(
                    f"The answer took {response.elapsed_ms / 1000:.1f} s. The origin is under "
                    "load, far away, or holding the connection open on purpose. All three mean "
                    "the same thing for us."
                ),
                evidence=f"{response.source}: {response.elapsed_ms:.0f} ms",
                remediation=(
                    "Ask this host for less: lengthen its interval. Never add parallel "
                    "requests to a slow host."
                ),
            )
        )
    if response.body_bytes is not None and response.body_bytes > MAX_ROBOTS_BYTES:
        found.append(
            _finding(
                "http_robots_over_the_rfc_floor",
                severity=Severity.WARNING,
                confidence=Confidence.CONFIRMED,
                basis=EvidenceBasis.RESPONSE_BODY,
                summary=(
                    f"The document is {response.body_bytes} bytes, past the 500 KiB that RFC "
                    "9309 section 2.5 requires a crawler to parse. Rules beyond that point are "
                    "not parsed, and a group that begins past it is not applied at all."
                ),
                evidence=f"{response.source}: {response.body_bytes} bytes, floor {MAX_ROBOTS_BYTES}",
                remediation=(
                    "Report the document as truncated, with the byte offset. Do not claim a "
                    "policy for rules nobody is required to read."
                ),
            )
        )
    if response.answered and (response.status or 0) == STATUS_OK and response.body_bytes == 0:
        found.append(
            _finding(
                "http_empty_document",
                severity=Severity.INFO,
                confidence=Confidence.CONFIRMED,
                basis=EvidenceBasis.RESPONSE_BODY,
                summary=(
                    "The origin served an empty robots.txt. That is valid and it means "
                    "everything is allowed — an empty file is a policy, not a missing one."
                ),
                evidence=f"{response.source}: HTTP 200, 0 bytes",
            )
        )
    return tuple(found)


def _hop_location(hop: RedirectHop, target: NormalizedUrl | None) -> NormalizedUrl | None:
    """A hop's destination as an absolute URL, when it can be read as one.

    A ``Location`` may be relative. There is no URL resolver in the domain and
    adding one for a diagnosis would be the wrong place for it, so a relative
    location is resolved only in the one shape that matters here: a path
    against the attempt's own origin.
    """
    location = hop.location.strip()
    if not location:
        return None
    if location.startswith("//"):
        # Protocol-relative: the scheme is inherited, which is the one piece a
        # scheme-less normalisation would have to guess at.
        return None if target is None else target_url(f"{target.scheme}:{location}")
    if "://" in location.split("?", 1)[0]:
        return target_url(location)
    if target is None:
        return None
    if not location.startswith("/"):
        return None
    return target_url(f"{target.origin}{location}")


def _contains(path: str, candidates: tuple[str, ...]) -> str | None:
    lowered = path.lower()
    return next((candidate for candidate in candidates if candidate in lowered), None)


def _chain_evidence(hops: tuple[RedirectHop, ...]) -> str:
    """The chain, small enough to survive the evidence cap.

    Every status, then the first and last destination. The full join does not
    fit: seven hops of ordinary URLs is well past 200 characters, and a chain
    cut mid-URL tells a reader less than the two ends plus the shape. Each
    individual hop that is worth a judgement already has its own finding.
    """
    statuses = ",".join(str(hop.status) for hop in hops)
    return f"{len(hops)} hops ({statuses}): {hops[0].location} ... {hops[-1].location}"


def redirect_findings(response: ResponseObservation, *, url: str) -> tuple[Finding, ...]:
    """The chain, hop by hop. CF-17's per-hop half.

    Order matters inside one hop: a challenge path is reported instead of
    "another host", because a redirect to ``/cdn-cgi/challenge-platform`` on a
    different hostname is one fact and not two.
    """
    hops = response.redirect_hops
    if not hops:
        return ()
    target = target_url(url)
    found: list[Finding] = []
    if len(hops) > MAX_POLITE_REDIRECTS:
        found.append(
            _finding(
                "http_redirect_chain_too_long",
                severity=Severity.WARNING,
                confidence=Confidence.CONFIRMED,
                basis=EvidenceBasis.RESPONSE_HEADER,
                summary=(
                    f"{len(hops)} hops, past the budget of {MAX_POLITE_REDIRECTS}. A chain this "
                    "long is a loop or a misconfiguration, and every hop is a request the "
                    "origin's operator did not ask for."
                ),
                evidence=_chain_evidence(hops),
                remediation=(
                    "Stop at the budget and report the chain. Do not raise the limit to reach the end."
                ),
            )
        )
    seen: set[str] = set()
    for index, hop in enumerate(hops, start=1):
        if hop.location in seen:
            found.append(
                _finding(
                    "http_redirect_loop",
                    severity=Severity.WARNING,
                    confidence=Confidence.CONFIRMED,
                    basis=EvidenceBasis.RESPONSE_HEADER,
                    summary=(
                        "The chain returns to a destination it already visited, so it does not "
                        "end. Following it further only repeats requests."
                    ),
                    evidence=f"hop {index}: {hop.status} -> {hop.location} (seen before)",
                    remediation="Stop here and report the retrieval as unknown.",
                )
            )
            break
        seen.add(hop.location)
        found.extend(_one_hop(index, hop, target))
    return tuple(found)


def _one_hop(index: int, hop: RedirectHop, target: NormalizedUrl | None) -> tuple[Finding, ...]:
    where = f"hop {index}: {hop.status} -> {hop.location}"
    destination = _hop_location(hop, target)
    if destination is None:
        return (
            _finding(
                "http_redirect_location_unreadable",
                severity=Severity.WARNING,
                confidence=Confidence.CONFIRMED,
                basis=EvidenceBasis.RESPONSE_HEADER,
                summary=(
                    "A Location header that cannot be read as a URL. The chain cannot be "
                    "followed and cannot be judged."
                ),
                evidence=where,
                remediation="Report the retrieval as unknown. Do not guess at the intended target.",
            ),
        )
    challenge = _contains(destination.path, CHALLENGE_PATHS)
    if challenge is not None:
        return (
            _finding(
                "http_redirect_to_a_challenge",
                severity=Severity.WARNING,
                confidence=Confidence.INDICATED,
                basis=EvidenceBasis.RESPONSE_HEADER,
                summary=(
                    "A hop points at a challenge endpoint. The origin is interposing a check "
                    "rather than serving the file, and this system stops rather than attempting "
                    "the check."
                ),
                evidence=f"{where} (matched {challenge})",
                remediation=(
                    "Stop for this origin and record the challenge. There is no approved way "
                    "to pass it from here."
                ),
            ),
        )
    authorization = _contains(destination.path, AUTHORIZATION_PATHS)
    if authorization is not None:
        return (
            _finding(
                "http_redirect_to_sign_in",
                severity=Severity.WARNING,
                confidence=Confidence.INDICATED,
                basis=EvidenceBasis.RESPONSE_HEADER,
                summary=(
                    "A hop points at a sign-in page, so this origin does not serve its "
                    "robots.txt to the public. A file behind authentication is not a published "
                    "policy."
                ),
                evidence=f"{where} (matched {authorization})",
                remediation=(
                    "Report the robots.txt as unknown. Do not authenticate: an account would "
                    "make this a different client than the one the policy is about."
                ),
            ),
        )
    found: list[Finding] = []
    if destination.path.lower() != _ROBOTS_PATH:
        found.append(
            _finding(
                "http_redirect_leaves_robots_txt",
                severity=Severity.ERROR,
                confidence=Confidence.CONFIRMED,
                basis=EvidenceBasis.RESPONSE_HEADER,
                summary=(
                    "A hop leads somewhere other than a robots.txt. Whatever is at the end of "
                    "this chain is site content, which this system may not read and may never "
                    "parse as a policy. A redirect from /robots.txt to / is the usual shape, "
                    "and it is a soft-404."
                ),
                evidence=f"{where} (path {destination.path or '/'})",
                remediation=(
                    "Stop following the chain and report the retrieval as unknown. The "
                    "retrieval policy refuses the hop; if one was followed, that is a defect."
                ),
            )
        )
    if target is not None and destination.host != target.host:
        found.append(
            _finding(
                "http_redirect_to_another_host",
                severity=Severity.INFO,
                confidence=Confidence.CONFIRMED,
                basis=EvidenceBasis.RESPONSE_HEADER,
                summary=(
                    "A hop leaves the origin. Each host has its own robots.txt, so the file at "
                    "the end governs that host and not the one we asked about."
                ),
                evidence=f"{where} (host {destination.host}, asked {target.host})",
                remediation=(
                    "Record which host actually answered. Do not treat its policy as this "
                    "origin's without saying so."
                ),
            )
        )
    if target is not None and target.scheme == "https" and destination.scheme == "http":
        found.append(
            _finding(
                "http_redirect_downgrades_to_http",
                severity=Severity.WARNING,
                confidence=Confidence.CONFIRMED,
                basis=EvidenceBasis.RESPONSE_HEADER,
                summary=(
                    "A hop downgrades https to http. The document at the end arrives "
                    "unauthenticated and anything on the path can rewrite it, so it cannot be "
                    "trusted to be the origin's policy."
                ),
                evidence=where,
                remediation="Do not follow the downgrade. Report the retrieval as unknown.",
            )
        )
    return tuple(found)


def http_findings(observation: Observation) -> tuple[Finding, ...]:
    """Status, body facts and the chain, for every response. CF-17's entry point."""
    found: list[Finding] = []
    for response in observation.responses:
        found.extend(status_findings(response))
        found.extend(body_findings(response))
        found.extend(redirect_findings(response, url=observation.url))
    return tuple(found)
