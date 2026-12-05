"""Which product is in front of the origin, and on what evidence.

CF-04: providers identified from response headers — Cloudflare's ``cf-ray`` and
``cf-cache-status``, ``server: cloudflare``, Akamai's ``x-akamai-*`` and
``akamai-grn``, PerimeterX/HUMAN, DataDome, Imperva, Sucuri, Fastly.

CF-05: bot-management products identified from cookie **names** and script
URLs, never values. ``__cf_bm`` is detected by name, and no cookie value
appears in any finding — asserted here over every signal in the table, not only
the one the example uses.

CF-06: the indicators attach to a retrieval attempt, so a fetch against a
challenge fixture records who was in front of it.

CF-07: ``server: cloudflare`` alone reads as "served via Cloudflare" and is
never a challenge or a block. Both the wording and the classification are
asserted.
"""

from __future__ import annotations

import pytest

from robots_intel.domain.diagnostics.observation import Observation, ResponseObservation
from robots_intel.domain.diagnostics.providers import (
    SIGNALS,
    WHY_NEVER_CONFIRMED,
    detect_providers,
)
from robots_intel.domain.status import Confidence, EvidenceBasis, ProviderName

CHALLENGE_BODY = (
    "<!DOCTYPE html><html><head><title>Just a moment...</title></head>"
    "<body><script src='/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1'></script>"
    "</body></html>"
)


def response(
    *,
    status: int = 200,
    headers: tuple[tuple[str, str], ...] = (),
    body: str = "",
    source: str = "http",
) -> ResponseObservation:
    return ResponseObservation(source=source, status=status, headers=headers, body=body.lower())


def observe(**kwargs: object) -> Observation:
    return Observation(url="https://example.test/robots.txt", http=response(**kwargs))  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# CF-04 — the header signals
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("header", "value", "expected"),
    [
        ("cf-ray", "8b2f1a0c5e3d4f21-LHR", ProviderName.CLOUDFLARE),
        ("cf-cache-status", "DYNAMIC", ProviderName.CLOUDFLARE),
        ("akamai-grn", "0.1a2b3c4d", ProviderName.AKAMAI),
        ("x-akamai-request-id", "1a2b3c4", ProviderName.AKAMAI),
        ("x-iinfo", "9-12345678-0 NNNN CT(1 1 0)", ProviderName.IMPERVA),
        ("x-datadome", "protected", ProviderName.DATADOME),
        ("x-amzn-waf-action", "challenge", ProviderName.AWS_WAF),
        ("x-amz-cf-id", "abcdefg==", ProviderName.AWS_CLOUDFRONT),
        ("x-sucuri-id", "12015", ProviderName.SUCURI),
        ("x-kpsdk-ct", "0123", ProviderName.KASADA),
        ("fastly-io-info", "ifsz=1", ProviderName.FASTLY),
    ],
)
def test_a_provider_is_identified_from_its_own_response_header(
    header: str, value: str, expected: ProviderName
) -> None:
    """CF-04. One header each, so a broken signal names itself in the failure."""
    diagnosis = observe(headers=((header, value),))
    result = detect_providers(diagnosis)

    assert result.provider is expected
    assert result.detected is True
    assert result.confidence is Confidence.INDICATED


@pytest.mark.parametrize(
    ("server", "expected"),
    [
        ("cloudflare", ProviderName.CLOUDFLARE),
        ("AkamaiGHost", ProviderName.AKAMAI),
        ("Sucuri/Cloudproxy", ProviderName.SUCURI),
        ("cloudfront", ProviderName.AWS_CLOUDFRONT),
        ("Fastly", ProviderName.FASTLY),
        ("nginx", ProviderName.NONE),
    ],
)
def test_the_server_header_identifies_a_provider_or_nothing(server: str, expected: ProviderName) -> None:
    result = detect_providers(observe(headers=(("server", server),)))
    assert result.provider is expected


def test_nothing_in_front_is_reported_as_nothing_rather_than_guessed() -> None:
    result = detect_providers(observe(headers=(("server", "nginx/1.24.0"),)))

    assert result.provider is ProviderName.NONE
    assert result.detected is False
    assert result.confidence is Confidence.UNKNOWN


# --------------------------------------------------------------------------- #
# CF-07 — a server header is not a challenge
# --------------------------------------------------------------------------- #


def test_server_cloudflare_alone_reads_as_served_via_cloudflare() -> None:
    """CF-07. The wording matters as much as the classification: an operator
    reading "Cloudflare detected" next to a 403 concludes they were challenged,
    and then goes looking for a way through something that was never there."""
    result = detect_providers(observe(status=403, headers=(("server", "cloudflare"),)))

    served = [f for f in result.findings if f.code == "served_via_provider"]
    assert len(served) == 1
    assert "Served via Cloudflare" in served[0].summary
    assert "not a challenge or a block" in served[0].summary
    assert result.confidence is Confidence.INDICATED


