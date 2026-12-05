"""Correlate every module's findings into one root cause — or say it is unknown.

CF-33 and R-08 in ``docs/AUDIT.md``, reimplemented from
``cloudflare-master-agent/src/diagnostics/rootcause.js`` (``CAUSES``,
``analyzeRootCause``). CF-41 lives here too: every cause and every failing
retrieval status has a human explanation next to its machine code.

**The method is the legacy one.** Each finding that supports a cause adds a
weight; evidence that rules a cause out multiplies its score down and is
reported as *contradicting* evidence; the best cause is named only if it has
enough evidence, a clear lead and a confidence above the threshold. The legacy
weights were carried over where a code maps to a legacy tag, and are listed in
``CODE_RULES`` so they can be read in one place.

**What changed, and why** (ADR 0014):

* The threshold is **0.6**, not the legacy 0.4. The legacy test report says the
  weights were hand-tuned on mock scenarios and are unreliable below 0.6
  (R-08); naming a cause it could not support would be the dishonest outcome.
* A weight is scaled by the finding's *confidence* and *severity*, which the
  new ``Finding`` carries, instead of the legacy tag lists. An ``INFO`` finding
  never supports a cause; it can only contradict one.
* The retrieval status — what the adapter already classified — is evidence in
  its own right, entered as one synthetic finding so it is reported like any
  other piece of evidence rather than silently tipping the scale.

Pure: no I/O, no clock, no state between calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from robots_intel.domain.diagnostics.models import Finding, RootCauseAnalysis
from robots_intel.domain.status import (
    Confidence,
    EvidenceBasis,
    NetworkFailureClass,
    RetrievalStatus,
    RootCause,
    Severity,
)

__all__ = [
    "CAUSE_EXPLANATIONS",
    "CODE_RULES",
    "CONTRADICTION_RULES",
    "ERROR_CODE_CAUSES",
    "FAILURE_EXPLANATIONS",
    "MIN_CONFIDENCE",
    "MIN_EVIDENCE",
    "MODULE",
    "NOT_FAILURES",
    "STATUS_EVIDENCE",
    "TIE_RATIO",
    "analyse_root_cause",
    "explain_failure",
    "is_failure",
]

MODULE: Final = "root_cause"

MIN_CONFIDENCE: Final = 0.6
"""Below this the answer is ``UNKNOWN``. R-08: the legacy 0.4 named causes the
weights could not support."""

MIN_EVIDENCE: Final = 2.5
"""The least total weight a named cause needs. Legacy value."""

TIE_RATIO: Final = 0.9
"""A runner-up at or above this fraction of the best is a tie, and a tie is
``UNKNOWN``. Legacy value."""

STRONG_EVIDENCE: Final = 6.0
"""Weight at which evidence counts as complete. Below it confidence is scaled
down, so one weak finding with no competitor still does not reach the
threshold. Legacy value."""

MAX_CONFIDENCE: Final = 0.95
"""No conclusion drawn from a client's side of the wire is certain."""

ALTERNATIVES: Final = 3

CONFIDENCE_FACTOR: Final[dict[Confidence, float]] = {
    Confidence.CONFIRMED: 1.0,
    Confidence.INDICATED: 0.75,
    Confidence.POSSIBLE: 0.5,
    Confidence.UNKNOWN: 0.25,
}
"""Legacy ``CONF`` (high 1, medium 0.75, low 0.5), with one more step."""

SEVERITY_FACTOR: Final[dict[Severity, float]] = {
    Severity.ERROR: 1.0,
    Severity.WARNING: 0.6,
    Severity.INFO: 0.0,
}

NOT_FAILURES: Final = frozenset({RetrievalStatus.SUCCESS, RetrievalStatus.REDIRECTED_SUCCESS})
"""Statuses with nothing to diagnose. ``NOT_FOUND`` is *not* here: an absent
file is a fact worth explaining, even though it is not a refusal."""


def is_failure(status: RetrievalStatus) -> bool:
    return status not in NOT_FAILURES


