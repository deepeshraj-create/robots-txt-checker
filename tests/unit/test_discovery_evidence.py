"""Stage 7a: variants and hosts from evidence already held (brief §7.2).

The properties that matter most are negative: no host appears without a line
of evidence naming it, nothing below the threshold is analysed, nothing is
followed past one hop, and a non-standard robots.txt is never fetchable.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from robots_intel.application.use_cases.discover_hosts import SourceReport, _status
from robots_intel.config import DiscoverySettings, HistorySettings, Settings
from robots_intel.domain.origins.discovery import (
    ANALYSE_THRESHOLD,
    CONFIDENCE,
    hosts_from_names,
    hosts_from_redirects,
    hosts_from_robots,
    non_standard_candidates,
    plan_additional_origins,
    related_hosts,
    site_root,
    variants_for,
    www_counterpart,
)
from robots_intel.domain.origins.models import DiscoveredHost, Origin
from robots_intel.domain.robots.parser import parse_robots
from robots_intel.domain.status import DiscoverySource, ResourceKind

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
ORIGIN = Origin("https", "example.com")


def parse(text: str) -> object:
    return parse_robots(text.encode(), origin_host=ORIGIN.host)


# --------------------------------------------------------------------------- #
# relatedness
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("host", "root"),
    [
        ("example.com", "example.com"),
        ("www.example.com", "example.com"),
        ("a.b.example.com", "example.com"),
        ("shop.example.co.uk", "example.co.uk"),
        ("example.co.uk", "example.co.uk"),
        ("x.example.com.au", "example.com.au"),
        ("example.de", "example.de"),
        ("localhost", "localhost"),
        ("127.0.0.1", "127.0.0.1"),
        ("EXAMPLE.com.", "example.com"),
    ],
)
def test_site_root(host: str, root: str) -> None:
    assert site_root(host) == root


@pytest.mark.parametrize(
    ("first", "second", "related"),
    [
        ("example.com", "www.example.com", True),
        ("cdn.example.com", "example.com", True),
        ("example.com", "example.net", False),
        ("example.com", "notexample.com", False),
        ("127.0.0.1", "127.0.0.1", True),
        ("127.0.0.1", "127.0.0.2", False),
        ("127.0.0.1", "localhost", False),
    ],
)
def test_related_hosts(first: str, second: str, related: bool) -> None:
    assert related_hosts(first, second) is related


@pytest.mark.parametrize(
    ("host", "counterpart"),
    [
        ("example.com", "www.example.com"),
        ("www.example.com", "example.com"),
        ("example.co.uk", "www.example.co.uk"),
        ("blog.example.com", None),
        ("www.blog.example.com", None),
        ("localhost", None),
        ("127.0.0.1", None),
        ("[::1]", None),
    ],
)
def test_www_counterpart_only_for_a_site_apex(host: str, counterpart: str | None) -> None:
    assert www_counterpart(host) == counterpart


# --------------------------------------------------------------------------- #
# variants
# --------------------------------------------------------------------------- #


def test_variants_are_off_unless_configured() -> None:
    assert variants_for(ORIGIN) == ()


def test_each_variant_switch_gives_one_variant_and_says_why() -> None:
    variants = variants_for(ORIGIN, scheme_variant=True, www_variant=True)
    assert [v.origin.key for v in variants] == ["http://example.com", "https://www.example.com"]
    assert all(v.derived_from == ORIGIN for v in variants)
    assert all(v.reason.startswith("configured") for v in variants)


def test_variants_are_not_combined() -> None:
    """http *and* www gives two variants, never http://www as a third guess."""
    keys = {v.origin.key for v in variants_for(ORIGIN, scheme_variant=True, www_variant=True)}
    assert "http://www.example.com" not in keys


def test_the_port_variant_is_the_default_port_beside_an_explicit_one() -> None:
    explicit = Origin("https", "example.com", 8443)
    (variant,) = variants_for(explicit, default_port_variant=True, scheme_variant=True)
    assert variant.origin.key == "https://example.com"
    assert variants_for(ORIGIN, default_port_variant=True) == ()


