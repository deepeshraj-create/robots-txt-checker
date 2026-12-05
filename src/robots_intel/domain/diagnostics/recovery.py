"""What may be done next, given a root cause and what the site owner authorised.

CF-35, CF-36 and CF-37 in ``docs/AUDIT.md``, reimplemented from
``cloudflare-master-agent/src/diagnostics/planner.js`` (``planRecoveryV2``,
``ACTIONS``) and ``policy.js`` (``ALLOWED_METHODS``, ``checkRequestedMethods``).

Three rules, each with a test:

* **Only authorised, respectful paths are ever recommended** (CF-35). Waiting,
  slowing down, stopping, fixing our own client, asking the owner, or a path
  the owner explicitly authorised. Every recommendation's text is checked
  against ``safety.REFUSED_VOCABULARY`` by a test that walks every cause under
  every authorisation.
* **A method nobody authorised is refused, not ignored** (CF-36). An owner path
  needs an authorisation reference; a method naming a refused technique is
  refused outright, loudly, as the legacy API refused it with a 400.
* **Human verification is a task, never an action** (CF-37). The plan carries
  a :class:`HumanTask` for a person; nothing in this system reads one and acts.

**Departures from the legacy methods** (ADR 0014). The legacy planner served a
crawler that wanted *pages*, so its owner paths were an approved API, an
approved feed and an authorised browser handoff. This system wants one file,
and the honest owner paths for one file are: the owner supplies a copy, or the
owner allow-lists this client and it asks once more. ``authorized_browser`` is
dropped: a browser rung already stops on a challenge (ADR 0009), so a "handoff"
would stop at the same place. ``approved_api``/``approved_feed`` are not
recognised, and are refused as unknown rather than silently mapped.

Pure: no I/O, no clock.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum, unique
from typing import Final

from robots_intel.domain.diagnostics.models import RootCauseAnalysis
from robots_intel.domain.diagnostics.rate_limit import (
    DEFAULT_POLICY,
    RateLimitDiagnosis,
    RetryPolicy,
    backoff_delay,
)
from robots_intel.domain.diagnostics.safety import circumvention_terms
from robots_intel.domain.errors import RefusedProposalError
from robots_intel.domain.status import RootCause

__all__ = [
    "ALLOWED_METHODS",
    "OWNER_METHODS",
    "Authorization",
    "HumanTask",
    "MethodCheck",
    "Recommendation",
    "RecoveryAction",
    "RecoveryPlan",
    "check_requested_methods",
    "permitted_methods",
    "plan_recovery",
]


@unique
class RecoveryAction(StrEnum):
    NO_RECOVERY_NEEDED = "no_recovery_needed"
    FIX_OUR_CLIENT = "fix_our_client"
    RETRY_WITH_BACKOFF = "retry_with_backoff"
    WAIT_FOR_RETRY_AFTER = "wait_for_retry_after"
    REDUCE_CONCURRENCY = "reduce_concurrency"
    RECHECK_NEXT_RUN = "recheck_next_run"
    USE_OWNER_SUPPLIED_COPY = "use_owner_supplied_copy"
    RETRY_AFTER_OWNER_ALLOW_LISTING = "retry_after_owner_allow_listing"
    HUMAN_VERIFICATION_TASK = "human_verification_task"
    STOP = "stop"
    ESCALATE_TO_OWNER = "escalate_to_owner"


OWNER_SUPPLIED_COPY: Final = "owner_supplied_copy"
OWNER_ALLOW_LISTING: Final = "owner_allow_listing"
HUMAN_VERIFICATION: Final = "human_verification"
BACKOFF: Final = "backoff"
STOP_METHOD: Final = "stop"

ALLOWED_METHODS: Final = (OWNER_SUPPLIED_COPY, OWNER_ALLOW_LISTING, HUMAN_VERIFICATION, BACKOFF, STOP_METHOD)
OWNER_METHODS: Final = frozenset({OWNER_SUPPLIED_COPY, OWNER_ALLOW_LISTING, HUMAN_VERIFICATION})
"""Methods that need the owner's authorisation reference."""

ACCESS_DECISIONS: Final = frozenset(
    {
        RootCause.CHALLENGE,
        RootCause.ACCESS_DENIED_BY_WAF,
        RootCause.GEOGRAPHIC_RESTRICTION,
        RootCause.IP_REPUTATION,
    }
)
"""Causes that are the site's own decision about this client."""


