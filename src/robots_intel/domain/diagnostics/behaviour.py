"""Our own conduct, judged against our own policy.

``docs/AUDIT.md`` CF-22. Every other module in this package reads what an origin
did. This one reads what *we* did — the requests this run actually sent — and
reports the patterns a site operator would see as abusive.

The property that makes it safe is stated in code rather than in prose:
:data:`POLITE_REMEDIATIONS` is the closed set of advice this module can give,
every entry asks for less traffic, and
``tests/unit/test_own_behaviour.py`` fails if a finding carries a remediation
that is not in it. There is no path through this module that ends in "go
faster", "add workers" or "look less like a crawler", and that is checked
rather than intended.

The limits are *our* policy, not the legacy module's. ``behaviour.js`` allowed
sixty requests a minute, four concurrent and a 250 ms floor, because it was
grading other people's crawlers against a generous standard. These defaults are
what this system promises — one request per second per host, one at a time —
so the analyser is a check that the limiter is working rather than a lower bar
the limiter happens to clear.

Two legacy checks are deliberately gone. ``endpoint.concentration`` flagged a
client whose traffic concentrated on one path; here a hundred per cent of
requests go to ``/robots.txt`` and that is correct. And the legacy module took
URLs and parsed them; this one takes a host and a path already split, because
there is no URL resolver in the domain and a behaviour analyser is a poor place
to put one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import pairwise
from typing import Final

from robots_intel.domain.diagnostics.http import CLIENT_ERROR_FLOOR
from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.status import Confidence, EvidenceBasis, Severity

__all__ = [
    "ASK_THE_OWNER",
    "BOUND_THE_RETRIES",
    "DEDUPLICATE",
    "FLOOR_TOLERANCE_SECONDS",
    "MODULE",
    "ONE_AT_A_TIME",
    "POLITE_REMEDIATIONS",
    "SLOW_DOWN",
    "SPREAD_EVENLY",
    "STOP_THIS_HOST",
    "BehaviourLimits",
    "BehaviourReport",
    "HostMetrics",
    "RequestRecord",
    "analyse_behaviour",
]

MODULE: Final = "behaviour"
EVIDENCE_LIMIT: Final = 200

SLOW_DOWN: Final = "Lengthen this host's interval: fewer requests per minute, for the rest of the run."
ONE_AT_A_TIME: Final = "Hold this host to one request at a time. Concurrency is not politeness anywhere."
SPREAD_EVENLY: Final = "Space the requests evenly instead of in bursts: a fixed floor between them."
DEDUPLICATE: Final = "Fetch each robots.txt once per run and reuse the stored bytes."
BOUND_THE_RETRIES: Final = "Cap the retries at the configured budget and stop, rather than trying again."
STOP_THIS_HOST: Final = "Stop this host for the rest of the run and report what happened."
ASK_THE_OWNER: Final = (
    "Ask the site's owner for an approved feed or a rate they are happy with. Do not work around the limit."
)

POLITE_REMEDIATIONS: Final = frozenset(
    {
        SLOW_DOWN,
        ONE_AT_A_TIME,
        SPREAD_EVENLY,
        DEDUPLICATE,
        BOUND_THE_RETRIES,
        STOP_THIS_HOST,
        ASK_THE_OWNER,
    }
)
"""Everything this module is allowed to advise. Closed on purpose.

A behaviour analyser is the one place in a crawler where "try harder" is an
obvious-looking suggestion, and the reason this set is a constant rather than a
convention is that a reviewer can read it in ten seconds and a test can check
it in one.
"""

FLOOR_TOLERANCE_SECONDS: Final = 0.001
"""A millisecond of slack on the interval floor.

Timestamps are floats and a limiter aiming at exactly one second lands either
side of it, so a strict comparison reports the limiter working as the limiter
broken. A millisecond is far below anything an origin could notice and far
above the dust.
"""

LADDER_RUNGS: Final = 4
"""How many adapters the escalation ladder can try for one URL.