@dataclass(frozen=True, slots=True)
class CodeRule:
    """Findings whose code starts with ``prefix`` support ``cause`` by ``weight``."""

    prefix: str
    cause: RootCause
    weight: float


CODE_RULES: Final[tuple[CodeRule, ...]] = (
    # challenge — legacy CONFIRMED_CHALLENGE / MANAGED_CHALLENGE_INDICATOR 8, SUSPECTED 3
    CodeRule("challenge_confirmed", RootCause.CHALLENGE, 8.0),
    CodeRule("managed_challenge_indicated", RootCause.CHALLENGE, 6.0),
    CodeRule("widget_is_the_page", RootCause.CHALLENGE, 5.0),
    CodeRule("widget_on_a_refusal", RootCause.CHALLENGE, 4.0),
    CodeRule("script_page_is_a_challenge", RootCause.CHALLENGE, 4.0),
    CodeRule("redirect_to_a_challenge_path", RootCause.CHALLENGE, 4.0),
    CodeRule("http_redirect_to_a_challenge", RootCause.CHALLENGE, 4.0),
    CodeRule("challenge_text_without_the_header", RootCause.CHALLENGE, 3.0),
    # refusals — legacy WAF_BLOCK_INDICATOR 5, GEO 5, HTTP_403_UNCONFIRMED 3
    CodeRule("geographic_restriction", RootCause.GEOGRAPHIC_RESTRICTION, 6.0),
    CodeRule("block_page", RootCause.ACCESS_DENIED_BY_WAF, 5.0),
    CodeRule("provider_error_code", RootCause.ACCESS_DENIED_BY_WAF, 4.0),
    CodeRule("refusal_without_a_challenge", RootCause.ACCESS_DENIED_BY_WAF, 2.0),
    CodeRule("http_access_refused", RootCause.ACCESS_DENIED_BY_WAF, 2.0),
    # rate limiting — legacy RATE_LIMITED_429 7
    CodeRule("rate_limit_refusal_retried", RootCause.CLIENT_DEFECT, 3.0),
    CodeRule("rate_limit_refused", RootCause.RATE_LIMITED, 5.0),
    CodeRule("rate_limit_quota_exhausted", RootCause.RATE_LIMITED, 4.0),
    CodeRule("rate_limit_repeatedly_throttled", RootCause.RATE_LIMITED, 3.0),
    CodeRule("http_rate_limited", RootCause.RATE_LIMITED, 3.0),
    CodeRule("behaviour_", RootCause.RATE_LIMITED, 2.0),
    # the network, from the reported error and from the probe
    CodeRule(f"network_{NetworkFailureClass.DNS_FAILURE.value}", RootCause.DNS_PROBLEM, 5.0),
    CodeRule(f"network_{NetworkFailureClass.TLS_FAILURE.value}", RootCause.TLS_PROBLEM, 5.0),
    CodeRule(f"network_{NetworkFailureClass.MALFORMED_RESPONSE.value}", RootCause.ORIGIN_ERROR, 4.0),
    CodeRule("network_", RootCause.NETWORK_PROBLEM, 4.0),
    CodeRule("probe_dns_failed", RootCause.DNS_PROBLEM, 5.0),
    CodeRule("probe_tcp_failed", RootCause.NETWORK_PROBLEM, 5.0),
    CodeRule("probe_tls_failed", RootCause.TLS_PROBLEM, 5.0),
    CodeRule("probe_tls_unverified", RootCause.TLS_PROBLEM, 5.0),
    CodeRule("certificate_", RootCause.TLS_PROBLEM, 4.0),
    CodeRule("tls_outdated_protocol", RootCause.TLS_PROBLEM, 2.0),
    # the origin's answer
    CodeRule("http_server_error", RootCause.ORIGIN_ERROR, 4.0),
    CodeRule("http_robots_not_published", RootCause.ROBOTS_NOT_PUBLISHED, 6.0),
    CodeRule("http_request_rejected_as_malformed", RootCause.CLIENT_DEFECT, 5.0),
    CodeRule("http_client_error", RootCause.CLIENT_DEFECT, 2.0),
    CodeRule("http_redirect_", RootCause.REDIRECT_PROBLEM, 3.0),
    CodeRule("robots_txt_answered_by_a_javascript_application", RootCause.CONTENT_NOT_ROBOTS, 5.0),
    CodeRule("response_html_served_for_robots_txt", RootCause.CONTENT_NOT_ROBOTS, 4.0),
    CodeRule("http_empty_document", RootCause.CONTENT_NOT_ROBOTS, 2.0),
    # ourselves — the request self-check and our own browser
    CodeRule("browser_host_not_allowed", RootCause.BLOCKED_BY_OUR_POLICY, 6.0),
    CodeRule("browser_browser_crashed", RootCause.CLIENT_DEFECT, 4.0),
    CodeRule("browser_browser_unavailable", RootCause.CLIENT_DEFECT, 4.0),
    CodeRule("request_", RootCause.CLIENT_DEFECT, 2.0),
    # what an IP-information provider says (CF-44) — correlation only
    CodeRule("ip_hosting", RootCause.IP_REPUTATION, 3.0),
    CodeRule("ip_relay", RootCause.IP_REPUTATION, 3.0),
    CodeRule("ip_reputation", RootCause.IP_REPUTATION, 3.0),
    CodeRule("ip_country", RootCause.GEOGRAPHIC_RESTRICTION, 2.0),
)
"""First matching prefix wins, so the specific rules come before the general."""


