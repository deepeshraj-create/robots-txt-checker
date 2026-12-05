"""The wait, the cap and the stop condition — CF-19 and CF-20.

This is the one module in the diagnostics package whose output changes what the
system *does*, so most of this file checks properties rather than wording:
monotonic growth, the cap, ``Retry-After`` winning, and a refusal never being
retried at any backoff. The jitter arrives as a parameter precisely so the
first three can be checked at both extremes instead of being asserted about a
random number generator.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from robots_intel.domain.diagnostics.observation import ResponseObservation
from robots_intel.domain.diagnostics.rate_limit import (
    CONSECUTIVE_REFUSAL_LIMIT,
    LOW_QUOTA,
    NEVER_RETRIED,
    RATE_LIMIT_HEADERS,
    REPEATED_THROTTLE_LIMIT,
    RetryPolicy,
    analyse_rate_limit,
    backoff_delay,
    next_delay,
)
from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.status import EvidenceBasis, Severity

NOW = datetime(2026, 10, 21, 7, 28, 0, tzinfo=UTC)
POLICY = RetryPolicy()
JITTERS = (-1.0, -0.5, 0.0, 0.5, 1.0)


def response(**kwargs: object) -> ResponseObservation:
    return ResponseObservation(source="http", **kwargs)  # type: ignore[arg-type]


def codes(findings: tuple[object, ...]) -> list[str]:
    return [finding.code for finding in findings]  # type: ignore[attr-defined]


def test_the_delay_grows_with_the_attempt_whatever_the_jitter() -> None:
    """The property the jitter could have broken.

    The worst case is the largest jitter on the earlier attempt against the
    smallest on the later one, so it is checked that way round rather than at
    jitter zero: at a factor of four and twenty per cent of jitter the bands
    are 0.8-1.2 and 3.2-4.8, which do not overlap.
    """
    for attempt in range(1, POLICY.max_retries):
        highest = backoff_delay(attempt, policy=POLICY, jitter=1.0)
        lowest = backoff_delay(attempt + 1, policy=POLICY, jitter=-1.0)
        assert highest is not None
        assert lowest is not None
        assert lowest > highest, f"attempt {attempt + 1} could wait less than attempt {attempt}"


@pytest.mark.parametrize("jitter", JITTERS)
def test_the_delay_is_never_negative_and_never_past_the_cap(jitter: float) -> None:
    for attempt in range(1, POLICY.max_retries + 1):
        delay = backoff_delay(attempt, policy=POLICY, jitter=jitter)
        assert delay is not None
        assert 0.0 <= delay <= POLICY.max_delay_seconds


@pytest.mark.parametrize("jitter", JITTERS)
def test_the_cap_holds_even_when_the_raw_growth_would_pass_it(jitter: float) -> None:
    """A long budget with a steep factor reaches the cap and stays there.

    At the cap the jitter still spreads the delay downwards, which is wanted —
    a thousand origins all waiting the same ten minutes come back in the same
    second. It is only the upward half that is clamped, because the cap is the
    promise.
    """
    policy = RetryPolicy(max_retries=20, base_delay_seconds=1.0, max_delay_seconds=30.0, factor=4.0)
    delays = [backoff_delay(attempt, policy=policy, jitter=jitter) for attempt in range(1, 21)]
    assert all(delay is not None and delay <= policy.max_delay_seconds for delay in delays)
    final = delays[-1]
    assert final is not None
    assert final >= policy.max_delay_seconds * (1 - policy.jitter_fraction)
    assert backoff_delay(20, policy=policy, jitter=0.0) == policy.max_delay_seconds


def test_the_jitter_actually_spreads_the_delay() -> None:
    """Otherwise every origin that failed together comes back together."""
    low = backoff_delay(2, policy=POLICY, jitter=-1.0)
    middle = backoff_delay(2, policy=POLICY, jitter=0.0)
    high = backoff_delay(2, policy=POLICY, jitter=1.0)
    assert low is not None
    assert middle is not None
    assert high is not None
    assert low < middle < high
    assert low == pytest.approx(middle * (1 - POLICY.jitter_fraction))
    assert high == pytest.approx(middle * (1 + POLICY.jitter_fraction))


def test_a_jitter_beyond_the_unit_interval_is_clamped_rather_than_trusted() -> None:
    """The caller draws the number; the policy decides how far it can reach."""
    assert backoff_delay(2, policy=POLICY, jitter=50.0) == backoff_delay(2, policy=POLICY, jitter=1.0)
    assert backoff_delay(2, policy=POLICY, jitter=-50.0) == backoff_delay(2, policy=POLICY, jitter=-1.0)


def test_the_budget_is_finite() -> None:
    """The legacy function returned ``null`` past the budget and so does this one.

    An unbounded retry loop is the defect that makes a crawler
    indistinguishable from an attack, and it is one ``if`` away at all times.
    """
    assert backoff_delay(POLICY.max_retries, policy=POLICY) is not None
    assert backoff_delay(POLICY.max_retries + 1, policy=POLICY) is None
    assert backoff_delay(10_000, policy=POLICY) is None


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({"max_retries": -1}, id="negative budget"),
        pytest.param({"base_delay_seconds": 0.0}, id="no base delay"),
        pytest.param({"base_delay_seconds": -1.0}, id="negative base delay"),
        pytest.param({"max_delay_seconds": 0.5}, id="cap below the base"),
        pytest.param({"factor": 0.9}, id="a factor that shrinks the delay"),
        pytest.param({"jitter_fraction": 0.5}, id="jitter that could reach zero"),
        pytest.param({"jitter_fraction": -0.1}, id="negative jitter"),
    ],
)
def test_a_policy_that_could_speed_us_up_is_refused_at_construction(kwargs: dict[str, float]) -> None:
    with pytest.raises(ConfigurationError):
        RetryPolicy(**kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize("status", sorted(NEVER_RETRIED))
def test_a_refusal_is_never_retried_at_any_backoff(status: int) -> None:
    """401, 403 and 451 mean *no*, not *not yet*.

    Including when the origin also sent a ``Retry-After``: a refusal with a
    retry hint is still a refusal, and this is the one place where the header
    does not win.
    """
    for attempt in range(1, POLICY.max_retries + 1):
        assert next_delay(status=status, attempt=attempt, policy=POLICY) is None
        assert next_delay(status=status, retry_after_seconds=5.0, attempt=attempt, policy=POLICY) is None


def test_retry_after_wins_over_our_own_backoff() -> None:
    """The origin knows when it is ready; we are guessing."""
    asked = 7.0
    ours = backoff_delay(2, policy=POLICY)
    assert ours is not None
    assert ours != asked
    assert next_delay(status=429, retry_after_seconds=asked, attempt=2, policy=POLICY) == asked


def test_a_retry_after_shorter_than_our_backoff_is_still_honoured() -> None:
    """Honouring it cannot make the system impolite.

    The per-host limiter's interval is a floor underneath every request, so the
    real outbound rate stays at or below its configured maximum whatever this
    function returns. That is why the short value is obeyed rather than
    lengthened.
    """
    ours = backoff_delay(3, policy=POLICY)
    assert ours is not None
    assert next_delay(status=503, retry_after_seconds=1.0, attempt=3, policy=POLICY) == 1.0 < ours


def test_a_retry_after_past_the_cap_is_capped() -> None:
    a_week = 604_800.0
    assert (
        next_delay(status=503, retry_after_seconds=a_week, attempt=1, policy=POLICY)
        == POLICY.max_delay_seconds
    )


def test_a_negative_retry_after_cannot_produce_a_negative_wait() -> None:
    assert next_delay(status=503, retry_after_seconds=-30.0, attempt=1, policy=POLICY) == 0.0


def test_the_budget_is_checked_before_the_header_so_no_header_buys_an_extra_attempt() -> None:
    spent = POLICY.max_retries + 1
    assert next_delay(status=429, retry_after_seconds=1.0, attempt=spent, policy=POLICY) is None


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504, None, 0])
def test_a_throttle_a_server_error_and_a_silent_attempt_are_all_retryable(status: int | None) -> None:
    assert next_delay(status=status, attempt=1, policy=POLICY) is not None


@pytest.mark.parametrize("status", [200, 204, 301, 400, 404, 410])
def test_an_answer_that_is_not_a_delay_is_not_retried(status: int) -> None:
    assert next_delay(status=status, attempt=1, policy=POLICY) is None


def test_stop_and_the_delay_can_never_disagree() -> None:
    """The legacy defect, fixed by construction rather than by care.

    ``analyzeRateLimit`` reported ``retryable: false, nextDelayMs: null,
    stop: false`` for a failed attempt with no status — three answers and no
    decision. Here ``stop`` is a property derived from the delay, so the
    combination cannot be constructed.
    """
    silent = analyse_rate_limit(response(status=None, error="connection reset"), now=NOW)
    assert silent.next_delay_seconds is not None
    assert silent.stop is False
    assert silent.retryable is True

    refused = analyse_rate_limit(response(status=403), now=NOW)
    assert refused.next_delay_seconds is None
    assert refused.stop is True
    assert refused.retryable is False


def test_a_429_is_reported_as_our_impoliteness_rather_than_their_fault() -> None:
    diagnosis = analyse_rate_limit(
        response(status=429, headers=(("retry-after", "30"),)),
        now=NOW,
    )
    assert "rate_limit_refused" in codes(diagnosis.findings)
    finding = diagnosis.findings[0]
    assert "we were simply impolite" in finding.summary
    assert "30 s" in finding.evidence
    assert diagnosis.retry_after_seconds == 30.0
    assert diagnosis.next_delay_seconds == 30.0


def test_a_429_without_a_retry_after_falls_back_to_the_bounded_budget() -> None:
    diagnosis = analyse_rate_limit(response(status=429), now=NOW, attempt=2)
    assert diagnosis.retry_after_seconds is None
    assert diagnosis.next_delay_seconds == backoff_delay(2, policy=POLICY)
    assert "bounded retry budget" in (diagnosis.findings[0].remediation or "")


def test_the_quota_headers_are_recorded_verbatim_in_a_fixed_order() -> None:
    """The origin's own statement of what it will tolerate.

    Better evidence than anything we can infer, so it is kept as sent — both
    the RFC-draft spelling and the ``x-`` one, in a fixed order so two reports
    can be compared.
    """
    diagnosis = analyse_rate_limit(
        response(
            status=429,
            headers=(
                ("x-ratelimit-reset", "60"),
                ("retry-after", "30"),
                ("ratelimit-limit", "100"),
                ("ratelimit-remaining", "0"),
                ("x-unrelated", "ignored"),
            ),
        ),
        now=NOW,
    )
    assert diagnosis.quota_headers == (
        ("ratelimit-limit", "100"),
        ("ratelimit-remaining", "0"),
        ("x-ratelimit-reset", "60"),
        ("retry-after", "30"),
    )
    assert [name for name, _ in diagnosis.quota_headers] == [
        name for name in RATE_LIMIT_HEADERS if name in dict(diagnosis.quota_headers)
    ]


def test_an_exhausted_quota_says_stop_rather_than_test_it() -> None:
    diagnosis = analyse_rate_limit(
        response(status=200, headers=(("ratelimit-remaining", "0"), ("ratelimit-reset", "45"))),
        now=NOW,
    )
    assert codes(diagnosis.findings) == ["rate_limit_quota_exhausted"]
    assert "resets in 45" in diagnosis.findings[0].evidence
    assert "Do not retry to find out whether it meant it" in (diagnosis.findings[0].remediation or "")


def test_a_low_quota_is_reported_while_slowing_down_is_still_our_choice() -> None:
    diagnosis = analyse_rate_limit(
        response(status=200, headers=(("x-ratelimit-remaining", str(LOW_QUOTA)),)),
        now=NOW,
    )
    assert codes(diagnosis.findings) == ["rate_limit_quota_low"]
    assert diagnosis.findings[0].severity is Severity.INFO
    assert "while the choice is still ours" in (diagnosis.findings[0].remediation or "")


def test_comfortable_headroom_is_not_a_finding() -> None:
    diagnosis = analyse_rate_limit(
        response(status=200, headers=(("ratelimit-remaining", str(LOW_QUOTA + 1)),)),
        now=NOW,
    )
    assert diagnosis.findings == ()


@pytest.mark.parametrize("value", ["", "lots", "-1", "1.5"])
def test_an_unreadable_remaining_count_is_ignored_rather_than_guessed_at(value: str) -> None:
    diagnosis = analyse_rate_limit(
        response(status=200, headers=(("ratelimit-remaining", value),)),
        now=NOW,
    )
    assert diagnosis.findings == ()


def test_a_run_of_refusals_is_reported_as_our_own_defect() -> None:
    """Something in this system retried after being told no.

    The basis is ``OUR_OWN_BEHAVIOUR`` because that is the claim: a run of
    403s is a fact about our retry policy, not about the origin.
    """
    history = (403,) * (CONSECUTIVE_REFUSAL_LIMIT - 1)
    diagnosis = analyse_rate_limit(response(status=403), now=NOW, history=history)
    finding = next(item for item in diagnosis.findings if item.code == "rate_limit_refusal_retried")
    assert finding.severity is Severity.ERROR
    assert finding.basis is EvidenceBasis.OUR_OWN_BEHAVIOUR
    assert "not retryable at any backoff" in (finding.remediation or "")


def test_a_single_refusal_is_not_yet_a_pattern() -> None:
    diagnosis = analyse_rate_limit(response(status=403), now=NOW)
    assert "rate_limit_refusal_retried" not in codes(diagnosis.findings)


def test_only_a_consecutive_run_counts_as_retrying_a_refusal() -> None:
    """A 403 earlier in the run, then a success, then a 403 is not a loop."""
    diagnosis = analyse_rate_limit(response(status=403), now=NOW, history=(403, 403, 200))
    assert "rate_limit_refusal_retried" not in codes(diagnosis.findings)


def test_repeated_throttling_means_the_configured_rate_is_wrong_for_this_host() -> None:
    diagnosis = analyse_rate_limit(
        response(status=429),
        now=NOW,
        history=(429,) * (REPEATED_THROTTLE_LIMIT - 1),
    )
    finding = next(item for item in diagnosis.findings if item.code == "rate_limit_repeatedly_throttled")
    assert "for the rest of the run" in (finding.remediation or "")


def test_the_diagnosis_carries_the_budget_it_judged_against() -> None:
    policy = RetryPolicy(max_retries=1)
    diagnosis = analyse_rate_limit(response(status=503), now=NOW, attempt=1, policy=policy)
    assert diagnosis.attempt == 1
    assert diagnosis.max_retries == 1
    spent = analyse_rate_limit(response(status=503), now=NOW, attempt=2, policy=policy)
    assert spent.stop is True


def test_an_http_date_retry_after_reaches_the_decision_and_not_just_the_report() -> None:
    """CF-18 is only finished if the parsed date changes what the system waits.

    The date form used to be dropped, so an origin that answered 503 with a
    date was given our backoff instead of its own instruction.
    """
    diagnosis = analyse_rate_limit(
        response(status=503, headers=(("retry-after", "Wed, 21 Oct 2026 07:31:00 GMT"),)),
        now=NOW,
    )
    assert diagnosis.retry_after_seconds == pytest.approx(180.0)
    assert diagnosis.next_delay_seconds == pytest.approx(180.0)


def test_no_advice_from_this_module_asks_for_more_traffic() -> None:
    forbidden = ("increase", "more concurren", "parallel", "faster", "bypass", "proxy", "ignore the")
    observations = [
        response(status=429, headers=(("retry-after", "30"),)),
        response(status=429),
        response(status=403),
        response(status=503),
        response(status=200, headers=(("ratelimit-remaining", "0"),)),
        response(status=200, headers=(("ratelimit-remaining", "2"),)),
        response(status=None, error="reset"),
    ]
    advice: list[str] = []
    for observed in observations:
        diagnosis = analyse_rate_limit(observed, now=NOW, history=(403, 403, 429, 429))
        advice.extend((finding.remediation or "").lower() for finding in diagnosis.findings)
    assert advice
    for text in advice:
        for word in forbidden:
            assert word not in text, f"advice {text!r} contains {word!r}"
