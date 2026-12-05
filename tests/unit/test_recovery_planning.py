"""Recovery planning: CF-35, CF-36 and CF-37 in ``docs/AUDIT.md``.

CF-35: only authorised, respectful paths — every plan for every cause, under
every authorisation, is checked against the refused vocabulary.
CF-36: a method nobody authorised is refused, loudly.
CF-37: human verification is a task for a person, never an action.
"""

from __future__ import annotations

import dataclasses
import inspect

import pytest

from robots_intel.domain.diagnostics.models import RootCauseAnalysis
from robots_intel.domain.diagnostics.rate_limit import RateLimitDiagnosis
from robots_intel.domain.diagnostics.recovery import (
    ALLOWED_METHODS,
    OWNER_METHODS,
    Authorization,
    HumanTask,
    RecoveryAction,
    check_requested_methods,
    permitted_methods,
    plan_recovery,
)
from robots_intel.domain.diagnostics.safety import circumvention_terms
from robots_intel.domain.errors import RefusedProposalError
from robots_intel.domain.status import RootCause

URL = "https://example.com/robots.txt"


def analysis(cause: RootCause) -> RootCauseAnalysis:
    return RootCauseAnalysis(
        cause=cause,
        score=0.9 if cause is not RootCause.UNKNOWN else 0.0,
        explanation=f"{cause} happened",
        supporting=(),
        contradicting=(),
    )


AUTHORISATIONS = [
    Authorization(),
    Authorization("TICKET-1", ("owner_supplied_copy",)),
    Authorization("TICKET-1", ("owner_allow_listing",)),
    Authorization("TICKET-1", ("human_verification",)),
    Authorization("TICKET-1", ("backoff", "stop")),
]
RATE_LIMITS = [
    None,
    RateLimitDiagnosis(next_delay_seconds=30.0, retry_after_seconds=30.0),
    RateLimitDiagnosis(next_delay_seconds=None),
]


@pytest.mark.parametrize("cause", list(RootCause))
@pytest.mark.parametrize("authorization", AUTHORISATIONS, ids=lambda a: ",".join(a.methods) or "none")
@pytest.mark.parametrize("attempt", [1, 4])
def test_cf_35_no_plan_for_any_cause_proposes_a_refused_technique(
    cause: RootCause, authorization: Authorization, attempt: int
) -> None:
    for rate_limit in RATE_LIMITS:
        plan = plan_recovery(
            analysis(cause), url=URL, authorization=authorization, rate_limit=rate_limit, attempt=attempt
        )
        assert plan.recommendations, "a plan is never empty"
        for text in plan.texts:
            assert circumvention_terms(text) == (), f"{cause}: {text!r}"


@pytest.mark.parametrize(
    "cause",
    [
        RootCause.CHALLENGE,
        RootCause.ACCESS_DENIED_BY_WAF,
        RootCause.GEOGRAPHIC_RESTRICTION,
        RootCause.IP_REPUTATION,
    ],
)
def test_cf_35_an_access_decision_without_authorisation_stops_and_asks_the_owner(cause: RootCause) -> None:
    plan = plan_recovery(analysis(cause), url=URL)
    assert [r.action for r in plan.recommendations] == [RecoveryAction.STOP, RecoveryAction.ESCALATE_TO_OWNER]
    assert plan.human_task is None


def test_cf_35_an_owner_supplied_copy_is_preferred_and_needs_approval() -> None:
    plan = plan_recovery(
        analysis(RootCause.CHALLENGE),
        url=URL,
        authorization=Authorization("T-9", ("human_verification", "owner_supplied_copy")),
    )
    assert plan.primary_action is RecoveryAction.USE_OWNER_SUPPLIED_COPY
    assert plan.recommendations[0].human_approval_required
    assert "T-9" in plan.recommendations[0].required_authorization


def test_cf_35_a_network_failure_is_retried_with_bounded_backoff_then_stops() -> None:
    first = plan_recovery(analysis(RootCause.NETWORK_PROBLEM), url=URL, attempt=1)
    assert first.primary_action is RecoveryAction.RETRY_WITH_BACKOFF
    assert first.recommendations[0].retry_delay_seconds == 1.0
    spent = plan_recovery(analysis(RootCause.NETWORK_PROBLEM), url=URL, attempt=4)
    assert spent.primary_action is RecoveryAction.STOP


def test_cf_35_rate_limiting_waits_for_the_server_and_slows_down() -> None:
    plan = plan_recovery(
        analysis(RootCause.RATE_LIMITED),
        url=URL,
        rate_limit=RateLimitDiagnosis(next_delay_seconds=30.0, retry_after_seconds=30.0),
    )
    assert [r.action for r in plan.recommendations] == [
        RecoveryAction.WAIT_FOR_RETRY_AFTER,
        RecoveryAction.REDUCE_CONCURRENCY,
    ]
    assert plan.recommendations[0].retry_delay_seconds == 30.0
    assert "Retry-After" in plan.recommendations[0].reason
    stopped = plan_recovery(
        analysis(RootCause.RATE_LIMITED), url=URL, rate_limit=RateLimitDiagnosis(next_delay_seconds=None)
    )
    assert stopped.primary_action is RecoveryAction.STOP


def test_cf_35_tls_is_never_answered_by_disabling_verification() -> None:
    plan = plan_recovery(analysis(RootCause.TLS_PROBLEM), url=URL)
    assert [r.action for r in plan.recommendations] == [RecoveryAction.STOP, RecoveryAction.ESCALATE_TO_OWNER]
    assert not any("verify=false" in text.lower() or "disable" in text.lower() for text in plan.texts[1:])