STATUS_EVIDENCE: Final[dict[RetrievalStatus, tuple[RootCause, float]]] = {
    RetrievalStatus.NOT_FOUND: (RootCause.ROBOTS_NOT_PUBLISHED, 8.0),
    RetrievalStatus.CLIENT_ERROR: (RootCause.CLIENT_DEFECT, 3.0),
    RetrievalStatus.RATE_LIMITED: (RootCause.RATE_LIMITED, 7.0),
    RetrievalStatus.SERVER_ERROR: (RootCause.ORIGIN_ERROR, 5.0),
    RetrievalStatus.TIMEOUT: (RootCause.NETWORK_PROBLEM, 4.0),
    RetrievalStatus.DNS_FAILURE: (RootCause.DNS_PROBLEM, 6.0),
    RetrievalStatus.TLS_FAILURE: (RootCause.TLS_PROBLEM, 6.0),
    RetrievalStatus.CONNECTION_FAILURE: (RootCause.NETWORK_PROBLEM, 4.0),
    RetrievalStatus.BLOCKED_BY_POLICY: (RootCause.BLOCKED_BY_OUR_POLICY, 8.0),
    RetrievalStatus.CHALLENGE_DETECTED: (RootCause.CHALLENGE, 6.0),
    RetrievalStatus.ACCESS_DENIED: (RootCause.ACCESS_DENIED_BY_WAF, 3.0),
    RetrievalStatus.INVALID_CONTENT: (RootCause.CONTENT_NOT_ROBOTS, 5.0),
    RetrievalStatus.TOO_MANY_REDIRECTS: (RootCause.REDIRECT_PROBLEM, 6.0),
    RetrievalStatus.OVERSIZE: (RootCause.CONTENT_NOT_ROBOTS, 3.0),
}
"""What the adapter's own classification says. One entry per failing status;
a test asserts none is missing."""


@dataclass(frozen=True, slots=True)
class ContradictionRule:
    """A finding with this code is evidence *against* ``cause``.

    ``factor`` multiplies the cause's score; ``1.0`` records the contradiction
    without discounting, for evidence that only weakens an interpretation.
    """

    code: str
    cause: RootCause
    factor: float


CONTRADICTION_RULES: Final[tuple[ContradictionRule, ...]] = (
    ContradictionRule("probe_dns_resolved", RootCause.DNS_PROBLEM, 0.1),
    ContradictionRule("probe_tcp_connected", RootCause.NETWORK_PROBLEM, 0.5),
    ContradictionRule("probe_tls_verified", RootCause.TLS_PROBLEM, 0.1),
    ContradictionRule("tls_verified", RootCause.TLS_PROBLEM, 0.1),
    # A confirmed challenge says nothing about the file: neither "absent" nor
    # "not a robots.txt" can be read from a page that was not the file.
    ContradictionRule("challenge_confirmed", RootCause.ROBOTS_NOT_PUBLISHED, 0.1),
    ContradictionRule("challenge_confirmed", RootCause.CONTENT_NOT_ROBOTS, 0.1),
)

