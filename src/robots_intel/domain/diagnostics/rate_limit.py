"""How long to wait, and when to stop asking.

``docs/AUDIT.md`` CF-19 and CF-20. The decision this module makes is the only
one in the diagnostics package that changes what the system *does* rather than
what it reports, so the properties matter more than the findings:

* the delay grows with the attempt and never shrinks, whatever the jitter;
* it is capped, so no header and no arithmetic can stall a run forever;
* an explicit ``Retry-After`` wins over our own backoff, because the origin
  knows when it is ready and we are guessing;
* a refusal — 401, 403, 451 — is never retried at all. It is not a delay.

Pure, like the rest of the package: no clock, no sleeping, no randomness. The
jitter arrives as a number in ``[-1, 1]`` that the caller drew, which is what
makes "the delay never shrinks" a property a test can check at both extremes
rather than a claim about a random number generator.

One defect of the legacy module is fixed here rather than reproduced. Its
``analyzeRateLimit`` computed a delay for a failed attempt with no status and
then reported ``retryable: false, nextDelayMs: null, stop: false`` — not
retryable, no delay, and not stopping, which is three answers and no decision.
Here ``stop`` is exactly ``next_delay_seconds is None``, so the three can never
disagree.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from robots_intel.domain.diagnostics.http_headers import parse_retry_after
from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.diagnostics.observation import ResponseObservation
from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.status import Confidence, EvidenceBasis, Severity

__all__ = [
    "CONSECUTIVE_REFUSAL_LIMIT",
    "LOW_QUOTA",
    "MAX_JITTER_FRACTION",
    "MODULE",
    "NEVER_RETRIED",
    "RATE_LIMIT_HEADERS",
    "REPEATED_THROTTLE_LIMIT",
    "RateLimitDiagnosis",
    "RetryPolicy",
    "analyse_rate_limit",
    "backoff_delay",
    "next_delay",
]

MODULE: Final = "rate_limit"
EVIDENCE_LIMIT: Final = 200

STATUS_TOO_MANY_REQUESTS: Final = 429
SERVER_ERROR_FLOOR: Final = 500

NEVER_RETRIED: Final = frozenset({401, 403, 451})
"""Statuses that mean *no*, not *not yet*.

Retrying a refusal is the behaviour that turns a 403 into a block, and it is
the legacy crawler's own defect (``history.repeated_403`` existed because the
other half of that codebase did exactly this).
"""

CONSECUTIVE_REFUSAL_LIMIT: Final = 3
"""Three refusals in a row is no longer a coincidence: something is retrying."""

MAX_JITTER_FRACTION: Final = 0.5
"""At half, a jittered delay could reach zero. A delay that can be zero is not one."""

REPEATED_THROTTLE_LIMIT: Final = 2
"""One 429 finds a limit. Two means the configured rate is wrong for this host."""

LOW_QUOTA: Final = 5
"""``RateLimit-Remaining`` at or below this is worth a warning while there is
still room to slow down. Above it the number is just telemetry."""

RATE_LIMIT_HEADERS: Final = (
    "ratelimit-limit",
    "ratelimit-remaining",
    "ratelimit-reset",
    "ratelimit-policy",
    "x-ratelimit-limit",
    "x-ratelimit-remaining",
    "x-ratelimit-reset",
    "retry-after",
)
"""The quota headers, both the RFC 9239-draft spelling and the ``x-`` one.