# --------------------------------------------------------------------------- #
# hosts from the robots.txt
# --------------------------------------------------------------------------- #


def test_sitemap_and_host_lines_name_hosts_with_the_line_as_evidence() -> None:
    result = parse(
        "User-agent: *\n"
        "Disallow:\n"
        "Sitemap: https://cdn.example.com/s.xml\n"
        "Sitemap: https://sitemaps.hoster.net/a.xml\n"
        "Host: www.example.com\n"
    )
    hosts = {h.host: h for h in hosts_from_robots(result, ORIGIN, now=NOW)}  # type: ignore[arg-type]
    assert set(hosts) == {"cdn.example.com", "sitemaps.hoster.net", "www.example.com"}
    assert hosts["cdn.example.com"].evidence == "line 3: Sitemap: https://cdn.example.com/s.xml"
    assert hosts["cdn.example.com"].confidence == CONFIDENCE[(DiscoverySource.SITEMAP_DIRECTIVE, True)]
    assert hosts["sitemaps.hoster.net"].confidence < ANALYSE_THRESHOLD
    assert hosts["www.example.com"].source is DiscoverySource.HOST_DIRECTIVE
    assert all(h.discovered_at == NOW for h in hosts.values())


def test_the_origins_own_host_and_relative_sitemaps_name_nothing() -> None:
    result = parse("Sitemap: https://example.com/s.xml\nSitemap: /relative.xml\nHost: example.com\n")
    assert hosts_from_robots(result, ORIGIN, now=NOW) == ()  # type: ignore[arg-type]


def test_a_host_named_twice_by_one_source_is_recorded_once() -> None:
    result = parse("Sitemap: https://cdn.example.com/a.xml\nSitemap: https://cdn.example.com/b.xml\n")
    (host,) = hosts_from_robots(result, ORIGIN, now=NOW)  # type: ignore[arg-type]
    assert "a.xml" in host.evidence


@pytest.mark.parametrize("value", ["", "not a host at all !", "ftp://files.example.com/", "mailto:x@y.z"])
def test_unusable_host_values_are_ignored(value: str) -> None:
    result = parse(f"Host: {value}\nSitemap: {value}\n")
    assert hosts_from_robots(result, ORIGIN, now=NOW) == ()  # type: ignore[arg-type]


def test_an_idn_host_is_recorded_in_punycode() -> None:
    result = parse("Host: www.bücher.example\n")
    (host,) = hosts_from_robots(result, ORIGIN, now=NOW)  # type: ignore[arg-type]
    assert host.host == "www.xn--bcher-kva.example"


# --------------------------------------------------------------------------- #
# redirects
# --------------------------------------------------------------------------- #


def test_redirect_targets_are_hosts_and_relative_locations_are_not() -> None:
    hosts = hosts_from_redirects(
        ["https://www.example.com/robots.txt", "/robots.txt", "https://elsewhere.net/robots.txt"],
        ORIGIN,
        now=NOW,
    )
    by_host = {h.host: h for h in hosts}
    assert set(by_host) == {"www.example.com", "elsewhere.net"}
    assert by_host["www.example.com"].evidence.startswith("redirect hop 1")
    assert by_host["www.example.com"].confidence == 0.95
    assert by_host["elsewhere.net"].confidence == 0.6


# --------------------------------------------------------------------------- #
# the central property: nothing without evidence
# --------------------------------------------------------------------------- #

LABEL = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=8)
HOSTS = st.builds(lambda a, b: f"{a}.{b}.test", LABEL, LABEL)