ERROR_CODE_CAUSES: Final[dict[str, tuple[RootCause, float]]] = {
    "1009": (RootCause.GEOGRAPHIC_RESTRICTION, 8.0),
    "1015": (RootCause.RATE_LIMITED, 7.0),
}
"""Provider error codes whose meaning is more specific than "refused".

``challenges.py`` catalogues the codes; the ones not listed here (1010, 1012,
1020) are access rules and fall to the generic ``provider_error_code`` rule.
Weighted like the legacy class weights they replace (``GEO`` and
``RATE_LIMITED_429``), and they discount the generic refusal: the code says
*why* the request was refused, which "refused" alone does not."""

_PROVIDER_ERROR_CODE: Final = "provider_error_code"
_ANSWERED_CODE: Final = "an_http_answer_arrived"
_NO_CONFIRMING_HEADER: Final = "no_confirming_challenge_header"
_NO_BLOCK_MARKERS: Final = "no_block_page_markers"
_NO_RATE_SIGNAL: Final = "no_rate_limit_signal"
_NO_REFUSAL: Final = "no_refusal_observed"

_RATE_SIGNALS: Final = frozenset(
    {
        "rate_limit_refused",
        "rate_limit_quota_exhausted",
        "rate_limit_repeatedly_throttled",
        "http_rate_limited",
    }
)
_BLOCK_SIGNALS: Final = frozenset({"block_page", "provider_error_code", "geographic_restriction"})
_REFUSING_STATUSES: Final = frozenset(
    {RetrievalStatus.CHALLENGE_DETECTED, RetrievalStatus.ACCESS_DENIED, RetrievalStatus.RATE_LIMITED}
)

# Discounts applied by the structural contradictions below. Legacy values.
_ANSWER_RULES_OUT_DNS_AND_TLS: Final = 0.1
_ANSWER_WEAKENS_NETWORK: Final = 0.5
_SPECIFIC_ERROR_CODE_DISCOUNT: Final = 0.3
_NO_BLOCK_MARKERS_DISCOUNT: Final = 0.5
_NO_RATE_SIGNAL_DISCOUNT: Final = 0.3
_NO_REFUSAL_DISCOUNT: Final = 0.2


CAUSE_EXPLANATIONS: Final[dict[RootCause, str]] = {
    RootCause.ROBOTS_NOT_PUBLISHED: (
        "The origin answered that it publishes no robots.txt. That is an answer, not a failure to reach it."
    ),
    RootCause.CHALLENGE: (
        "The origin, or a service in front of it, answered with a challenge instead of the file. "
        "It is the site's access decision, so retrieval stopped and nothing was attempted against it."
    ),
    RootCause.ACCESS_DENIED_BY_WAF: (
        "The request was refused by a firewall or access rule in front of the origin. The site "
        "decided not to serve this client; only the site owner can change that."
    ),
    RootCause.RATE_LIMITED: (
        "The origin refused because too many requests arrived. The remedy is to send fewer, "
        "later — never to send them differently."
    ),
    RootCause.DNS_PROBLEM: "The host name did not resolve, so no request reached anything.",
    RootCause.TLS_PROBLEM: (
        "The TLS handshake or the certificate failed. Nothing reached the web server, and "
        "certificate verification is never disabled to get past it."
    ),
    RootCause.NETWORK_PROBLEM: (
        "No connection could be completed — refused, reset, unreachable or timed out — before the "
        "origin had a chance to answer."
    ),
    RootCause.ORIGIN_ERROR: "The origin's own server failed while answering.",
    RootCause.REDIRECT_PROBLEM: (
        "The redirect chain could not be followed within the rules: too long, a loop, or a hop "
        "away from robots.txt."
    ),
    RootCause.CONTENT_NOT_ROBOTS: (
        "An answer arrived but it is not a robots.txt — an HTML page, an application shell, an "
        "empty or oversize document."
    ),
    RootCause.BLOCKED_BY_OUR_POLICY: (
        "This system refused the request itself, by its own scope or address rules. The origin "
        "was never asked."
    ),
    RootCause.GEOGRAPHIC_RESTRICTION: (
        "The origin restricts access by location. Only the site owner can grant access; a "
        "change of apparent location is never proposed."
    ),
    RootCause.IP_REPUTATION: (
        "The refusal correlates with what an IP-information provider reports about this system's "
        "address. A correlation, not a reason the origin gave."
    ),
    RootCause.CLIENT_DEFECT: (
        "The evidence points at this system's own request, client or conduct. It is ours to fix."
    ),
    RootCause.UNKNOWN: (
        "The evidence does not single out one cause. Naming one anyway would be a guess, so none is named."
    ),
}
"""CF-41: the human half of every cause. ``RootCause`` values are the machine half."""


