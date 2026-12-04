"""The metric set, and the one rule that keeps it affordable.

A label whose values are unbounded — a host, a URL, an origin id — makes every
scrape grow with the input. On a run of tens of thousands of origins that is an
outage, not a slow dashboard. These tests hold the label sets closed.
"""

from __future__ import annotations

import pytest
from prometheus_client.parser import text_string_to_metric_families

from robots_intel.domain.status import ChallengeClass, ProviderName, RetrievalStatus
from robots_intel.infrastructure.observability.metrics import (
    LATENCY_BUCKETS,
    Metrics,
    NullMetrics,
    build_metrics,
)

BANNED_LABELS = frozenset(
    {
        "host",
        "hostname",
        "origin",
        "origin_id",
        "url",
        "target",
        "run_id",
        "attempt_id",
        "resource_id",
        "sha256",
        "user_agent",
        "path",
        "ip",
        "address",
    }
)
"""Label names whose value space is the input, not a fixed vocabulary."""


@pytest.fixture
def metrics() -> Metrics:
    return Metrics()


def test_no_metric_carries_an_unbounded_label(metrics: Metrics) -> None:
    offenders: list[str] = []
    for collector in metrics.registry._collector_to_names:
        for label in getattr(collector, "_labelnames", ()):
            if label in BANNED_LABELS:
                offenders.append(f"{getattr(collector, '_name', collector)}: {label}")
    assert offenders == [], offenders


def test_every_metric_name_is_namespaced(metrics: Metrics) -> None:
    rendered = metrics.render().decode("utf-8")
    names = {line.split(" ")[2] for line in rendered.splitlines() if line.startswith("# HELP ")}
    assert names
    assert all(name.startswith("robots_intel_") for name in names), sorted(names)


def test_the_registry_is_private_so_two_instances_do_not_collide() -> None:
    """Registering the same metric twice on the default registry raises."""
    first = Metrics()
    second = Metrics()
    assert first.registry is not second.registry


def test_the_scrape_payload_parses(metrics: Metrics) -> None:
    metrics.retrievals.labels(adapter="httpx", status=RetrievalStatus.SUCCESS).inc()
    metrics.retrieval_seconds.labels(adapter="httpx").observe(0.4)
    families = list(text_string_to_metric_families(metrics.render().decode("utf-8")))
    by_name = {family.name: family for family in families}
    assert by_name["robots_intel_retrievals"].samples[0].value == 1.0
    assert "robots_intel_retrieval_seconds" in by_name


def test_status_labels_take_enum_values(metrics: Metrics) -> None:
    """The label vocabulary is an enum, which is what makes it closed."""
    for status in RetrievalStatus:
        metrics.retrievals.labels(adapter="httpx", status=status).inc()
    rendered = metrics.render().decode("utf-8")
    for status in RetrievalStatus:
        assert f'status="{status.value}"' in rendered


def test_challenge_labels_take_provider_and_class(metrics: Metrics) -> None:
    metrics.challenges.labels(
        provider=ProviderName.CLOUDFLARE, challenge_class=ChallengeClass.JS_CHALLENGE
    ).inc()
    rendered = metrics.render().decode("utf-8")
    assert 'provider="cloudflare"' in rendered
    assert f'challenge_class="{ChallengeClass.JS_CHALLENGE.value}"' in rendered


def test_the_latency_buckets_reach_past_a_browser_retrieval() -> None:
    """A challenged origin behind a browser takes tens of seconds; it must not
    all land in +Inf."""
    assert tuple(sorted(LATENCY_BUCKETS)) == LATENCY_BUCKETS
    assert max(LATENCY_BUCKETS) >= 60.0
    assert min(LATENCY_BUCKETS) <= 0.05


def test_the_refusal_counters_exist_because_a_refusal_is_a_caller_bug(metrics: Metrics) -> None:
    metrics.policy_refusals.labels(kind="out_of_scope_url").inc()
    metrics.ssrf_blocks.labels(reason="loopback").inc()
    rendered = metrics.render().decode("utf-8")
    assert "robots_intel_policy_refusals_total" in rendered
    assert "robots_intel_ssrf_blocks_total" in rendered


# --------------------------------------------------------------------------- #
# The null object
# --------------------------------------------------------------------------- #


def test_metrics_can_be_switched_off() -> None:
    assert isinstance(build_metrics(enabled=False), NullMetrics)
    assert isinstance(build_metrics(enabled=True), Metrics)


def test_the_null_object_accepts_every_call_the_real_one_does() -> None:
    """So no adapter has to ask whether metrics are enabled."""
    null = NullMetrics()
    null.retrievals.labels(adapter="httpx", status="success").inc()
    null.queue_depth.labels(state="pending").set(3)
    null.runs_in_flight.inc()
    null.runs_in_flight.dec()
    null.retrieval_seconds.labels(adapter="httpx").observe(1.0)
    with null.parse_seconds.labels(profile="rfc9309"):
        pass
    assert null.render() == b""