@settings(max_examples=150, deadline=None)
@given(
    sitemaps=st.lists(HOSTS, max_size=5),
    host_lines=st.lists(HOSTS, max_size=3),
    redirects=st.lists(HOSTS, max_size=3),
    noise=st.lists(st.sampled_from(["Disallow: /x", "Allow: /", "# a comment", "Crawl-delay: 2"])),
)
def test_every_discovered_host_is_named_by_its_evidence(
    sitemaps: list[str], host_lines: list[str], redirects: list[str], noise: list[str]
) -> None:
    lines = ["User-agent: *", *noise]
    lines += [f"Sitemap: https://{h}/s.xml" for h in sitemaps]
    lines += [f"Host: {h}" for h in host_lines]
    result = parse("\n".join(lines) + "\n")
    found = hosts_from_robots(result, ORIGIN, now=NOW)  # type: ignore[arg-type]
    found += hosts_from_redirects([f"https://{h}/robots.txt" for h in redirects], ORIGIN, now=NOW)

    named = set(sitemaps) | set(host_lines) | set(redirects)
    assert {h.host for h in found} == named
    for host in found:
        assert host.host in host.evidence
        assert 0.0 <= host.confidence <= 1.0


# --------------------------------------------------------------------------- #
# non-standard candidates
# --------------------------------------------------------------------------- #


def test_candidates_are_read_from_comments_values_and_redirects_and_never_fetchable() -> None:
    result = parse(
        "# see /shop/robots.txt and https://example.com/blog/robots.txt\n"
        "User-agent: *\n"
        "Disallow: /old/robots.txt\n"
    )
    candidates = non_standard_candidates(
        result,  # type: ignore[arg-type]
        ORIGIN,
        redirect_locations=["https://example.com/en/robots.txt"],
    )
    assert [c.url for c in candidates] == [
        "https://example.com/shop/robots.txt",
        "https://example.com/blog/robots.txt",
        "https://example.com/old/robots.txt",
        "https://example.com/en/robots.txt",
    ]
    assert all(c.kind is ResourceKind.NON_STANDARD_CANDIDATE for c in candidates)
    assert not any(c.is_fetchable_by_default for c in candidates)
    assert all("not fetched" in c.notes[0] for c in candidates)


@pytest.mark.parametrize(
    "text",
    [
        "# the root https://example.com/robots.txt is not a candidate",
        "# nor is /robots.txt",
        "# another host https://other.org/a/robots.txt is not ours",
        "# not a robots file: /a/robots.txt.bak or /a/robots.txtx",
        "# scheme-relative //example.com/robots.txt",
        "# a path only containing it /a/robots.txt/more",
    ],
)
def test_no_false_candidates(text: str) -> None:
    assert non_standard_candidates(parse(text + "\n"), ORIGIN) == ()  # type: ignore[arg-type]


def test_candidates_without_a_parse_come_from_redirects_only() -> None:
    (candidate,) = non_standard_candidates(None, ORIGIN, redirect_locations=["/fr/robots.txt"])
    assert candidate.url == "https://example.com/fr/robots.txt"


# --------------------------------------------------------------------------- #
# planning
# --------------------------------------------------------------------------- #


def host(
    name: str, confidence: float, source: DiscoverySource = DiscoverySource.HOST_DIRECTIVE
) -> DiscoveredHost:
    return DiscoveredHost(name, source, f"evidence for {name}", NOW, confidence, Origin("https", name))


def test_the_plan_analyses_variants_then_hosts_by_confidence() -> None:
    plan = plan_additional_origins(
        ORIGIN,
        variants=variants_for(ORIGIN, scheme_variant=True),
        hosts=[host("b.example.com", 0.8), host("a.example.com", 0.9), host("z.other.net", 0.3)],
    )
    assert [p.resource.origin.key for p in plan.planned] == [
        "http://example.com",
        "https://a.example.com",
        "https://b.example.com",
    ]
    assert all(p.resource.kind is ResourceKind.ADDITIONAL for p in plan.planned)
    assert plan.planned[1].resource.discovered_from is not None
    assert plan.not_analysed == (("https://z.other.net", "confidence 0.30 is below 0.50: recorded only"),)


