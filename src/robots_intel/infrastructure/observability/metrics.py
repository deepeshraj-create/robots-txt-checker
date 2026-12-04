"""Prometheus metrics.

Deliberately a small, fixed set. The rule applied to every metric here is that
its label values come from a **closed** set — an enum member, an adapter name, a
job type — never from a URL, a host or a header. An unbounded label is how a
metrics endpoint turns into an outage, and a host label on a system that
processes tens of thousands of origins is exactly that.

Per-origin detail belongs in the evidence record, which is queryable and
retained. These are for the operator's dashboard: throughput, failure shape,
latency, queue depth.

Everything lives in its own ``CollectorRegistry`` rather than the process-global
default, so a test can assert on a clean registry and two app instances in one
process do not collide on duplicate registration.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import TracebackType
from typing import Final, Self

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from prometheus_client.exposition import CONTENT_TYPE_LATEST

__all__ = [
    "CONTENT_TYPE_LATEST",
    "LATENCY_BUCKETS",
    "Metrics",
    "MetricsPort",
    "NullMetrics",
    "build_metrics",
]

LATENCY_BUCKETS: Final[tuple[float, ...]] = (
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
    20.0,
    30.0,
    60.0,
)
"""Seconds. Chosen for this workload rather than taken from a default: a
robots.txt is a small document, so the interesting region is under a second,
while a challenged origin behind a browser adapter can take tens of seconds and
the 30/60 buckets are what make that visible instead of lumping it into +Inf."""


@dataclass(slots=True)
class Metrics:
    """The metric set, bound to one registry."""

    registry: CollectorRegistry = field(default_factory=CollectorRegistry)

    retrievals: Counter = field(init=False)
    retrieval_seconds: Histogram = field(init=False)
    redirect_hops: Histogram = field(init=False)
    bytes_retrieved: Counter = field(init=False)
    policy_refusals: Counter = field(init=False)
    ssrf_blocks: Counter = field(init=False)
    challenges: Counter = field(init=False)
    rate_limit_waits: Counter = field(init=False)
    breaker_trips: Counter = field(init=False)
    jobs: Counter = field(init=False)
    job_seconds: Histogram = field(init=False)
    queue_depth: Gauge = field(init=False)
    runs_in_flight: Gauge = field(init=False)
    parse_seconds: Histogram = field(init=False)
    documents_parsed: Counter = field(init=False)

    def __post_init__(self) -> None:
        self.retrievals = Counter(
            "robots_intel_retrievals_total",
            "robots.txt retrieval attempts, by adapter and outcome.",
            ["adapter", "status"],
            registry=self.registry,
        )
        self.retrieval_seconds = Histogram(
            "robots_intel_retrieval_seconds",
            "Wall-clock time for one retrieval attempt, including redirects.",
            ["adapter"],
            buckets=LATENCY_BUCKETS,
            registry=self.registry,
        )
        self.redirect_hops = Histogram(
            "robots_intel_redirect_hops",
            "Redirect hops followed while fetching a robots.txt.",
            buckets=(0.0, 1.0, 2.0, 3.0, 4.0, 5.0),
            registry=self.registry,
        )
        self.bytes_retrieved = Counter(
            "robots_intel_bytes_retrieved_total",
            "Bytes of robots.txt body read from the network.",
            ["adapter"],
            registry=self.registry,
        )
        self.policy_refusals = Counter(
            "robots_intel_policy_refusals_total",
            "Requests refused by the retrieval policy. Any non-zero value is a bug "
            "in the caller: a refusal means something asked for a URL outside scope.",
            ["kind"],
            registry=self.registry,
        )
        self.ssrf_blocks = Counter(
            "robots_intel_ssrf_blocks_total",
            "Addresses refused by the SSRF guard, by reason.",
            ["reason"],
            registry=self.registry,
        )
        self.challenges = Counter(
            "robots_intel_challenges_total",
            "Challenges and refusals detected, by provider and class. The run stops "
            "for that origin; this counts how often that happens.",
            ["provider", "challenge_class"],
            registry=self.registry,
        )
        self.rate_limit_waits = Counter(
            "robots_intel_rate_limit_wait_seconds_total",
            "Seconds spent waiting on the per-host rate limiter.",
            registry=self.registry,
        )
        self.breaker_trips = Counter(
            "robots_intel_breaker_trips_total",
            "Per-host circuit breaker trips.",
            registry=self.registry,
        )
        self.jobs = Counter(
            "robots_intel_jobs_total",
            "Job outcomes, by type.",
            ["job_type", "outcome"],
            registry=self.registry,
        )
        self.job_seconds = Histogram(
            "robots_intel_job_seconds",
            "Time from claim to completion for one job.",
            ["job_type"],
            buckets=LATENCY_BUCKETS,
            registry=self.registry,
        )
        self.queue_depth = Gauge(
            "robots_intel_queue_depth",
            "Jobs in the queue, by state. Sampled on scrape.",
            ["state"],
            registry=self.registry,
        )
        self.runs_in_flight = Gauge(
            "robots_intel_runs_in_flight",
            "Analysis runs currently running.",
            registry=self.registry,
        )
        self.parse_seconds = Histogram(
            "robots_intel_parse_seconds",
            "Time to parse one robots.txt document.",
            buckets=(0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1.0),
            registry=self.registry,
        )
        self.documents_parsed = Counter(
            "robots_intel_documents_parsed_total",
            "Documents parsed, by parser profile and content validity.",
            ["profile", "validity"],
            registry=self.registry,
        )

    def render(self) -> bytes:
        """The scrape payload."""
        return generate_latest(self.registry)


@dataclass(slots=True)
class NullMetrics:
    """What runs when ``observability.metrics_enabled`` is false.

    A null object rather than ``None`` checks scattered through the call sites:
    an adapter should not have to know whether metrics are on.
    """

    def render(self) -> bytes:
        return b""

    def __getattr__(self, name: str) -> _NullMetric:
        return _NullMetric()


@dataclass(slots=True)
class _NullMetric:
    """Accepts every call the real metric types accept, and does nothing."""

    def labels(self, *_args: object, **_kwargs: object) -> Self:
        return self

    def inc(self, _amount: float = 1.0) -> None:
        return

    def dec(self, _amount: float = 1.0) -> None:
        return

    def set(self, _value: float) -> None:
        return

    def observe(self, _value: float) -> None:
        return

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        return


MetricsPort = Metrics | NullMetrics
"""What the composition root hands to everything else."""


def build_metrics(*, enabled: bool) -> MetricsPort:
    return Metrics() if enabled else NullMetrics()
