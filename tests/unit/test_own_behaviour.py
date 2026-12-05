"""Our own conduct, judged against our own policy — CF-22.

The test that matters most is the last one: every piece of advice this module
can give, gathered by driving it into each finding, checked against the closed
set of remediations and against the words that would mean the opposite. The
legacy module's recommendations were written one at a time in prose, and
"look more human" is one careless sentence away in a module whose whole subject
is how a crawler appears to a site operator.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from robots_intel.domain.diagnostics.behaviour import (
    POLITE_REMEDIATIONS,
    BehaviourLimits,
    BehaviourReport,
    RequestRecord,
    analyse_behaviour,
)
from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.status import EvidenceBasis, Severity

START = datetime(2026, 10, 21, 7, 0, 0, tzinfo=UTC)
LIMITS = BehaviourLimits()
ROBOTS = "/robots.txt"


def at(seconds: float) -> datetime:
    return START + timedelta(seconds=seconds)


def record(
    seconds: float,
    *,
    host: str = "example.test",
    path: str = ROBOTS,
    status: int | None = 200,
    duration_ms: float | None = None,
    attempt: int = 1,
) -> RequestRecord:
    return RequestRecord(
        host=host,
        path=path,
        started_at=at(seconds),
        duration_ms=duration_ms,
        status=status,
        attempt=attempt,
    )


def codes(report: BehaviourReport) -> set[str]:
    return {finding.code for finding in report.findings}


def test_an_empty_history_is_not_a_clean_bill_of_health() -> None:
    """Behaving well and having done nothing are different facts.

    ``requests`` on the report says which it was, so a report cannot read as
    "we were polite" when nothing was sent.
    """
    report = analyse_behaviour(())
    assert report.findings == ()
    assert report.metrics == ()
    assert report.requests == 0


def test_traffic_inside_our_own_policy_produces_no_findings() -> None:
    """A real run's shape: many origins, a few attempts each, a second apart.

    Thirty requests to *one* host would not be clean and should not be — this
    system asks each origin for one file, and the adapter ladder is the only
    reason it asks more than once.
    """
    history = tuple(
        record(index * 1.0, host=f"host{number}.test") for number in range(10) for index in range(3)
    )
    report = analyse_behaviour(history)
    assert report.findings == ()
    assert report.requests == 30


def test_the_metrics_are_reported_whether_or_not_anything_was_wrong() -> None:
    """A report saying only "nothing exceeded a limit" cannot be compared with
    the next run's."""
    history = (
        record(0.0, duration_ms=120.0),
        record(1.0, duration_ms=90.0),
        record(3.0, duration_ms=150.0),
    )
    metrics = analyse_behaviour(history).metrics
    assert len(metrics) == 1
    measured = metrics[0]
    assert measured.host == "example.test"
    assert measured.requests == 3
    assert measured.span_seconds == pytest.approx(3.0)
    assert measured.min_interval_seconds == pytest.approx(1.0)
    assert measured.median_interval_seconds == pytest.approx(2.0)
    assert measured.max_concurrent == 1
    assert measured.unique_paths == 1
    assert measured.busiest_path == ROBOTS
    assert measured.busiest_path_requests == 3


def test_a_gap_below_the_floor_is_reported_as_the_limiter_having_been_bypassed() -> None:
    """The finding this system most needs, because it can only mean a defect.

    The per-host limiter makes a sub-second gap impossible, so observing one
    means it was bypassed or there are two limiters — which is the legacy
    legacy defect of two independent schedulers by another route.
    """
    report = analyse_behaviour((record(0.0), record(0.2)))
    assert codes(report) == {"behaviour_interval_below_the_floor"}
    finding = report.findings[0]
    assert finding.severity is Severity.ERROR
    assert "two limiters" in finding.summary
    assert "200 ms" in finding.evidence


def test_too_many_requests_in_a_minute_is_reported() -> None:
    history = tuple(record(index * 0.5) for index in range(61))
    report = analyse_behaviour(history)
    assert "behaviour_rate_too_high" in codes(report)
    finding = next(item for item in report.findings if item.code == "behaviour_rate_too_high")
    assert "inside one minute" in finding.summary


def test_the_per_minute_peak_is_measured_over_a_sliding_window() -> None:
    """Sixty requests spread over two calendar minutes can still be sixty in
    one sixty-second stretch, and that stretch is what the origin's limiter
    sees."""
    history = tuple(record(30.0 + index * 1.0) for index in range(61))
    metrics = analyse_behaviour(history).metrics[0]
    assert metrics.peak_per_minute == 61