FAILURE_EXPLANATIONS: Final[dict[RetrievalStatus, str]] = {
    RetrievalStatus.NOT_FOUND: "The origin answered 404 or 410: it publishes no robots.txt.",
    RetrievalStatus.CLIENT_ERROR: "The origin rejected the request as a client error (4xx).",
    RetrievalStatus.RATE_LIMITED: "The origin answered that it is rate limiting this client.",
    RetrievalStatus.SERVER_ERROR: "The origin answered with a server error (5xx).",
    RetrievalStatus.TIMEOUT: "No answer arrived within the time limit.",
    RetrievalStatus.DNS_FAILURE: "The host name did not resolve.",
    RetrievalStatus.TLS_FAILURE: "The TLS handshake failed or the certificate did not verify.",
    RetrievalStatus.CONNECTION_FAILURE: "The connection was refused, reset or unreachable.",
    RetrievalStatus.BLOCKED_BY_POLICY: "This system refused the URL before sending anything.",
    RetrievalStatus.CHALLENGE_DETECTED: "A challenge was served instead of the file; retrieval stopped.",
    RetrievalStatus.ACCESS_DENIED: "The origin refused access (401, 403 or 451).",
    RetrievalStatus.INVALID_CONTENT: "An answer arrived that is not a robots.txt.",
    RetrievalStatus.TOO_MANY_REDIRECTS: "The redirect chain exceeded the limit.",
    RetrievalStatus.OVERSIZE: "The answer exceeded the size limit.",
}
"""CF-41 for the retrieval axis: every failing status, in words. The status
value is the machine-readable code."""


def explain_failure(status: RetrievalStatus) -> tuple[str, str]:
    """``(machine code, human explanation)`` for a failing status."""
    if not is_failure(status):
        msg = f"{status.value} is not a failure and has nothing to explain"
        raise ValueError(msg)
    return status.value, FAILURE_EXPLANATIONS[status]


# --------------------------------------------------------------------------- #
# the analysis
# --------------------------------------------------------------------------- #


def _rule_for(code: str) -> CodeRule | None:
    return next((rule for rule in CODE_RULES if code.startswith(rule.prefix)), None)


def _weight(finding: Finding, rule: CodeRule) -> float:
    return rule.weight * CONFIDENCE_FACTOR[finding.confidence] * SEVERITY_FACTOR[finding.severity]


def _synthetic(
    code: str, summary: str, evidence: str, *, severity: Severity, confidence: Confidence
) -> Finding:
    return Finding(
        module=MODULE,
        code=code,
        severity=severity,
        confidence=confidence,
        basis=EvidenceBasis.ADAPTER_ERROR,
        summary=summary,
        evidence=evidence,
    )


def _status_finding(status: RetrievalStatus) -> Finding:
    # BLOCKED_BY_POLICY is our own decision, so the only status we can be sure of.
    confidence = Confidence.CONFIRMED if status is RetrievalStatus.BLOCKED_BY_POLICY else Confidence.INDICATED
    return _synthetic(
        f"retrieval_{status.value}",
        FAILURE_EXPLANATIONS[status],
        f"retrieval status: {status.value}",
        severity=Severity.ERROR,
        confidence=confidence,
    )


