"""The Master Agent's per-outcome explanation: twelve classes, no workaround, no false success."""

from __future__ import annotations

import pytest

from robots_intel.domain.diagnostics.outcome import OutcomeClass, explain_outcome, outcome_class
from robots_intel.domain.diagnostics.safety import circumvention_terms
from robots_intel.domain.status import (
    ESCALATABLE_STATUSES,
    REFUSAL_STATUSES,
    RetrievalStatus,
    may_escalate,
)

REQUIRED = {
    OutcomeClass.SUCCESS,
    OutcomeClass.CLOUDFLARE_CHALLENGE,
    OutcomeClass.CAPTCHA,
    OutcomeClass.ACCESS_DENIED,
    OutcomeClass.RATE_LIMITED,
    OutcomeClass.DNS_FAILURE,
    OutcomeClass.TLS_FAILURE,
    OutcomeClass.CONNECTION_FAILURE,
    OutcomeClass.TIMEOUT,
    OutcomeClass.SERVER_ERROR,
    OutcomeClass.INVALID_CONTENT,
    OutcomeClass.ADAPTER_UNAVAILABLE,
}


def test_the_twelve_required_classes_are_all_reachable() -> None:
    reached = {outcome_class(s) for s in RetrievalStatus} | {
        outcome_class(None),
        outcome_class(RetrievalStatus.CHALLENGE_DETECTED, captcha=True),
    }
    assert reached >= REQUIRED


@pytest.mark.parametrize("status", [*RetrievalStatus, None])
def test_no_explanation_proposes_a_workaround(status: RetrievalStatus | None) -> None:
    guidance = explain_outcome(status)
    for text in (guidance.happened, guidance.retry):
        assert circumvention_terms(text) == (), text


@pytest.mark.parametrize("status", list(RetrievalStatus))
def test_a_fallback_is_eligible_exactly_when_the_ladder_may_escalate(status: RetrievalStatus) -> None:
    assert explain_outcome(status).fallback_eligible is may_escalate(status)


@pytest.mark.parametrize("status", sorted(REFUSAL_STATUSES))
def test_every_refusal_is_a_restriction_with_no_fallback(status: RetrievalStatus) -> None:
    guidance = explain_outcome(status)
    assert guidance.restriction
    assert not guidance.fallback_eligible
    assert not guidance.is_success


@pytest.mark.parametrize("status", sorted(ESCALATABLE_STATUSES))
def test_every_no_answer_failure_is_technical(status: RetrievalStatus) -> None:
    assert not explain_outcome(status).restriction


def test_a_challenge_needs_the_owner_and_is_never_retried() -> None:
    guidance = explain_outcome(RetrievalStatus.CHALLENGE_DETECTED)
    assert guidance.outcome is OutcomeClass.CLOUDFLARE_CHALLENGE
    assert guidance.owner_action
    assert "No automatic retry" in guidance.retry


def test_a_bare_denial_is_not_called_a_cloudflare_challenge() -> None:
    assert outcome_class(RetrievalStatus.ACCESS_DENIED) is OutcomeClass.ACCESS_DENIED
    assert (
        "does not identify a Cloudflare challenge" in explain_outcome(RetrievalStatus.ACCESS_DENIED).happened
    )


def test_only_a_retrieved_file_is_a_success() -> None:
    successes = {s for s in RetrievalStatus if explain_outcome(s).is_success}
    assert successes == {RetrievalStatus.SUCCESS, RetrievalStatus.REDIRECTED_SUCCESS}
    assert not explain_outcome(RetrievalStatus.INVALID_CONTENT).is_success
    assert not explain_outcome(None).is_success


def test_a_rate_limit_is_retried_only_after_retry_after() -> None:
    assert "Retry-After" in explain_outcome(RetrievalStatus.RATE_LIMITED).retry