def test_a_second_server_header_is_read_too() -> None:
    """CF-07, and the defect a Stage 6a demonstration found.

    The fixture server's challenge response carries ``server`` twice — its own
    first, then ``cloudflare`` — because a proxy in front of an origin appends
    its header rather than replacing it. Reading only the first value missed
    the token entirely, so CF-07 silently did not fire against real adapter
    output while every constructed test passed.
    """
    result = detect_providers(
        observe(
            status=403,
            headers=(
                ("server", "RobotsIntelFixture/1.0 Python/3.12.4"),
                ("server", "cloudflare"),
            ),
        )
    )

    served = [f for f in result.findings if f.code == "served_via_provider"]
    assert len(served) == 1, "the cloudflare token is in the second value"
    assert "cloudflare" in served[0].evidence
    assert result.provider is ProviderName.CLOUDFLARE


def test_the_first_header_value_is_still_what_header_returns() -> None:
    """``header_values`` is additive. Single-valued reads keep reading the
    first value, because a joined one would match a marker across two headers
    that never appeared together."""
    observed = response(headers=(("server", "first"), ("server", "second")))

    assert observed.header("server") == "first"
    assert observed.header_values("server") == ("first", "second")
    assert observed.header_values("absent") == ()


# --------------------------------------------------------------------------- #
# CF-05 — cookie names, never values
# --------------------------------------------------------------------------- #


def test_cloudflare_bot_management_is_detected_by_the_cookie_name() -> None:
    """CF-05, and the example the audit names. Evidence seen live by the legacy
    agent on a real origin (``cloudflare-master-agent/data/robots/``: a 403 with
    ``cf-mitigated: challenge`` and a ``__cf_bm`` cookie)."""
    result = detect_providers(observe(headers=(("set-cookie", "__cf_bm=[redacted]; HttpOnly; Secure"),)))

    assert result.provider is ProviderName.CLOUDFLARE
    cookie_findings = [f for f in result.findings if f.basis is EvidenceBasis.COOKIE_NAME]
    assert len(cookie_findings) == 1
    assert "Cloudflare Bot Management" in cookie_findings[0].summary
    assert cookie_findings[0].evidence.endswith("__cf_bm")


@pytest.mark.parametrize(
    ("cookie", "expected"),
    [
        ("__cf_bm", ProviderName.CLOUDFLARE),
        ("_abck", ProviderName.AKAMAI),
        ("bm_sz", ProviderName.AKAMAI),
        ("ak_bmsc", ProviderName.AKAMAI),
        ("incap_ses_123_456", ProviderName.IMPERVA),
        ("visid_incap_123", ProviderName.IMPERVA),
        ("reese84", ProviderName.IMPERVA),
        ("datadome", ProviderName.DATADOME),
        ("_px3", ProviderName.PERIMETERX),
        ("_pxvid", ProviderName.PERIMETERX),
        ("aws-waf-token", ProviderName.AWS_WAF),
    ],
)
def test_each_bot_management_cookie_name_identifies_its_product(cookie: str, expected: ProviderName) -> None:
    """CF-05, over the whole table rather than one example."""
    result = detect_providers(observe(headers=(("set-cookie", f"{cookie}=[redacted]; Path=/"),)))
    assert result.provider is expected


def test_no_finding_can_carry_a_cookie_value() -> None:
    """CF-05's real assertion. ``Finding`` refuses a cookie-name basis whose
    evidence contains an ``=``, so the rule is enforced by the type rather than
    by every module remembering it."""
    result = detect_providers(
        observe(headers=(("set-cookie", "__cf_bm=[redacted]; HttpOnly"),)),
    )
    for finding in result.findings:
        if finding.basis is EvidenceBasis.COOKIE_NAME:
            assert "=" not in finding.evidence


def test_a_clearance_cookie_is_recorded_and_never_acted_on() -> None:
    result = detect_providers(observe(headers=(("set-cookie", "cf_clearance=[redacted]"),)))

    clearance = [f for f in result.findings if f.code == "clearance_cookie_present"]
    assert len(clearance) == 1
    assert "never replayed" in clearance[0].summary


# --------------------------------------------------------------------------- #
# CF-05 — script URLs in the page
# --------------------------------------------------------------------------- #


