"""IP intelligence: CF-44 in ``docs/AUDIT.md``.

``none`` / ``mock`` / ``http`` providers, provider-asserted facts kept apart
from inferred ones, and — the capability's whole point — an explicit "unknown"
when there is no provider, no address or no answer.

The ``http`` provider is exercised through ``httpx.MockTransport``: no request
leaves this machine, and the test says so by construction.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from robots_intel.config import DiagnosticsSettings
from robots_intel.domain.diagnostics.ip import IpReport, ip_basics, ip_findings, normalise_provider_record
from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.status import Confidence, EvidenceBasis, Severity
from robots_intel.infrastructure.network.ip_intel import (
    HttpIpIntelligence,
    MockIpIntelligence,
    NoIpIntelligence,
    check_url_template,
)
from tests.conftest import FakeClock

TEMPLATE = "https://ipinfo.example.invalid/{ip}/json"
PUBLIC = "8.8.8.8"
"""A public address. Documentation ranges such as 203.0.113.0/24 count as
private to ``ipaddress``, and so to ``ip_basics``. No request is made to it."""


# --------------------------------------------------------------------------- #
# domain
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("value", "version", "private"),
    [
        ("8.8.8.8", 4, False),
        ("10.1.2.3", 4, True),
        ("100.64.0.1", 4, True),
        ("127.0.0.1", 4, True),
        ("::1", 6, True),
        ("fe80::1", 6, True),
        ("2001:4860:4860::8888", 6, False),
    ],
)
def test_cf_44_basics(value: str, version: int, private: bool) -> None:
    basics = ip_basics(value)
    assert (basics.version, basics.private) == (version, private)


@pytest.mark.parametrize("value", [None, "", "not an ip", "999.1.1.1"])
def test_cf_44_not_an_address_is_none_not_an_error(value: str | None) -> None:
    assert ip_basics(value).ip is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            {"org": "AS15169 Google LLC", "country": "US", "privacy": {"hosting": True, "proxy": False}},
            ("AS15169", "Google LLC", "US", True, False),
        ),
        (
            {"as": "AS16509 Amazon.com, Inc.", "countryCode": "DE", "hosting": True, "proxy": True},
            ("AS16509", None, "DE", True, True),
        ),
        (
            {"asn": {"asn": "AS64500", "name": "Example Net"}, "country_code": "GB"},
            ("AS64500", "Example Net", "GB", None, None),
        ),
        ({"asn": 64501, "as_name": "Numeric"}, ("AS64501", "Numeric", None, None, None)),
        ({}, (None, None, None, None, None)),
    ],
)
def test_cf_44_provider_shapes_are_normalised(raw: dict[str, Any], expected: tuple[object, ...]) -> None:
    """``(asn, as_name, country, hosting, relay)``; ``as_name`` ``None`` means not checked."""
    asn, as_name, country, hosting, relay = expected
    record = normalise_provider_record(raw)
    assert (record.asn, record.country, record.hosting, record.relay) == (asn, country, hosting, relay)
    if as_name is not None:
        assert record.as_name == as_name


def test_cf_44_no_address_is_an_explicit_unknown() -> None:
    (finding,) = ip_findings(IpReport(ip=None, provider="none"))
    assert finding.code == "ip_unknown"
    assert "cannot be assessed" in finding.summary


def test_cf_44_the_none_provider_is_an_explicit_unknown() -> None:
    codes = [f.code for f in ip_findings(IpReport(ip=PUBLIC, provider="none", lookup_error="no provider"))]
    assert codes == ["ip_lookup_unavailable"]


def test_cf_44_provider_facts_are_attributed_and_inferences_labelled() -> None:
    asserted = ip_findings(
        IpReport(
            PUBLIC,
            "http",
            "ipinfo.example.invalid",
            record=normalise_provider_record(
                {"hosting": True, "proxy": True, "reputation": 80, "country": "FR"}
            ),
        )
    )
    by_code = {f.code: f for f in asserted}
    assert set(by_code) == {"ip_hosting", "ip_relay", "ip_reputation", "ip_location"}
    assert "ipinfo.example.invalid" in by_code["ip_hosting"].summary
    assert "Not any CDN's score" in by_code["ip_reputation"].summary
    assert all(f.basis is EvidenceBasis.IP_INTELLIGENCE for f in asserted)

    inferred = ip_findings(
        IpReport(PUBLIC, "mock", record=normalise_provider_record({"org": "AS64500 Hetzner Online"}))
    )
    (hint,) = [f for f in inferred if f.code == "ip_hosting_inferred"]
    assert hint.confidence is Confidence.POSSIBLE
    assert "inferred" in hint.summary


def test_cf_44_a_low_reputation_value_is_information_only() -> None:
    (finding,) = ip_findings(IpReport(PUBLIC, "mock", record=normalise_provider_record({"reputation": 10})))
    assert (finding.code, finding.severity) == ("ip_reputation_value", Severity.INFO)


def test_cf_44_location_matters_only_beside_a_geographic_restriction() -> None:
    record = normalise_provider_record({"country": "FR", "region": "IDF"})
    plain = ip_findings(IpReport(PUBLIC, "mock", record=record))
    restricted = ip_findings(IpReport(PUBLIC, "mock", record=record), geographic_restriction=True)
    assert [(f.code, f.severity) for f in plain] == [("ip_location", Severity.INFO)]
    assert [(f.code, f.severity) for f in restricted] == [("ip_country", Severity.WARNING)]
    assert restricted[0].evidence == "FR / IDF"
    assert restricted[0].remediation == "Ask the site owner for access from this location."


def test_cf_44_a_private_address_is_said_to_be_private() -> None:
    codes = [
        f.code
        for f in ip_findings(IpReport("10.0.0.5", "http", lookup_error="private address: not looked up"))
    ]
    assert codes == ["ip_private", "ip_lookup_unavailable"]


# --------------------------------------------------------------------------- #
# providers
# --------------------------------------------------------------------------- #


async def test_cf_44_none_provider_answers_with_an_error_and_no_record() -> None:
    lookup = await NoIpIntelligence().lookup(PUBLIC)
    assert not lookup.ok
    assert lookup.error == "no IP-information provider is configured"


async def test_cf_44_mock_provider_reads_its_file(tmp_path: Path) -> None:
    path = tmp_path / "ips.json"
    path.write_text(json.dumps({PUBLIC: {"org": "AS64500 Example", "hosting": False}}), encoding="utf-8")
    provider = MockIpIntelligence(path)
    hit = await provider.lookup(PUBLIC)
    assert hit.ok
    assert hit.record is not None
    assert hit.record.asn == "AS64500"
    miss = await provider.lookup("198.51.100.1")
    assert miss.error == "not in the mock data"


@pytest.mark.parametrize("content", [None, "not json", "[1, 2]"])
async def test_cf_44_a_bad_mock_file_is_a_lookup_error_not_a_crash(
    tmp_path: Path, content: str | None
) -> None:
    path = tmp_path / "ips.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    lookup = await MockIpIntelligence(path).lookup(PUBLIC)
    assert not lookup.ok
    assert lookup.error


def _http(handler: Any, clock: FakeClock | None = None) -> HttpIpIntelligence:
    return HttpIpIntelligence(
        TEMPLATE,
        clock or FakeClock(),
        token="test-token",  # noqa: S106 - a placeholder sent only to a MockTransport
        transport=httpx.MockTransport(handler),
        cache_seconds=60.0,
    )


async def test_cf_44_http_provider_asks_about_our_address_and_caches_the_answer() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"org": "AS64500 Example", "country": "NL"})

    clock = FakeClock()
    provider = _http(handler, clock)
    try:
        first = await provider.lookup(PUBLIC)
        second = await provider.lookup(PUBLIC)
        clock.advance(61)
        third = await provider.lookup(PUBLIC)
    finally:
        await provider.aclose()
    assert first.ok
    assert first.source == "ipinfo.example.invalid"
    assert first.record is not None
    assert first.record.country == "NL"
    assert second.cached
    assert not first.cached
    assert not third.cached
    assert len(seen) == 2
    assert seen[0].url.path == f"/{PUBLIC}/json"
    assert seen[0].headers["authorization"] == "Bearer test-token"


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(500), "provider answered HTTP 500"),
        (httpx.Response(200, text="<html>"), "provider answer is not JSON"),
        (httpx.Response(200, json=[1]), "provider answer is not a JSON object"),
    ],
)
async def test_cf_44_http_provider_failures_are_answers(response: httpx.Response, error: str) -> None:
    provider = _http(lambda _request: response)
    try:
        lookup = await provider.lookup(PUBLIC)
    finally:
        await provider.aclose()
    assert lookup.error == error
    assert not lookup.ok


async def test_cf_44_http_provider_timeout_is_an_answer() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    provider = _http(handler)
    try:
        lookup = await provider.lookup(PUBLIC)
    finally:
        await provider.aclose()
    assert lookup.error is not None
    assert "timeout" in lookup.error


@pytest.mark.parametrize(
    "template",
    ["http://ipinfo.example.invalid/{ip}", "https://ipinfo.example.invalid/json", "ftp://x/{ip}", "{ip}"],
)
def test_cf_44_a_bad_template_is_refused(template: str) -> None:
    with pytest.raises(ConfigurationError):
        check_url_template(template)


def test_cf_44_settings_refuse_an_incomplete_provider() -> None:
    with pytest.raises(ValidationError, match="ip_intel_mock_file"):
        DiagnosticsSettings(ip_intel_provider="mock")
    with pytest.raises(ValidationError, match="HTTPS"):
        DiagnosticsSettings(ip_intel_provider="http", ip_intel_url_template="http://x.example.invalid/{ip}")
    with pytest.raises(ValidationError, match="not an IP address"):
        DiagnosticsSettings(egress_ip="example.com")
    assert DiagnosticsSettings().ip_intel_provider == "none"


def test_cf_36_settings_refuse_an_unpermitted_recovery_method_at_startup() -> None:
    with pytest.raises(ValidationError, match="refused technique"):
        DiagnosticsSettings(authorization_reference="T-1", recovery_methods=("residential_proxy",))
    with pytest.raises(ValidationError, match="authorisation reference"):
        DiagnosticsSettings(recovery_methods=("owner_supplied_copy",))
    assert DiagnosticsSettings(
        authorization_reference="T-1", recovery_methods=("owner_supplied_copy",)
    ).authorization.has_reference