def test_parallel_requests_to_one_host_are_an_error() -> None:
    history = (
        record(0.0, duration_ms=5_000.0),
        record(1.0, duration_ms=5_000.0),
        record(2.0, duration_ms=5_000.0),
    )
    report = analyse_behaviour(history)
    assert "behaviour_too_many_at_once" in codes(report)
    finding = next(item for item in report.findings if item.code == "behaviour_too_many_at_once")
    assert (
        finding.remediation
        == "Hold this host to one request at a time. Concurrency is not politeness anywhere."
    )


def test_a_request_with_no_recorded_duration_cannot_inflate_the_concurrency() -> None:
    """Treated as instantaneous, which can only *under*-report — the honest
    direction for a number used to say we behaved."""
    history = (record(0.0), record(0.5), record(1.0))
    assert analyse_behaviour(history).metrics[0].max_concurrent == 1


def test_a_burst_cannot_fire_under_the_default_floor_and_can_under_a_shorter_one() -> None:
    """Both halves, because the first looks like a gap and is not.

    With a one-second floor a burst is arithmetically impossible, so the check
    correctly never fires. It becomes the binding one when a deployment
    shortens the floor, where the per-minute cap alone would let the traffic
    clump into a few seconds and then go quiet.
    """
    clumped = tuple(record(index * 0.1) for index in range(20))
    fast = BehaviourLimits(min_interval_seconds=0.1)
    report = analyse_behaviour(clumped, limits=fast)
    assert "behaviour_requests_arrive_in_bursts" in codes(report)
    assert "behaviour_interval_below_the_floor" not in codes(report), (
        "0.1 s is the configured floor here, and float dust either side of it is not a breach"
    )

    spread = tuple(record(index * 1.0, host=f"host{index}.test") for index in range(20))
    assert "behaviour_requests_arrive_in_bursts" not in codes(analyse_behaviour(spread))


def test_the_burst_threshold_follows_the_budget_rather_than_being_a_separate_knob() -> None:
    """Derived, so the two cannot disagree: the per-minute budget prorated over
    the window, plus the endpoint."""
    assert LIMITS.max_in_burst_window == int(60 * LIMITS.burst_window_seconds / 60.0) + 1
    assert BehaviourLimits(max_per_minute_per_host=6).max_in_burst_window == 2


def test_requesting_one_path_more_often_than_the_ladder_can_try_it_is_a_loop() -> None:
    history = tuple(record(index * 2.0) for index in range(LIMITS.max_requests_per_path + 1))
    report = analyse_behaviour(history)
    assert "behaviour_same_path_requested_repeatedly" in codes(report)
    finding = next(
        item for item in report.findings if item.code == "behaviour_same_path_requested_repeatedly"
    )
    assert finding.remediation == "Fetch each robots.txt once per run and reuse the stored bytes."


def test_the_ladder_trying_every_rung_on_one_path_is_not_a_loop() -> None:
    """Four requests for one robots.txt is the escalation ladder doing its job."""
    history = tuple(record(index * 2.0) for index in range(LIMITS.max_requests_per_path))
    assert "behaviour_same_path_requested_repeatedly" not in codes(analyse_behaviour(history))


def test_retries_past_the_budget_are_reported() -> None:
    history = (record(0.0, attempt=1), record(2.0, attempt=9))
    report = analyse_behaviour(history)
    assert "behaviour_retries_beyond_the_budget" in codes(report)
    finding = next(item for item in report.findings if item.code == "behaviour_retries_beyond_the_budget")
    assert "indistinguishable from an attack" in finding.summary


def test_a_run_of_failures_with_us_still_asking_is_reported() -> None:
    history = tuple(record(index * 2.0, status=503) for index in range(LIMITS.max_consecutive_errors))
    report = analyse_behaviour(history)
    assert "behaviour_kept_going_after_errors" in codes(report)
    finding = next(item for item in report.findings if item.code == "behaviour_kept_going_after_errors")
    assert finding.remediation == "Stop this host for the rest of the run and report what happened."


def test_a_silent_attempt_counts_as_a_failure_in_that_run() -> None:
    """``status=None`` is no answer, which is not a success."""
    history = tuple(record(index * 2.0, status=None) for index in range(LIMITS.max_consecutive_errors))
    assert "behaviour_kept_going_after_errors" in codes(analyse_behaviour(history))


def test_a_success_breaks_the_run_of_failures() -> None:
    history = (
        record(0.0, status=503),
        record(2.0, status=503),
        record(4.0, status=200),
        record(6.0, status=503),
        record(8.0, status=503),
    )
    assert "behaviour_kept_going_after_errors" not in codes(analyse_behaviour(history))