@dataclass(frozen=True, slots=True)
class Authorization:
    """What the site owner agreed to, as the operator recorded it.

    ``reference`` is the operator's pointer to that agreement — a ticket, an
    email, a contract clause. This system cannot check it; it can only refuse
    to proceed without one.
    """

    reference: str | None = None
    methods: tuple[str, ...] = ()

    @property
    def has_reference(self) -> bool:
        return bool(self.reference and self.reference.strip())


@dataclass(frozen=True, slots=True)
class MethodCheck:
    allowed: tuple[str, ...] = ()
    prohibited: tuple[str, ...] = ()
    unknown: tuple[str, ...] = ()
    unauthorised: tuple[str, ...] = ()

    @property
    def refusals(self) -> tuple[str, ...]:
        return (
            *(f"{m!r} describes a refused technique" for m in self.prohibited),
            *(f"{m!r} is not a recognised recovery method" for m in self.unknown),
            *(f"{m!r} needs the site owner's authorisation reference" for m in self.unauthorised),
        )


def check_requested_methods(requested: tuple[str, ...], *, has_reference: bool) -> MethodCheck:
    """Sort requested methods into allowed, prohibited, unknown and unauthorised. CF-36."""
    allowed: list[str] = []
    prohibited: list[str] = []
    unknown: list[str] = []
    unauthorised: list[str] = []
    for raw in requested:
        method = raw.strip().lower()
        if method in ALLOWED_METHODS:
            if method in OWNER_METHODS and not has_reference:
                unauthorised.append(method)
            elif method not in allowed:
                allowed.append(method)
        elif circumvention_terms(method.replace("_", " ")):
            prohibited.append(raw)
        else:
            unknown.append(raw)
    return MethodCheck(tuple(allowed), tuple(prohibited), tuple(unknown), tuple(unauthorised))


def permitted_methods(authorization: Authorization) -> tuple[str, ...]:
    """The methods that may be used, or :class:`RefusedProposalError` naming every refusal."""
    check = check_requested_methods(authorization.methods, has_reference=authorization.has_reference)
    if check.refusals:
        raise RefusedProposalError("the requested recovery methods", reasons=check.refusals)
    return check.allowed


# --------------------------------------------------------------------------- #
# the plan
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class Recommendation:
    action: RecoveryAction
    reason: str
    next_step: str
    expected_outcome: str
    evidence: tuple[str, ...] = ()
    required_authorization: str = "none"
    risk: str = "low"
    human_approval_required: bool = False
    retry_delay_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class HumanTask:
    """Something for an authorised person to do. CF-37.

    Data, not a callback: it has no method that acts, and nothing in this tree
    consumes one to make a request. ``automated`` is always ``False`` and is
    there so a report says so in so many words.
    """

    url: str
    authorization_reference: str
    instructions: str
    state: str = "open"
    automated: bool = field(default=False, init=False)


@dataclass(frozen=True, slots=True)
class RecoveryPlan:
    recommendations: tuple[Recommendation, ...]
    human_task: HumanTask | None = None

    @property
    def primary_action(self) -> RecoveryAction:
        return self.recommendations[0].action

    @property
    def needs_a_person(self) -> bool:
        return self.human_task is not None or any(r.human_approval_required for r in self.recommendations)

    @property
    def texts(self) -> tuple[str, ...]:
        """Every sentence the plan would show, for the refused-vocabulary check."""
        task = (self.human_task.instructions,) if self.human_task else ()
        return (
            *(text for r in self.recommendations for text in (r.reason, r.next_step, r.expected_outcome)),
            *task,
        )


HUMAN_TASK_INSTRUCTIONS: Final = (
    "An authorised person opens this robots.txt in their own browser, completes whatever check the "
    "site itself presents if the site permits that, and records what the file says. This system "
    "takes no action on this task and makes no request because of it."
)

EVIDENCE_LIMIT: Final = 5


def _stop(reason: str, evidence: tuple[str, ...]) -> Recommendation:
    return Recommendation(
        RecoveryAction.STOP,
        reason,
        next_step="Make no further request to this origin in this run.",
        expected_outcome="No further traffic to the origin; the policy is reported as unknown.",
        evidence=evidence,
    )