def test_the_plan_never_repeats_an_origin_the_run_already_has() -> None:
    plan = plan_additional_origins(
        ORIGIN,
        hosts=[host("a.example.com", 0.9), host("example.com", 0.9)],
        already=["https://a.example.com"],
    )
    assert plan.planned == ()
    assert {key for key, _ in plan.not_analysed} == {"https://a.example.com", "https://example.com"}


def test_the_plan_is_capped() -> None:
    plan = plan_additional_origins(ORIGIN, hosts=[host(f"h{i}.example.com", 0.9) for i in range(5)], limit=2)
    assert len(plan.planned) == 2
    assert sum("over the cap" in reason for _, reason in plan.not_analysed) == 3


def test_the_plan_is_deterministic() -> None:
    hosts = [host(f"h{i}.example.com", 0.9) for i in (3, 1, 2)]
    first = plan_additional_origins(ORIGIN, hosts=hosts)
    second = plan_additional_origins(ORIGIN, hosts=list(reversed(hosts)))
    assert first == second


def test_the_threshold_is_configurable() -> None:
    hosts = [host("z.other.net", 0.3)]
    assert plan_additional_origins(ORIGIN, hosts=hosts).planned == ()
    assert len(plan_additional_origins(ORIGIN, hosts=hosts, threshold=0.3).planned) == 1


# --------------------------------------------------------------------------- #
# switches for sources that do not exist yet
# --------------------------------------------------------------------------- #


def test_an_unbuilt_discovery_switch_is_warned_about_not_silently_ignored() -> None:
    """Passive DNS is not built (ADR 0016); CT and the CC index are since 7b, history since 7e (ADR 0019)."""
    quiet = Settings(environment="ci")
    assert not any("not implemented yet" in w for w in quiet.startup_warnings())
    loud = Settings(
        environment="ci",
        discovery=DiscoverySettings(
            certificate_transparency=True,
            common_crawl_index=True,
            passive_dns=True,
            passive_dns_api_key="placeholder-not-a-key",
        ),
        history=HistorySettings(enabled=True),
    )
    (warning,) = [w for w in loud.startup_warnings() if "not implemented yet" in w]
    assert "discovery.passive_dns" in warning
    assert "certificate_transparency" not in warning
    assert "common_crawl_index" not in warning
    assert "history.enabled" not in warning  # wired into runs in Stage 7e


# --------------------------------------------------------------------------- #
# third-party names (Stage 7b)
# --------------------------------------------------------------------------- #


def test_names_from_a_source_keep_only_related_hosts() -> None:
    origin = Origin("https", "www.example.com")
    found = hosts_from_names(
        [
            ("*.example.com", "wildcard"),
            ("www.example.com", "the origin itself"),
            ("shop.example.com", "a sibling"),
            ("example.org", "another site"),
            ("http://example.com/robots.txt", "a capture"),
            ("", "empty"),
        ],
        origin,
        source=DiscoverySource.CERTIFICATE_TRANSPARENCY,
        now=datetime(2026, 12, 5, tzinfo=UTC),
    )
    assert [(h.host, h.evidence) for h in found] == [
        ("shop.example.com", "a sibling"),
        ("example.com", "a capture"),
    ]
    assert found[1].origin_hint == Origin("http", "example.com")
    assert found[0].origin_hint == Origin("https", "shop.example.com")


@pytest.mark.parametrize(
    ("reports", "status"),
    [
        ((), "no_evidence"),
        ((("a", False),), "source_unavailable"),
        ((("a", True), ("b", False)), "rate_limited"),
        (((None, False),), "no_evidence"),
    ],
)
def test_nothing_found_says_why(reports: tuple[tuple[str | None, bool], ...], status: str) -> None:
    built = [SourceReport(DiscoverySource.CERTIFICATE_TRANSPARENCY, 0, False, r, rl) for r, rl in reports]
    assert _status((), (), built).value == status