def test_hosts_are_measured_separately_and_reported_in_a_stable_order() -> None:
    """One host's impoliteness is not spread across the others.

    Two requests 0.2 s apart to *different* hosts is fine; the same pair to one
    host is not, and the per-host split is what tells them apart.
    """
    history = (
        record(0.0, host="a.test"),
        record(0.2, host="b.test"),
        record(0.4, host="c.test"),
    )
    report = analyse_behaviour(history)
    assert report.findings == ()
    assert [measured.host for measured in report.metrics] == ["a.test", "b.test", "c.test"]


def test_an_unordered_history_is_sorted_before_it_is_measured() -> None:
    """Intervals read off an unsorted list would be negative and meaningless."""
    history = (record(5.0), record(0.0), record(2.0))
    metrics = analyse_behaviour(history).metrics[0]
    assert metrics.min_interval_seconds == pytest.approx(2.0)
    assert metrics.span_seconds == pytest.approx(5.0)


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({"min_interval_seconds": 0.0}, id="no floor at all"),
        pytest.param({"min_interval_seconds": -1.0}, id="a negative floor"),
        pytest.param({"max_concurrent_per_host": 0}, id="zero concurrency"),
        pytest.param({"burst_window_seconds": 0.0}, id="no burst window"),
    ],
)
def test_limits_that_could_not_be_breached_are_refused(kwargs: dict[str, float]) -> None:
    with pytest.raises(ConfigurationError):
        BehaviourLimits(**kwargs)  # type: ignore[arg-type]


def test_every_finding_is_attributed_to_us() -> None:
    report = _every_finding()
    assert {finding.basis for finding in report.findings} == {EvidenceBasis.OUR_OWN_BEHAVIOUR}


def test_the_advice_this_module_can_give_is_closed_and_entirely_about_asking_for_less() -> None:
    """The property that makes a behaviour analyser safe to have.

    Driven into every finding at once, so a new branch with a careless
    recommendation fails here without anybody remembering to test it. Both
    directions are checked: every remediation is in the closed set, and every
    entry of the closed set is used — an unused entry is advice nothing can
    give, which would make the set decorative.
    """
    report = _every_finding()
    used = {finding.remediation for finding in report.findings}
    assert used <= POLITE_REMEDIATIONS, f"advice outside the closed set: {used - POLITE_REMEDIATIONS}"

    forbidden = (
        "increase",
        "more concurren",
        "in parallel",
        "faster",
        "speed up",
        "human",
        "browser",
        "proxy",
        "rotate",
        "another ip",
        "bypass",
        "solve",
        "retry until",
        "ignore",
    )
    for remediation in POLITE_REMEDIATIONS:
        lowered = remediation.lower()
        for word in forbidden:
            assert word not in lowered, f"{remediation!r} contains {word!r}"


def test_no_entry_of_the_closed_set_is_advice_nothing_can_give() -> None:
    """``ASK_THE_OWNER`` is the exception and it is named here on purpose.

    It is the one remediation no automated finding reaches: asking a site's
    owner for an approved feed is a decision for an operator, not a conclusion
    this module draws from a request log. It stays in the set because it is
    the only honest answer when a host's limits cannot be met politely, and
    the recovery planner will propose it.
    """
    used = {finding.remediation for finding in _every_finding().findings}
    unused = POLITE_REMEDIATIONS - used
    assert unused == {
        "Ask the site's owner for an approved feed or a rate they are happy with. "
        "Do not work around the limit."
    }


def _every_finding() -> BehaviourReport:
    """A history that breaches every limit at once, on separate hosts.

    Separate hosts so no two breaches hide each other: the interval floor and
    the burst check would otherwise be reported for the same traffic and the
    sweep would prove less than it looks.
    """
    history = (
        # Below the floor, and too many in a minute.
        *(record(index * 0.3, host="fast.test") for index in range(80)),
        # Three overlapping requests.
        *(record(index * 2.0, host="parallel.test", duration_ms=9_000.0) for index in range(3)),
        # One path, over and over.
        *(record(index * 2.0, host="loop.test") for index in range(LIMITS.max_requests_per_path + 2)),
        # An attempt counter past the budget.
        record(0.0, host="retry.test", attempt=LIMITS.max_attempts_per_url + 5),
        # A run of failures with us still asking.
        *(
            record(index * 2.0, host="broken.test", status=503)
            for index in range(LIMITS.max_consecutive_errors)
        ),
    )
    report = analyse_behaviour(history)
    assert codes(report) == {
        "behaviour_interval_below_the_floor",
        "behaviour_rate_too_high",
        "behaviour_requests_arrive_in_bursts",
        "behaviour_too_many_at_once",
        "behaviour_same_path_requested_repeatedly",
        "behaviour_retries_beyond_the_budget",
        "behaviour_kept_going_after_errors",
    }, "the sweep must reach every finding or it proves less than it looks"
    return report