@dataclass(slots=True)
class _Ledger:
    """Scores, supporting and contradicting evidence, per cause. One call's state."""

    scores: dict[RootCause, float]
    supporting: dict[RootCause, list[Finding]]
    contradicting: dict[RootCause, list[Finding]]

    def support(self, cause: RootCause, weight: float, finding: Finding) -> None:
        if weight <= 0:
            return
        self.scores[cause] = self.scores.get(cause, 0.0) + weight
        self.supporting.setdefault(cause, []).append(finding)

    def contradict(self, cause: RootCause, factor: float, finding: Finding) -> None:
        self.contradicting.setdefault(cause, []).append(finding)
        if cause in self.scores:
            self.scores[cause] *= factor


def _structural_contradictions(
    ledger: _Ledger,
    codes: frozenset[str],
    *,
    status: RetrievalStatus,
    answered: bool,
    error_code: str | None,
) -> None:
    """The legacy contradictions that come from the shape of the evidence."""
    if answered:
        fact = _synthetic(
            _ANSWERED_CODE,
            "An HTTP answer arrived, so the name resolved and a connection completed.",
            "at least one response carried an HTTP status",
            severity=Severity.INFO,
            confidence=Confidence.CONFIRMED,
        )
        ledger.contradict(RootCause.DNS_PROBLEM, _ANSWER_RULES_OUT_DNS_AND_TLS, fact)
        ledger.contradict(RootCause.TLS_PROBLEM, _ANSWER_RULES_OUT_DNS_AND_TLS, fact)
        ledger.contradict(RootCause.NETWORK_PROBLEM, _ANSWER_WEAKENS_NETWORK, fact)

    if status is RetrievalStatus.ACCESS_DENIED and "challenge_confirmed" not in codes:
        ledger.contradict(
            RootCause.CHALLENGE,
            1.0,
            _synthetic(
                _NO_CONFIRMING_HEADER,
                "No cf-mitigated: challenge header: a refusal, not a confirmed challenge.",
                "cf-mitigated absent",
                severity=Severity.INFO,
                confidence=Confidence.CONFIRMED,
            ),
        )
    if error_code in ERROR_CODE_CAUSES:
        ledger.contradict(
            RootCause.ACCESS_DENIED_BY_WAF,
            _SPECIFIC_ERROR_CODE_DISCOUNT,
            _synthetic(
                "a_more_specific_error_code",
                "The provider's error code names a more specific reason than a refusal.",
                f"error code {error_code}",
                severity=Severity.INFO,
                confidence=Confidence.INDICATED,
            ),
        )
    if not codes & _BLOCK_SIGNALS:
        ledger.contradict(
            RootCause.ACCESS_DENIED_BY_WAF,
            _NO_BLOCK_MARKERS_DISCOUNT,
            _synthetic(
                _NO_BLOCK_MARKERS,
                "No firewall block-page marker: a plain refusal can come from any access rule.",
                "no block page, provider error code or location notice",
                severity=Severity.INFO,
                confidence=Confidence.INDICATED,
            ),
        )
    rate_signal = bool(codes & _RATE_SIGNALS) or error_code == "1015"
    if status is not RetrievalStatus.RATE_LIMITED and not rate_signal:
        ledger.contradict(
            RootCause.RATE_LIMITED,
            _NO_RATE_SIGNAL_DISCOUNT,
            _synthetic(
                _NO_RATE_SIGNAL,
                "No 429 and no exhausted quota: our own pace alone does not explain a refusal.",
                "no rate-limit answer observed",
                severity=Severity.INFO,
                confidence=Confidence.INDICATED,
            ),
        )
    if status not in _REFUSING_STATUSES:
        fact = _synthetic(
            _NO_REFUSAL,
            "The origin did not refuse, so what is known about our address explains nothing.",
            f"retrieval status: {status.value}",
            severity=Severity.INFO,
            confidence=Confidence.CONFIRMED,
        )
        ledger.contradict(RootCause.IP_REPUTATION, _NO_REFUSAL_DISCOUNT, fact)
        if "geographic_restriction" not in codes and error_code != "1009":
            ledger.contradict(RootCause.GEOGRAPHIC_RESTRICTION, _NO_REFUSAL_DISCOUNT, fact)