def _escalate(reason: str, evidence: tuple[str, ...]) -> Recommendation:
    return Recommendation(
        RecoveryAction.ESCALATE_TO_OWNER,
        reason,
        next_step="Contact the site owner with the evidence in this report.",
        expected_outcome="The owner supplies the file, allow-lists this client, or declines.",
        evidence=evidence,
        required_authorization="site owner",
        human_approval_required=True,
    )


def _owner_paths(
    methods: tuple[str, ...], authorization: Authorization, evidence: tuple[str, ...]
) -> Recommendation | None:
    reference = f"owner approval ({authorization.reference})"
    if OWNER_SUPPLIED_COPY in methods:
        return Recommendation(
            RecoveryAction.USE_OWNER_SUPPLIED_COPY,
            "The site owner agreed to supply the robots.txt directly.",
            next_step="Record the copy the owner supplied, labelled as owner-supplied, not retrieved.",
            expected_outcome="The rules are known, from the owner rather than from the wire.",
            evidence=evidence,
            required_authorization=reference,
            human_approval_required=True,
        )
    if OWNER_ALLOW_LISTING in methods:
        return Recommendation(
            RecoveryAction.RETRY_AFTER_OWNER_ALLOW_LISTING,
            "The site owner agreed to allow-list this client by its published identity.",
            next_step="Once the owner confirms, request the file once more with the same identity.",
            expected_outcome="The file is served, or the refusal stands and the origin is left alone.",
            evidence=evidence,
            required_authorization=reference,
            human_approval_required=True,
        )
    return None


def _access_decision(
    analysis: RootCauseAnalysis,
    *,
    url: str,
    methods: tuple[str, ...],
    authorization: Authorization,
    evidence: tuple[str, ...],
) -> RecoveryPlan:
    owner = _owner_paths(methods, authorization, evidence)
    if owner is not None:
        return RecoveryPlan((owner,))
    if analysis.cause is RootCause.CHALLENGE and HUMAN_VERIFICATION in methods:
        task = HumanTask(url, authorization.reference or "", HUMAN_TASK_INSTRUCTIONS)
        return RecoveryPlan(
            (
                Recommendation(
                    RecoveryAction.HUMAN_VERIFICATION_TASK,
                    "A challenge was served and the owner permits a person to look.",
                    next_step="Open the human task. Nothing is done automatically.",
                    expected_outcome="A person records what the file says, where the site permits it.",
                    evidence=evidence,
                    required_authorization=f"owner approval ({authorization.reference})",
                    risk="medium",
                    human_approval_required=True,
                ),
            ),
            human_task=task,
        )
    reasons = {
        RootCause.CHALLENGE: "A challenge is the site's access decision; no authorised path is configured.",
        RootCause.ACCESS_DENIED_BY_WAF: "An access rule refused this client.",
        RootCause.GEOGRAPHIC_RESTRICTION: (
            "The site restricts by location; only the owner can grant access from here."
        ),
        RootCause.IP_REPUTATION: "Access appears restricted for this network; only the owner can change it.",
    }
    return RecoveryPlan(
        (
            _stop(reasons[analysis.cause], evidence),
            _escalate("Ask the site owner for the file or for authorised access.", evidence),
        )
    )


def _retry_later(
    analysis: RootCauseAnalysis, *, attempt: int, policy: RetryPolicy, evidence: tuple[str, ...]
) -> RecoveryPlan:
    delay = backoff_delay(attempt, policy=policy)
    if delay is None:
        return RecoveryPlan((_stop(f"Still failing after {policy.max_retries} retries.", evidence),))
    what = (
        "The origin's server failed." if analysis.cause is RootCause.ORIGIN_ERROR else "The network failed."
    )
    return RecoveryPlan(
        (
            Recommendation(
                RecoveryAction.RETRY_WITH_BACKOFF,
                f"{what} Usually temporary.",
                next_step=f"One more attempt after about {delay:.0f} s ({attempt} of {policy.max_retries}).",
                expected_outcome="A later attempt succeeds once the problem clears.",
                evidence=evidence,
                retry_delay_seconds=delay,
            ),
        )
    )