The same path being requested more often than this, from one host in one run,
is a loop or a cache that is not being used — not the ladder doing its job.
"""


@dataclass(frozen=True, slots=True)
class BehaviourLimits:
    """What this system promises an origin. Breaching one of these is a defect."""

    max_per_minute_per_host: int = 60
    max_concurrent_per_host: int = 1
    min_interval_seconds: float = 1.0
    burst_window_seconds: float = 10.0
    max_attempts_per_url: int = 4
    max_consecutive_errors: int = 5
    max_requests_per_path: int = LADDER_RUNGS

    def __post_init__(self) -> None:
        if self.min_interval_seconds <= 0:
            msg = f"min_interval_seconds must be positive, got {self.min_interval_seconds}"
            raise ConfigurationError(msg)
        if self.max_concurrent_per_host < 1:
            msg = f"max_concurrent_per_host must be at least 1, got {self.max_concurrent_per_host}"
            raise ConfigurationError(msg)
        if self.burst_window_seconds <= 0:
            msg = f"burst_window_seconds must be positive, got {self.burst_window_seconds}"
            raise ConfigurationError(msg)

    @property
    def max_in_burst_window(self) -> int:
        """The per-minute budget prorated over the burst window, plus the endpoint.

        Derived rather than configured, and derived from the *budget* rather
        than from the interval floor, which makes it an independent check:
        twenty requests in ten seconds followed by fifty seconds of silence is
        twenty a minute — inside the per-minute cap — and it is still twenty
        requests arriving at once from the origin's point of view.

        On traffic that respects the interval floor it cannot fire — a
        one-second floor makes a burst arithmetically impossible — so under the
        default limits it only ever appears beside a floor breach, and there it
        adds nothing. It is the binding check when a deployment shortens the
        floor, where the per-minute cap alone would let the traffic clump into
        a few seconds and then go quiet.
        """
        return int(self.max_per_minute_per_host * self.burst_window_seconds / 60.0) + 1


DEFAULT_LIMITS: Final = BehaviourLimits()


@dataclass(frozen=True, slots=True)
class RequestRecord:
    """One request this system sent, as it was sent.

    ``host`` and ``path`` are already split: see the module docstring. ``status``
    is ``None`` when no answer arrived, which counts as an error for the
    consecutive-error run and not as a success.
    """

    host: str
    path: str
    started_at: datetime
    duration_ms: float | None = None
    status: int | None = None
    attempt: int = 1


@dataclass(frozen=True, slots=True)
class HostMetrics:
    """What we did to one host, measured. Reported whether or not anything was wrong.

    The numbers are the point as much as the findings: a report that says only
    "nothing exceeded a limit" cannot be compared against the next run's.
    """

    host: str
    requests: int
    span_seconds: float
    peak_per_minute: int
    max_in_burst_window: int
    min_interval_seconds: float | None
    median_interval_seconds: float | None
    max_concurrent: int
    unique_paths: int
    max_attempt: int
    max_consecutive_errors: int
    busiest_path: str | None
    busiest_path_requests: int


@dataclass(frozen=True, slots=True)
class BehaviourReport:
    findings: tuple[Finding, ...] = field(default_factory=tuple)
    metrics: tuple[HostMetrics, ...] = field(default_factory=tuple)
    requests: int = 0

    @property
    def clean(self) -> bool:
        return not self.findings


def _finding(
    code: str,
    *,
    severity: Severity,
    summary: str,
    evidence: str,
    remediation: str,
) -> Finding:
    """Always ``OUR_OWN_BEHAVIOUR`` and always ``CONFIRMED``: it is our own record."""
    if remediation not in POLITE_REMEDIATIONS:  # pragma: no cover - a guard against a future edit
        msg = (
            f"{code} would advise {remediation!r}, which is not in POLITE_REMEDIATIONS. "
            "Advice from this module may only ask for less traffic"
        )
        raise ConfigurationError(msg)
    return Finding(
        module=MODULE,
        code=code,
        severity=severity,
        confidence=Confidence.CONFIRMED,
        basis=EvidenceBasis.OUR_OWN_BEHAVIOUR,
        summary=summary,
        evidence=evidence[:EVIDENCE_LIMIT],
        remediation=remediation,
    )


def _peak_in_window(moments: list[float], window: float) -> int:
    """The most requests in any sliding window of ``window`` seconds.

    Sliding rather than a fixed bucket: sixty requests spread over two calendar
    minutes can still be sixty in one sixty-second stretch, and that stretch is
    what the origin's limiter sees.
    """
    peak = 0
    start = 0
    for end, moment in enumerate(moments):
        while moment - moments[start] > window:
            start += 1
        peak = max(peak, end - start + 1)
    return peak


def _max_concurrent(records: list[RequestRecord], moments: list[float]) -> int:
    """How many requests to one host were ever open at once.

    From the start instants and durations, as a sweep over +1/-1 events. A
    request with no recorded duration is treated as instantaneous, which can
    only *under*-report concurrency — the honest direction for a number used to
    say we behaved.
    """
    events: list[tuple[float, int]] = []
    for record, moment in zip(records, moments, strict=True):
        events.append((moment, 1))
        events.append((moment + (record.duration_ms or 0.0) / 1000.0, -1))
    # Opens before closes at the same instant, so a request with no recorded
    # duration counts as one rather than cancelling itself out to zero. The
    # cost is a hair of over-reporting on an exact tie, which real timing data
    # does not produce; a zero-duration request is the common case and it has
    # to count as one.
    events.sort(key=lambda event: (event[0], -event[1]))
    open_now = 0
    peak = 0
    for _, delta in events:
        open_now += delta
        peak = max(peak, open_now)
    return peak


def _consecutive_errors(records: list[RequestRecord]) -> int:
    longest = 0
    run = 0
    for record in records:
        if record.status is None or record.status >= CLIENT_ERROR_FLOOR:
            run += 1
            longest = max(longest, run)
        else:
            run = 0
    return longest


def _measure(host: str, records: list[RequestRecord], limits: BehaviourLimits) -> HostMetrics:
    moments = [record.started_at.timestamp() for record in records]
    intervals = sorted(later - earlier for earlier, later in pairwise(moments))
    paths: dict[str, int] = {}
    for record in records:
        paths[record.path] = paths.get(record.path, 0) + 1
    busiest = max(paths.items(), key=lambda item: (item[1], item[0])) if paths else None
    return HostMetrics(
        host=host,
        requests=len(records),
        span_seconds=moments[-1] - moments[0],
        peak_per_minute=_peak_in_window(moments, timedelta(minutes=1).total_seconds()),
        max_in_burst_window=_peak_in_window(moments, limits.burst_window_seconds),
        min_interval_seconds=intervals[0] if intervals else None,
        median_interval_seconds=intervals[len(intervals) // 2] if intervals else None,
        max_concurrent=_max_concurrent(records, moments),
        unique_paths=len(paths),
        max_attempt=max(record.attempt for record in records),
        max_consecutive_errors=_consecutive_errors(records),
        busiest_path=busiest[0] if busiest else None,
        busiest_path_requests=busiest[1] if busiest else 0,
    )


def _host_findings(metrics: HostMetrics, limits: BehaviourLimits) -> tuple[Finding, ...]:
    """Each breach of our own policy, as a finding about us."""
    host = metrics.host
    found: list[Finding] = []
    if metrics.peak_per_minute > limits.max_per_minute_per_host:
        found.append(
            _finding(
                "behaviour_rate_too_high",
                severity=Severity.ERROR,
                summary=(
                    f"We sent {metrics.peak_per_minute} requests to {host} inside one minute, "
                    f"past the {limits.max_per_minute_per_host} this system promises. At this "
                    "rate the origin's own limiter is the next thing to answer us."
                ),
                evidence=f"{host}: peak {metrics.peak_per_minute}/min over {metrics.span_seconds:.1f} s",
                remediation=SLOW_DOWN,
            )
        )
    if metrics.max_in_burst_window > limits.max_in_burst_window:
        found.append(
            _finding(
                "behaviour_requests_arrive_in_bursts",
                severity=Severity.WARNING,
                summary=(
                    f"{metrics.max_in_burst_window} requests to {host} inside "
                    f"{limits.burst_window_seconds:g} s. A burst is what a rate limiter reacts "
                    "to first, regardless of the average."
                ),
                evidence=(
                    f"{host}: {metrics.max_in_burst_window} in {limits.burst_window_seconds:g} s, "
                    f"limit {limits.max_in_burst_window}"
                ),
                remediation=SPREAD_EVENLY,
            )
        )
    floor = limits.min_interval_seconds - FLOOR_TOLERANCE_SECONDS
    if metrics.min_interval_seconds is not None and metrics.min_interval_seconds < floor:
        found.append(
            _finding(
                "behaviour_interval_below_the_floor",
                severity=Severity.ERROR,
                summary=(
                    f"Two requests to {host} were {metrics.min_interval_seconds * 1000:.0f} ms "
                    f"apart, inside the {limits.min_interval_seconds:g} s floor. The limiter "
                    "should have made that impossible, so either it was bypassed or two "
                    "limiters are in play."
                ),
                evidence=(
                    f"{host}: minimum interval {metrics.min_interval_seconds * 1000:.0f} ms, "
                    f"floor {limits.min_interval_seconds * 1000:.0f} ms"
                ),
                remediation=SLOW_DOWN,
            )
        )
    if metrics.max_concurrent > limits.max_concurrent_per_host:
        found.append(
            _finding(
                "behaviour_too_many_at_once",
                severity=Severity.ERROR,
                summary=(
                    f"{metrics.max_concurrent} requests to {host} were open at the same time, "
                    f"past the {limits.max_concurrent_per_host} allowed. Parallel requests to "
                    "one origin multiply the load it sees, whatever the average rate says."
                ),
                evidence=f"{host}: {metrics.max_concurrent} concurrent",
                remediation=ONE_AT_A_TIME,
            )
        )
    if metrics.busiest_path is not None and metrics.busiest_path_requests > limits.max_requests_per_path:
        found.append(
            _finding(
                "behaviour_same_path_requested_repeatedly",
                severity=Severity.WARNING,
                summary=(
                    f"We asked {host} for {metrics.busiest_path} "
                    f"{metrics.busiest_path_requests} times. The adapter ladder accounts for "
                    f"{limits.max_requests_per_path}; beyond that it is a loop or stored bytes "
                    "going unused."
                ),
                evidence=f"{host}{metrics.busiest_path} x{metrics.busiest_path_requests}",
                remediation=DEDUPLICATE,
            )
        )
    if metrics.max_attempt > limits.max_attempts_per_url:
        found.append(
            _finding(
                "behaviour_retries_beyond_the_budget",
                severity=Severity.ERROR,
                summary=(
                    f"An attempt counter on {host} reached {metrics.max_attempt}, past the "
                    f"{limits.max_attempts_per_url} the budget allows. An unbounded retry loop "
                    "is indistinguishable from an attack from the other end."
                ),
                evidence=f"{host}: highest attempt {metrics.max_attempt}",
                remediation=BOUND_THE_RETRIES,
            )
        )
    if metrics.max_consecutive_errors >= limits.max_consecutive_errors:
        found.append(
            _finding(
                "behaviour_kept_going_after_errors",
                severity=Severity.ERROR,
                summary=(
                    f"{metrics.max_consecutive_errors} failures in a row from {host} and we "
                    "were still asking. Nothing about the next request was more likely to "
                    "work than the last one."
                ),
                evidence=f"{host}: {metrics.max_consecutive_errors} consecutive failures",
                remediation=STOP_THIS_HOST,
            )
        )
    return tuple(found)


def analyse_behaviour(
    history: tuple[RequestRecord, ...],
    *,
    limits: BehaviourLimits = DEFAULT_LIMITS,
) -> BehaviourReport:
    """Measure what we did, per host, and report where it broke our own policy.

    An empty history gives an empty report rather than a clean bill of health:
    there is a difference between behaving well and having done nothing, and
    ``requests`` on the report says which this was.
    """
    if not history:
        return BehaviourReport()
    by_host: dict[str, list[RequestRecord]] = {}
    for record in sorted(history, key=lambda item: item.started_at):
        by_host.setdefault(record.host, []).append(record)
    metrics = tuple(_measure(host, records, limits) for host, records in sorted(by_host.items()))
    findings: list[Finding] = []
    for measured in metrics:
        findings.extend(_host_findings(measured, limits))
    return BehaviourReport(findings=tuple(findings), metrics=metrics, requests=len(history))