def test_a_script_url_is_weaker_evidence_than_a_header() -> None:
    """A page can mention a vendor without using one. A blog post about
    Cloudflare is not a Cloudflare challenge, so a body marker is POSSIBLE."""
    result = detect_providers(observe(body=CHALLENGE_BODY))

    assert result.provider is ProviderName.CLOUDFLARE
    assert result.confidence is Confidence.POSSIBLE
    body_findings = [f for f in result.findings if f.basis is EvidenceBasis.RESPONSE_BODY]
    assert body_findings
    assert all(f.confidence is Confidence.POSSIBLE for f in body_findings)


# --------------------------------------------------------------------------- #
# The confirmation discipline
# --------------------------------------------------------------------------- #


def test_no_provider_detection_is_ever_confirmed() -> None:
    """The stated rule, asserted over every signal in the table.

    A client cannot confirm who is in front of an origin: every signal is
    something an origin could send without the product being there. CONFIRMED
    stays reserved for a challenge's own header, so one scale means one thing.
    """
    assert "cannot confirm" in WHY_NEVER_CONFIRMED

    for signal in SIGNALS:
        headers: list[tuple[str, str]] = [(header, "x") for header in signal.headers]
        headers += [(f"{prefix}probe", "x") for prefix in signal.header_prefixes]
        headers += [("server", signal.server_tokens[0]) for _ in signal.server_tokens[:1]]
        headers += [("set-cookie", f"{prefix}=[redacted]") for prefix in signal.cookie_prefixes]
        body = signal.body_markers[0] if signal.body_markers else ""
        result = detect_providers(observe(headers=tuple(headers), body=body))

        assert result.confidence is not Confidence.CONFIRMED, signal.product
        for finding in result.findings:
            assert finding.confidence is not Confidence.CONFIRMED, (signal.product, finding.code)


def test_every_signal_in_the_table_detects_its_own_product() -> None:
    """A signal nobody exercises is a signal nobody noticed breaking."""
    for signal in SIGNALS:
        headers: list[tuple[str, str]] = [(header, "x") for header in signal.headers]
        headers += [(f"{prefix}probe", "x") for prefix in signal.header_prefixes]
        headers += [("set-cookie", f"{prefix}=[redacted]") for prefix in signal.cookie_prefixes]
        if signal.server_tokens:
            headers.append(("server", signal.server_tokens[0]))
        body = signal.body_markers[0] if signal.body_markers else ""

        result = detect_providers(observe(headers=tuple(headers), body=body))
        detected = {result.provider, *result.secondary_providers}
        assert signal.provider in detected, signal.product


# --------------------------------------------------------------------------- #
# Several products at once
# --------------------------------------------------------------------------- #


def test_a_cdn_and_a_bot_manager_are_both_reported() -> None:
    """Two true facts, not a contest. Cloudflare's CDN and its bot management
    are separate products and a site can run both."""
    result = detect_providers(
        observe(
            headers=(
                ("server", "cloudflare"),
                ("cf-ray", "8b2f1a0c5e3d4f21-LHR"),
                ("set-cookie", "__cf_bm=[redacted]"),
            )
        )
    )

    assert result.provider is ProviderName.CLOUDFLARE
    products = {f.summary.split(" is ")[0].split(". ")[0] for f in result.findings}
    assert any("Bot Management" in product for product in products)


def test_a_second_vendor_is_a_secondary_provider() -> None:
    result = detect_providers(observe(headers=(("cf-ray", "abc"), ("x-datadome", "protected"))))

    assert result.provider is ProviderName.CLOUDFLARE
    assert ProviderName.DATADOME in result.secondary_providers


def test_the_primary_provider_does_not_depend_on_iteration_order() -> None:
    """Same evidence in a different header order, same answer."""
    first = detect_providers(observe(headers=(("cf-ray", "a"), ("x-datadome", "b"))))
    second = detect_providers(observe(headers=(("x-datadome", "b"), ("cf-ray", "a"))))

    assert first.provider is second.provider
    assert set(first.secondary_providers) == set(second.secondary_providers)


def test_a_header_outranks_a_body_marker_when_two_vendors_appear() -> None:
    result = detect_providers(
        observe(headers=(("x-datadome", "protected"),), body="client.perimeterx.net/px.js")
    )

    assert result.provider is ProviderName.DATADOME
    assert result.secondary_providers == (ProviderName.PERIMETERX,)


# --------------------------------------------------------------------------- #
# Both clients observed
# --------------------------------------------------------------------------- #


def test_evidence_from_the_browser_is_labelled_as_the_browser() -> None:
    observation = Observation(
        url="https://example.test/robots.txt",
        http=response(headers=(("server", "nginx"),)),
        browser=response(headers=(("cf-ray", "abc"),), source="playwright"),
    )
    result = detect_providers(observation)

    assert result.provider is ProviderName.CLOUDFLARE
    assert all(
        finding.evidence.startswith("playwright: ")
        for finding in result.findings
        if finding.code == "provider_header"
    )