def _unknown(reason: str, ranked: list[tuple[RootCause, float]]) -> RootCauseAnalysis:
    return RootCauseAnalysis(
        cause=RootCause.UNKNOWN,
        score=0.0,
        explanation=f"{CAUSE_EXPLANATIONS[RootCause.UNKNOWN]} {reason}",
        supporting=(),
        contradicting=(),
        alternatives=tuple((cause, round(score, 1)) for cause, score in ranked[:ALTERNATIVES]),
        min_confidence=MIN_CONFIDENCE,
        reason=reason,
    )


def analyse_root_cause(
    findings: tuple[Finding, ...],
    *,
    status: RetrievalStatus,
    answered: bool,
    error_code: str | None = None,
) -> RootCauseAnalysis:
    """Name the cause of one failed retrieval, or answer ``UNKNOWN``.

    ``answered`` is whether any client received an HTTP status — the fact that
    rules out the network causes, carried separately because a finding list
    from a run without the HTTP module would otherwise lose it.
    """
    if not is_failure(status):
        msg = f"{status.value} is not a failure; there is no root cause to find"
        raise ValueError(msg)

    ledger = _Ledger(scores={}, supporting={}, contradicting={})
    cause, weight = STATUS_EVIDENCE[status]
    status_finding = _status_finding(status)
    ledger.support(cause, weight * CONFIDENCE_FACTOR[status_finding.confidence], status_finding)

    for finding in findings:
        rule = _rule_for(finding.code)
        if finding.code == _PROVIDER_ERROR_CODE and error_code in ERROR_CODE_CAUSES:
            specific, specific_weight = ERROR_CODE_CAUSES[error_code]
            rule = CodeRule(_PROVIDER_ERROR_CODE, specific, specific_weight)
        if rule is not None:
            ledger.support(rule.cause, _weight(finding, rule), finding)

    codes = frozenset(finding.code for finding in findings)
    for contradiction in CONTRADICTION_RULES:
        for finding in findings:
            if finding.code == contradiction.code:
                ledger.contradict(contradiction.cause, contradiction.factor, finding)
    _structural_contradictions(ledger, codes, status=status, answered=answered, error_code=error_code)

    ranked = sorted(
        ((cause, score) for cause, score in ledger.scores.items() if score > 0),
        key=lambda item: (-item[1], item[0].value),
    )
    if not ranked:
        return _unknown("No evidence points to any cause.", ranked)
    top_cause, top = ranked[0]
    total = sum(score for _, score in ranked)
    confidence = round(min(MAX_CONFIDENCE, (top / total) * min(1.0, top / STRONG_EVIDENCE)), 2)

    if top < MIN_EVIDENCE:
        return _unknown("The evidence is too weak to name a cause.", ranked)
    if len(ranked) > 1 and ranked[1][1] >= top * TIE_RATIO:
        return _unknown(
            f"Two causes are about equally supported ({top_cause.value}, {ranked[1][0].value}).",
            ranked,
        )
    if confidence < MIN_CONFIDENCE:
        return _unknown(
            f"The best candidate, {top_cause.value}, reaches only {confidence:.2f} "
            f"(threshold {MIN_CONFIDENCE}).",
            ranked,
        )
    return RootCauseAnalysis(
        cause=top_cause,
        score=confidence,
        explanation=CAUSE_EXPLANATIONS[top_cause],
        supporting=tuple(ledger.supporting.get(top_cause, ())),
        contradicting=tuple(ledger.contradicting.get(top_cause, ())),
        alternatives=tuple((cause, round(score, 1)) for cause, score in ranked[1 : 1 + ALTERNATIVES]),
        min_confidence=MIN_CONFIDENCE,
    )