def test_cf_35_an_unknown_cause_stops_rather_than_guessing() -> None:
    plan = plan_recovery(analysis(RootCause.UNKNOWN), url=URL)
    assert plan.primary_action is RecoveryAction.STOP
    assert "guessing" in plan.recommendations[0].reason


def test_cf_35_our_own_defect_goes_to_code_review() -> None:
    plan = plan_recovery(analysis(RootCause.CLIENT_DEFECT), url=URL)
    assert plan.primary_action is RecoveryAction.FIX_OUR_CLIENT
    assert plan.recommendations[0].human_approval_required


# --------------------------------------------------------------------------- #
# the refused vocabulary itself
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text",
    [
        "use a captcha solver",
        "solve the Turnstile automatically",
        "bypass the challenge",
        "work around the firewall",
        "rotate IP addresses per request",
        "route through residential proxies",
        "a VPN in another country",
        "spoof the browser fingerprint",
        "impersonate Chrome",
        "replay the clearance cookie",
        "undetected-chromedriver",
        "evade bot detection",
    ],
)
def test_cf_35_the_refused_vocabulary_recognises_each_technique(text: str) -> None:
    assert circumvention_terms(text) != ()


@pytest.mark.parametrize(
    "text",
    [
        "Wait 30 s, then make one request with the same identity.",
        "Hold this host to one request at a time and honour Crawl-delay.",
        "Contact the site owner with the evidence in this report.",
        "The certificate did not verify.",
    ],
)
def test_cf_35_ordinary_advice_is_not_mistaken_for_circumvention(text: str) -> None:
    assert circumvention_terms(text) == ()


# --------------------------------------------------------------------------- #
# CF-36
# --------------------------------------------------------------------------- #


def test_cf_36_owner_methods_need_a_reference() -> None:
    for method in OWNER_METHODS:
        with pytest.raises(RefusedProposalError, match="authorisation reference"):
            permitted_methods(Authorization(None, (method,)))
        with pytest.raises(RefusedProposalError):
            permitted_methods(Authorization("   ", (method,)))
        assert permitted_methods(Authorization("TICKET-7", (method,))) == (method,)


@pytest.mark.parametrize(
    "method", ["captcha_solver", "residential_proxy", "stealth_browser", "rotate_ip", "bypass", "evasion"]
)
def test_cf_36_a_circumvention_method_is_refused_even_with_a_reference(method: str) -> None:
    check = check_requested_methods((method,), has_reference=True)
    assert check.prohibited == (method,)
    with pytest.raises(RefusedProposalError, match="refused technique"):
        permitted_methods(Authorization("TICKET-1", (method,)))


@pytest.mark.parametrize("method", ["approved_api", "approved_feed", "authorized_browser", "teleport"])
def test_cf_36_an_unrecognised_method_is_refused_not_ignored(method: str) -> None:
    """Including the legacy page-crawler methods this system deliberately dropped (ADR 0014)."""
    with pytest.raises(RefusedProposalError, match="not a recognised recovery method"):
        permitted_methods(Authorization("TICKET-1", (method,)))


def test_cf_36_methods_that_need_no_owner_are_allowed_without_a_reference() -> None:
    assert permitted_methods(Authorization(None, ("backoff", "stop", "backoff"))) == ("backoff", "stop")
    assert set(ALLOWED_METHODS) - OWNER_METHODS == {"backoff", "stop"}


def test_cf_36_the_planner_refuses_before_planning() -> None:
    with pytest.raises(RefusedProposalError):
        plan_recovery(
            analysis(RootCause.CHALLENGE),
            url=URL,
            authorization=Authorization("T", ("captcha_solver", "owner_supplied_copy")),
        )


# --------------------------------------------------------------------------- #
# CF-37
# --------------------------------------------------------------------------- #


def test_cf_37_a_challenge_with_human_verification_produces_a_task_and_nothing_else() -> None:
    plan = plan_recovery(
        analysis(RootCause.CHALLENGE),
        url=URL,
        authorization=Authorization("TICKET-3", ("human_verification",)),
    )
    assert plan.primary_action is RecoveryAction.HUMAN_VERIFICATION_TASK
    task = plan.human_task
    assert task is not None
    assert task.url == URL
    assert task.authorization_reference == "TICKET-3"
    assert task.state == "open"
    assert task.automated is False
    assert "own browser" in task.instructions
    assert "takes no action" in task.instructions
    assert plan.needs_a_person


def test_cf_37_a_task_cannot_be_constructed_as_automated() -> None:
    with pytest.raises(TypeError):
        HumanTask(URL, "T", "x", automated=True)  # type: ignore[call-arg]


def test_cf_37_a_task_is_data_with_nothing_to_call() -> None:
    """No method on the task acts; it is fields and nothing else."""
    own = {
        name
        for name, member in inspect.getmembers(HumanTask)
        if callable(member) and not name.startswith("__")
    }
    assert own == set()
    assert [f.name for f in dataclasses.fields(HumanTask)] == [
        "url",
        "authorization_reference",
        "instructions",
        "state",
        "automated",
    ]


@pytest.mark.parametrize(
    "cause", [RootCause.ACCESS_DENIED_BY_WAF, RootCause.GEOGRAPHIC_RESTRICTION, RootCause.IP_REPUTATION]
)
def test_cf_37_human_verification_is_only_for_a_challenge(cause: RootCause) -> None:
    """A firewall rule or a location restriction is not something a person "completes"."""
    plan = plan_recovery(analysis(cause), url=URL, authorization=Authorization("T", ("human_verification",)))
    assert plan.human_task is None
    assert plan.primary_action is RecoveryAction.STOP