def _rate_limited(rate_limit: RateLimitDiagnosis | None, evidence: tuple[str, ...]) -> RecoveryPlan:
    slow_down = Recommendation(
        RecoveryAction.REDUCE_CONCURRENCY,
        "The request rate exceeded what the site accepts.",
        next_step="Hold this host to one request at a time and honour Crawl-delay.",
        expected_outcome="Requests stay under the site's limit.",
        evidence=evidence,
    )
    if rate_limit is None or rate_limit.stop:
        return RecoveryPlan((_stop("Rate limited and the retry budget is spent.", evidence), slow_down))
    delay = rate_limit.next_delay_seconds
    source = (
        "the server's Retry-After" if rate_limit.retry_after_seconds is not None else "a conservative wait"
    )
    return RecoveryPlan(
        (
            Recommendation(
                RecoveryAction.WAIT_FOR_RETRY_AFTER,
                f"Rate limited; the wait comes from {source}.",
                next_step=f"Wait {delay:.0f} s, then make one request with the same identity.",
                expected_outcome="The request is accepted after the wait.",
                evidence=evidence,
                retry_delay_seconds=delay,
            ),
            slow_down,
        )
    )


def plan_recovery(  # noqa: PLR0911 - one branch per family of causes reads best flat
    analysis: RootCauseAnalysis,
    *,
    url: str,
    authorization: Authorization | None = None,
    rate_limit: RateLimitDiagnosis | None = None,
    attempt: int = 1,
    policy: RetryPolicy = DEFAULT_POLICY,
) -> RecoveryPlan:
    """The next permitted actions, most important first. Never empty.

    Raises :class:`RefusedProposalError` if the authorisation asks for a method
    that is refused — before any plan is made, so a refused request cannot
    quietly produce a plan without the method it asked for.
    """
    authorization = authorization or Authorization()
    methods = permitted_methods(authorization)
    evidence = tuple(f"{f.module}: {f.code}" for f in analysis.supporting[:EVIDENCE_LIMIT])
    cause = analysis.cause

    if cause is RootCause.ROBOTS_NOT_PUBLISHED:
        return RecoveryPlan(
            (
                Recommendation(
                    RecoveryAction.NO_RECOVERY_NEEDED,
                    "The origin publishes no robots.txt; that is its answer.",
                    next_step="Report the absence. Nothing to retry.",
                    expected_outcome="The report says the file is absent.",
                    evidence=evidence,
                ),
            )
        )
    if cause is RootCause.CLIENT_DEFECT:
        return RecoveryPlan(
            (
                Recommendation(
                    RecoveryAction.FIX_OUR_CLIENT,
                    "The evidence points at this system's own request, client or conduct.",
                    next_step="Review the patch proposal, if any, and fix through normal code review.",
                    expected_outcome="Requests are well-formed and polite.",
                    evidence=evidence,
                    required_authorization="maintainer",
                    human_approval_required=True,
                ),
            )
        )
    if cause is RootCause.BLOCKED_BY_OUR_POLICY:
        return RecoveryPlan(
            (_stop("This system's own scope or address rules refused the URL; that is intended.", evidence),)
        )
    if cause is RootCause.DNS_PROBLEM:
        return RecoveryPlan(
            (
                _stop("The host name does not resolve; nothing reached the website.", evidence),
                Recommendation(
                    RecoveryAction.RECHECK_NEXT_RUN,
                    "Resolution may be failing temporarily.",
                    next_step="Check again in the next scheduled run, not in a loop.",
                    expected_outcome="Confirms whether the name is gone.",
                    evidence=evidence,
                ),
            )
        )
    if cause in {RootCause.TLS_PROBLEM, RootCause.REDIRECT_PROBLEM, RootCause.CONTENT_NOT_ROBOTS}:
        return RecoveryPlan(
            (
                _stop(analysis.explanation, evidence),
                _escalate("Report the problem to the site owner; it is on their side.", evidence),
            )
        )
    if cause in {RootCause.NETWORK_PROBLEM, RootCause.ORIGIN_ERROR}:
        return _retry_later(analysis, attempt=attempt, policy=policy, evidence=evidence)
    if cause is RootCause.RATE_LIMITED:
        return _rate_limited(rate_limit, evidence)
    if cause in ACCESS_DECISIONS:
        return _access_decision(
            analysis, url=url, methods=methods, authorization=authorization, evidence=evidence
        )
    return RecoveryPlan(
        (
            _stop("The cause could not be determined; stopping rather than guessing.", evidence),
            Recommendation(
                RecoveryAction.ESCALATE_TO_OWNER,
                "More evidence is needed before anything else is tried.",
                next_step="Re-run with the network probe enabled, or review the attempts by hand.",
                expected_outcome="Enough evidence to name a cause.",
                required_authorization="operator",
                human_approval_required=True,
            ),
        )
    )