Recorded verbatim in the diagnosis: they are the origin's own statement of what
it will tolerate, which is better evidence than anything we can infer.
"""

_REMAINING_HEADERS: Final = ("ratelimit-remaining", "x-ratelimit-remaining")


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """The retry budget. Every field is a bound, not a target.

    The defaults are the legacy module's (``DEFAULT_RETRY``): three retries, a
    second to start, a factor of four, a tenth of an hour as the cap, twenty
    per cent of jitter. They are kept because they are already conservative —
    a factor of four reaches the cap in four attempts, so the budget is spent
    long before the delay becomes absurd.
    """

    max_retries: int = 3
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 600.0
    factor: float = 4.0
    jitter_fraction: float = 0.2

    def __post_init__(self) -> None:
        if self.max_retries < 0:
            msg = f"max_retries must not be negative, got {self.max_retries}"
            raise ConfigurationError(msg)
        if self.base_delay_seconds <= 0:
            msg = f"base_delay_seconds must be positive, got {self.base_delay_seconds}"
            raise ConfigurationError(msg)
        if self.max_delay_seconds < self.base_delay_seconds:
            msg = (
                f"max_delay_seconds ({self.max_delay_seconds}) is below base_delay_seconds "
                f"({self.base_delay_seconds}), which would cap the first wait"
            )
            raise ConfigurationError(msg)
        if self.factor < 1.0:
            msg = f"factor must be at least 1.0 or the delay would shrink, got {self.factor}"
            raise ConfigurationError(msg)
        if not 0.0 <= self.jitter_fraction < MAX_JITTER_FRACTION:
            msg = (
                f"jitter_fraction must be in [0, 0.5), got {self.jitter_fraction}. At 0.5 a "
                "jittered delay could reach zero, and the point of a delay is that it is not zero"
            )
            raise ConfigurationError(msg)


DEFAULT_POLICY: Final = RetryPolicy()


def backoff_delay(attempt: int, *, policy: RetryPolicy = DEFAULT_POLICY, jitter: float = 0.0) -> float | None:
    """The wait before ``attempt``, or ``None`` when the budget is spent.

    ``attempt`` counts from 1, so attempt 1 is the first try and needs no wait
    before it in the caller's own loop — it is the delay *after* attempt 1 that
    this returns when asked for attempt 1, which is how the legacy function was
    written and how its callers used it.

    ``jitter`` is a number in ``[-1, 1]``: the caller draws it, this applies
    ``jitter_fraction`` of it. Spreading retries matters when many origins fail
    at once — without it, every one of them comes back at the same instant.
    """
    if attempt > policy.max_retries:
        return None
    raw = min(policy.max_delay_seconds, policy.base_delay_seconds * policy.factor ** (attempt - 1))
    spread = raw * policy.jitter_fraction * max(min(jitter, 1.0), -1.0)
    return min(max(raw + spread, 0.0), policy.max_delay_seconds)


def next_delay(
    *,
    status: int | None,
    retry_after_seconds: float | None = None,
    attempt: int = 1,
    policy: RetryPolicy = DEFAULT_POLICY,
    jitter: float = 0.0,
) -> float | None:
    """How long to wait after this answer, or ``None`` to stop.

    The order is the decision. The budget is checked first, so no header can
    buy an extra attempt. ``Retry-After`` comes next and wins over the
    backoff — capped, because an origin asking for a week is answered by
    stopping, not by waiting a week.

    Honouring a ``Retry-After`` shorter than our own backoff cannot make the
    system impolite: the per-host limiter's interval is a floor underneath
    every request, so the outbound rate stays at or below its configured
    maximum whatever this function returns.
    """
    if attempt > policy.max_retries:
        return None
    if status in NEVER_RETRIED:
        return None
    if retry_after_seconds is not None:
        return min(max(retry_after_seconds, 0.0), policy.max_delay_seconds)
    if status == STATUS_TOO_MANY_REQUESTS or not status or status >= SERVER_ERROR_FLOOR:
        return backoff_delay(attempt, policy=policy, jitter=jitter)
    return None


@dataclass(frozen=True, slots=True)
class RateLimitDiagnosis:
    """What the quota headers said, and the decision that follows.

    ``stop`` and ``next_delay_seconds`` are one fact in two shapes and are
    constructed together, never set independently: ``stop`` is true exactly
    when there is no delay, which is what the legacy module got wrong.
    """

    findings: tuple[Finding, ...] = field(default_factory=tuple)
    quota_headers: tuple[tuple[str, str], ...] = field(default_factory=tuple)
    retry_after_seconds: float | None = None
    attempt: int = 1
    max_retries: int = DEFAULT_POLICY.max_retries
    next_delay_seconds: float | None = None

    @property
    def stop(self) -> bool:
        """No further attempt on this origin. Derived, so it cannot disagree."""
        return self.next_delay_seconds is None

    @property
    def retryable(self) -> bool:
        return not self.stop


def _finding(
    code: str,
    *,
    severity: Severity,
    summary: str,
    evidence: str,
    remediation: str,
    basis: EvidenceBasis = EvidenceBasis.RESPONSE_HEADER,
    confidence: Confidence = Confidence.CONFIRMED,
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


def quota_headers(response: ResponseObservation) -> tuple[tuple[str, str], ...]:
    """The quota headers this answer carried, in a fixed order, truncated."""
    found: list[tuple[str, str]] = []
    for name in RATE_LIMIT_HEADERS:
        value = response.header(name)
        if value is not None:
            found.append((name, value[:80]))
    return tuple(found)


def _as_int(value: str | None) -> int | None:
    if value is None:
        return None
    text = value.strip()
    return int(text) if text.isdigit() else None


def _quota_findings(response: ResponseObservation) -> tuple[Finding, ...]:
    """What ``RateLimit-Remaining`` says about how much room is left."""
    raw = next((response.header(name) for name in _REMAINING_HEADERS if response.has(name)), None)
    remaining = _as_int(raw)
    if remaining is None:
        return ()
    reset = response.header("ratelimit-reset") or response.header("x-ratelimit-reset")
    when = f", resets in {reset}" if reset else ""
    if remaining == 0:
        return (
            _finding(
                "rate_limit_quota_exhausted",
                severity=Severity.WARNING,
                summary=(
                    "The origin says our quota is used up. The next request will be refused, "
                    "and sending it anyway is what a rate limiter counts against a client."
                ),
                evidence=f"remaining: 0{when}",
                remediation=(
                    "Stop asking this host until the reset the header names. Do not retry "
                    "to find out whether it meant it."
                ),
            ),
        )
    if remaining <= LOW_QUOTA:
        return (
            _finding(
                "rate_limit_quota_low",
                severity=Severity.INFO,
                summary=(
                    f"{remaining} requests left in the origin's own quota. There is still room "
                    "to slow down voluntarily, which is cheaper than being refused."
                ),
                evidence=f"remaining: {remaining}{when}",
                remediation="Lengthen this host's interval now, while the choice is still ours.",
            ),
        )
    return ()


def _history_findings(history: tuple[int, ...], status: int | None) -> tuple[Finding, ...]:
    """What our own recent answers from this host say about our own conduct.

    Both findings here are about us. A run of 403s means something in this
    system retried a refusal, which is a defect in the retry policy and not a
    fact about the origin.
    """
    found: list[Finding] = []
    statuses = (*history, status) if status else history
    refusals = 0
    for recent in reversed(statuses):
        if recent not in NEVER_RETRIED:
            break
        refusals += 1
    if refusals >= CONSECUTIVE_REFUSAL_LIMIT:
        found.append(
            _finding(
                "rate_limit_refusal_retried",
                severity=Severity.ERROR,
                basis=EvidenceBasis.OUR_OWN_BEHAVIOUR,
                summary=(
                    f"{refusals} refusals in a row from this host, so something retried after "
                    "being told no. A refusal is not a temporary error; repeating it is how a "
                    "refusal becomes a block."
                ),
                evidence=f"recent statuses: {', '.join(str(code) for code in statuses[-6:])}",
                remediation=(
                    "Stop this host for the run and fix whatever retried. 401, 403 and 451 "
                    "are not retryable at any backoff."
                ),
            )
        )
    throttled = sum(1 for recent in statuses if recent == STATUS_TOO_MANY_REQUESTS)
    if throttled >= REPEATED_THROTTLE_LIMIT:
        found.append(
            _finding(
                "rate_limit_repeatedly_throttled",
                severity=Severity.WARNING,
                basis=EvidenceBasis.OUR_OWN_BEHAVIOUR,
                summary=(
                    f"{throttled} rate-limit answers from this host in recent history. One is "
                    "a limit being found; several is a rate that is wrong for this origin."
                ),
                evidence=f"{throttled} x 429 in {len(statuses)} recent attempts",
                remediation=(
                    "Lengthen this host's interval for the rest of the run, not just until the next attempt."
                ),
            )
        )
    return tuple(found)


def analyse_rate_limit(
    response: ResponseObservation,
    *,
    now: datetime,
    history: tuple[int, ...] = (),
    attempt: int = 1,
    policy: RetryPolicy = DEFAULT_POLICY,
    jitter: float = 0.0,
) -> RateLimitDiagnosis:
    """The quota headers, our own recent conduct, and the resulting decision.

    ``history`` is the statuses this host answered earlier in the run, oldest
    first — our own record, not anything the origin told us.
    """
    status = response.status
    retry_after = parse_retry_after(response.header("retry-after"), now=now)
    found: list[Finding] = []
    if status == STATUS_TOO_MANY_REQUESTS:
        found.append(
            _finding(
                "rate_limit_refused",
                severity=Severity.WARNING,
                basis=EvidenceBasis.STATUS_CODE,
                summary=(
                    "The origin refused this request for asking too often. It answered, so "
                    "nothing is broken: we were simply impolite."
                ),
                evidence=(
                    f"HTTP 429, retry-after: {retry_after:.0f} s"
                    if retry_after is not None
                    else "HTTP 429, no Retry-After"
                ),
                remediation=(
                    f"Wait {retry_after:.0f} s as asked, then halve the rate for this host."
                    if retry_after is not None
                    else "Back off with the bounded retry budget and halve the rate for this host."
                ),
            )
        )
    found.extend(_quota_findings(response))
    found.extend(_history_findings(history, status))
    return RateLimitDiagnosis(
        findings=tuple(found),
        quota_headers=quota_headers(response),
        retry_after_seconds=retry_after,
        attempt=attempt,
        max_retries=policy.max_retries,
        next_delay_seconds=next_delay(
            status=status,
            retry_after_seconds=retry_after,
            attempt=attempt,
            policy=policy,
            jitter=jitter,
        ),
    )
