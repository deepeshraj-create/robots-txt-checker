"""Root-cause scoring: CF-33, CF-41 and R-08 in ``docs/AUDIT.md``.

CF-33: every conclusion lists supporting *and* contradicting evidence, and the
answer is ``UNKNOWN`` when nothing clearly wins — a tie included, with the
alternatives listed.

R-08: the legacy weights were hand-tuned on mock scenarios and unreliable below
0.6, so the threshold here is 0.6 and a test asserts no named cause is below it.

CF-41: every cause and every failing status has a machine code and a human
explanation.

The scenarios run the real modules over real observations through the
orchestrator, so a renamed finding code breaks a scenario rather than silently
dropping out of the scoring.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.diagnostics.observation import Observation, ResponseObservation
from robots_intel.domain.diagnostics.orchestrator import diagnose
from robots_intel.domain.diagnostics.probe import ProbeEvidence
from robots_intel.domain.diagnostics.rootcause import (
    CAUSE_EXPLANATIONS,
    CODE_RULES,
    FAILURE_EXPLANATIONS,
    MIN_CONFIDENCE,
    NOT_FAILURES,
    STATUS_EVIDENCE,
    analyse_root_cause,
    explain_failure,
    is_failure,
)
from robots_intel.domain.status import (
    Confidence,
    EvidenceBasis,
    NetworkFailureClass,
    RetrievalStatus,
    RootCause,
    Severity,
)

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
URL = "https://example.com/robots.txt"


def answer(
    status: int | None, headers: tuple[tuple[str, str], ...] = (), body: str = "", **kw: object
) -> Observation:
    return Observation(URL, http=ResponseObservation("http", status, headers, body, **kw))  # type: ignore[arg-type]


def cause_of(observation: Observation, status: RetrievalStatus, **kw: object) -> tuple[RootCause, float, str]:
    root = diagnose(observation, status=status, now=NOW, **kw).root_cause  # type: ignore[arg-type]
    assert root is not None
    return root.cause, root.score, root.reason


SCENARIOS: list[tuple[str, Observation, RetrievalStatus, RootCause]] = [
    (
        "confirmed challenge",
        answer(
            403, (("cf-mitigated", "challenge"), ("server", "cloudflare")), "<title>just a moment...</title>"
        ),
        RetrievalStatus.CHALLENGE_DETECTED,
        RootCause.CHALLENGE,
    ),
    (
        "429 with retry-after",
        answer(429, (("retry-after", "30"),), "slow down"),
        RetrievalStatus.RATE_LIMITED,
        RootCause.RATE_LIMITED,
    ),
    ("500", answer(500, (), "oops"), RetrievalStatus.SERVER_ERROR, RootCause.ORIGIN_ERROR),
    (
        "dns",
        answer(None, error="[Errno 11001] getaddrinfo failed"),
        RetrievalStatus.DNS_FAILURE,
        RootCause.DNS_PROBLEM,
    ),
    ("timeout", answer(None, error="timed out"), RetrievalStatus.TIMEOUT, RootCause.NETWORK_PROBLEM),
    ("404", answer(404, (), "not found"), RetrievalStatus.NOT_FOUND, RootCause.ROBOTS_NOT_PUBLISHED),
    (
        "an application shell at /robots.txt",
        answer(
            200,
            (("content-type", "text/html"),),
            "<html><body><div id=root></div><script src=a.js></script></body></html>",
        ),
        RetrievalStatus.INVALID_CONTENT,
        RootCause.CONTENT_NOT_ROBOTS,
    ),
    ("400", answer(400, (), "bad request"), RetrievalStatus.CLIENT_ERROR, RootCause.CLIENT_DEFECT),
    (
        "redirect limit",
        answer(301, (("location", "https://example.com/"),)),
        RetrievalStatus.TOO_MANY_REDIRECTS,
        RootCause.REDIRECT_PROBLEM,
    ),
    (
        "Cloudflare 1009",
        answer(403, (("server", "cloudflare"),), "error code: 1009 the owner has banned your country"),
        RetrievalStatus.ACCESS_DENIED,
        RootCause.GEOGRAPHIC_RESTRICTION,
    ),
    (
        "Cloudflare 1020",
        answer(403, (("server", "cloudflare"),), "error code: 1020 access denied"),
        RetrievalStatus.ACCESS_DENIED,
        RootCause.ACCESS_DENIED_BY_WAF,
    ),
    (
        "a challenge served as a 404",
        answer(404, (("cf-mitigated", "challenge"),)),
        RetrievalStatus.NOT_FOUND,
        RootCause.CHALLENGE,
    ),
]


@pytest.mark.parametrize(
    ("observation", "status", "expected"), [s[1:] for s in SCENARIOS], ids=[s[0] for s in SCENARIOS]
)
def test_cf_33_each_scenario_names_its_cause(
    observation: Observation, status: RetrievalStatus, expected: RootCause
) -> None:
    cause, score, _ = cause_of(observation, status)
    assert cause is expected
    assert score >= MIN_CONFIDENCE


def test_cf_33_a_bare_403_is_unknown_with_the_refusal_as_an_alternative() -> None:
    """A plain 403 says the site refused and nothing about by what. The legacy
    analyser named a WAF; that is more than the evidence says."""
    root = diagnose(
        answer(403, (("server", "nginx"),), "forbidden"), status=RetrievalStatus.ACCESS_DENIED, now=NOW
    ).root_cause
    assert root is not None
    assert root.cause is RootCause.UNKNOWN
    assert root.reason
    assert RootCause.ACCESS_DENIED_BY_WAF in {cause for cause, _ in root.alternatives}


def test_cf_33_a_probe_that_reached_the_origin_contradicts_a_dns_diagnosis() -> None:
    """The legacy contradiction: DNS resolved now, so a DNS cause is cut to a tenth."""
    observation = answer(None, error="[Errno 11001] getaddrinfo failed")
    without = cause_of(observation, RetrievalStatus.DNS_FAILURE)
    with_probe = cause_of(
        observation,
        RetrievalStatus.DNS_FAILURE,
        probe=ProbeEvidence("example.com", 443, "tls", tls_verified=True),
    )
    assert without[0] is RootCause.DNS_PROBLEM
    assert with_probe[0] is RootCause.UNKNOWN


def test_cf_33_a_named_cause_reports_the_evidence_against_it() -> None:
    findings = (
        Finding(
            "challenge",
            "managed_challenge_indicated",
            Severity.ERROR,
            Confidence.INDICATED,
            EvidenceBasis.RESPONSE_BODY,
            "s",
            "e",
        ),
        Finding(
            "challenge",
            "script_page_is_a_challenge",
            Severity.ERROR,
            Confidence.INDICATED,
            EvidenceBasis.RESPONSE_BODY,
            "s",
            "e",
        ),
    )
    root = analyse_root_cause(findings, status=RetrievalStatus.ACCESS_DENIED, answered=True)
    assert root.cause is RootCause.CHALLENGE
    assert [f.code for f in root.contradicting] == ["no_confirming_challenge_header"]
    assert {f.code for f in root.supporting} >= {"managed_challenge_indicated", "script_page_is_a_challenge"}


def _finding(code: str, confidence: Confidence = Confidence.CONFIRMED) -> Finding:
    return Finding("test", code, Severity.ERROR, confidence, EvidenceBasis.STATUS_CODE, "s", "e")


def test_cf_33_a_tie_is_unknown_and_lists_both_alternatives() -> None:
    """Two causes equally supported: the analyser says so rather than picking."""
    root = analyse_root_cause(
        (
            _finding("http_server_error"),
            _finding("http_server_error"),
            _finding("certificate_expired"),
            _finding("certificate_expired"),
        ),
        status=RetrievalStatus.OVERSIZE,
        answered=False,
    )
    assert root.cause is RootCause.UNKNOWN
    assert "equally supported" in root.reason
    named = [cause for cause, _ in root.alternatives]
    assert RootCause.ORIGIN_ERROR in named
    assert RootCause.TLS_PROBLEM in named


def test_r_08_below_the_threshold_is_unknown_and_says_by_how_much() -> None:
    """R-08: 0.6, not the legacy 0.4. A cause at 0.57 is not named."""
    root = analyse_root_cause(
        (_finding("http_server_error", Confidence.INDICATED),),
        status=RetrievalStatus.OVERSIZE,
        answered=True,
    )
    assert root.cause is RootCause.UNKNOWN
    assert "threshold 0.6" in root.reason or "too weak" in root.reason
    assert MIN_CONFIDENCE == 0.6


@settings(max_examples=300, deadline=None)
@given(
    codes=st.lists(
        st.sampled_from([f"{rule.prefix}x" for rule in CODE_RULES] + ["tls_verified", "probe_dns_resolved"]),
        max_size=8,
    ),
    confidences=st.lists(st.sampled_from(list(Confidence)), min_size=8, max_size=8),
    severities=st.lists(st.sampled_from(list(Severity)), min_size=8, max_size=8),
    status=st.sampled_from([s for s in RetrievalStatus if is_failure(s)]),
    answered=st.booleans(),
)
def test_r_08_no_named_cause_is_ever_below_the_threshold(
    codes: list[str],
    confidences: list[Confidence],
    severities: list[Severity],
    status: RetrievalStatus,
    answered: bool,
) -> None:
    findings = tuple(
        Finding("test", code, severities[i], confidences[i], EvidenceBasis.STATUS_CODE, "s", "e")
        for i, code in enumerate(codes)
    )
    root = analyse_root_cause(findings, status=status, answered=answered)
    if root.cause is RootCause.UNKNOWN:
        assert root.score == 0.0
        assert root.reason
        assert root.supporting == ()
    else:
        assert root.score >= MIN_CONFIDENCE
        assert root.is_confident
        assert root.supporting, "a named cause must say what supports it"


def test_cf_33_the_analysis_is_a_pure_function() -> None:
    findings = (_finding("http_server_error"),)
    first = analyse_root_cause(findings, status=RetrievalStatus.SERVER_ERROR, answered=True)
    second = analyse_root_cause(findings, status=RetrievalStatus.SERVER_ERROR, answered=True)
    assert first == second


def test_cf_33_success_has_no_root_cause() -> None:
    with pytest.raises(ValueError, match="not a failure"):
        analyse_root_cause((), status=RetrievalStatus.SUCCESS, answered=True)
    assert (
        diagnose(
            answer(200, (("content-type", "text/plain"),), "user-agent: *"),
            status=RetrievalStatus.SUCCESS,
            now=NOW,
        ).root_cause
        is None
    )


def test_cf_33_specific_code_rules_come_before_the_general_ones() -> None:
    """First match wins, so a prefix listed after a shorter prefix it extends would never fire."""
    prefixes = [rule.prefix for rule in CODE_RULES]
    for later_index, later in enumerate(prefixes):
        for earlier in prefixes[:later_index]:
            assert not later.startswith(earlier), f"{later!r} is shadowed by the earlier {earlier!r}"


def test_cf_33_every_network_failure_class_has_a_rule() -> None:
    for failure in NetworkFailureClass:
        code = f"network_{failure.value}"
        assert any(code.startswith(rule.prefix) for rule in CODE_RULES), code


# --------------------------------------------------------------------------- #
# CF-41
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("cause", list(RootCause))
def test_cf_41_every_cause_has_a_human_explanation(cause: RootCause) -> None:
    assert len(CAUSE_EXPLANATIONS[cause]) > 30


@pytest.mark.parametrize("status", [s for s in RetrievalStatus if s not in NOT_FAILURES])
def test_cf_41_every_failing_status_has_a_code_an_explanation_and_evidence(status: RetrievalStatus) -> None:
    code, explanation = explain_failure(status)
    assert code == status.value
    assert explanation == FAILURE_EXPLANATIONS[status]
    assert status in STATUS_EVIDENCE


@pytest.mark.parametrize("status", sorted(NOT_FAILURES))
def test_cf_41_a_success_has_nothing_to_explain(status: RetrievalStatus) -> None:
    with pytest.raises(ValueError, match="not a failure"):
        explain_failure(status)


def test_cf_41_the_diagnosis_carries_both_halves() -> None:
    diagnosis = diagnose(answer(500, (), "oops"), status=RetrievalStatus.SERVER_ERROR, now=NOW)
    assert diagnosis.failure == ("server_error", FAILURE_EXPLANATIONS[RetrievalStatus.SERVER_ERROR])
    assert diagnosis.root_cause is not None
    assert diagnosis.root_cause.cause.value == "origin_error"
    assert diagnosis.root_cause.explanation == CAUSE_EXPLANATIONS[RootCause.ORIGIN_ERROR]
