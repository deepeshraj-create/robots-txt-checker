"""Browser outcomes (CF-27) and the operator allow-list as a pure rule (CF-28)."""

from __future__ import annotations

import pytest

from robots_intel.domain.diagnostics.browser import (
    OURS,
    BrowserOutcome,
    BrowserVisit,
    browser_findings,
    classify_browser_failure,
    host_allowed,
    is_loopback_host,
    normalise_allowed_hosts,
    outcome_for_status,
)
from robots_intel.domain.status import Confidence, EvidenceBasis, Severity

# --------------------------------------------------------------------------- #
# CF-27: each outcome classified


@pytest.mark.parametrize(
    ("status", "outcome"),
    [
        (None, BrowserOutcome.NAVIGATION_ERROR),
        (200, BrowserOutcome.OK),
        (304, BrowserOutcome.OK),
        (401, BrowserOutcome.ACCESS_RESTRICTED),
        (403, BrowserOutcome.ACCESS_RESTRICTED),
        (451, BrowserOutcome.ACCESS_RESTRICTED),
        (418, BrowserOutcome.ACCESS_RESTRICTED),
        (404, BrowserOutcome.NOT_FOUND),
        (410, BrowserOutcome.NOT_FOUND),
        (429, BrowserOutcome.RATE_LIMITED),
        (500, BrowserOutcome.SERVER_ERROR),
        (503, BrowserOutcome.SERVER_ERROR),
    ],
)
def test_cf_27_each_status_maps_to_one_outcome(status: int | None, outcome: BrowserOutcome) -> None:
    assert outcome_for_status(status) is outcome


@pytest.mark.parametrize(
    ("message", "outcome"),
    [
        # Launch failures, as Playwright and the Windows loader word them.
        (
            "BrowserType.launch: Executable doesn't exist at C:\\ms-playwright\\chromium",
            BrowserOutcome.BROWSER_UNAVAILABLE,
        ),
        ("Error: BrowserType.launch: spawn UNKNOWN", BrowserOutcome.BROWSER_UNAVAILABLE),
        ("Failed to launch the browser process!", BrowserOutcome.BROWSER_UNAVAILABLE),
        (
            "The application has failed to start because its side-by-side configuration is incorrect",
            BrowserOutcome.BROWSER_UNAVAILABLE,
        ),
        # Crashes.
        ("Page.goto: Target page, context or browser has been closed", BrowserOutcome.BROWSER_CRASHED),
        ("Target crashed", BrowserOutcome.BROWSER_CRASHED),
        ("Page crashed", BrowserOutcome.BROWSER_CRASHED),
        ("Browser has been closed.", BrowserOutcome.BROWSER_CRASHED),
        # Timeouts.
        ("Page.goto: Timeout 20000ms exceeded.", BrowserOutcome.TIMEOUT),
        ("navigation timed out", BrowserOutcome.TIMEOUT),
        # The transport.
        (
            "Page.goto: net::ERR_CONNECTION_REFUSED at https://example.test/robots.txt",
            BrowserOutcome.NAVIGATION_ERROR,
        ),
        ("NS_ERROR_CONNECTION_REFUSED", BrowserOutcome.NAVIGATION_ERROR),
        # Unrecognised: the coarse answer, never a guess.
        ("something nobody has seen before", BrowserOutcome.NAVIGATION_ERROR),
    ],
)
def test_cf_27_each_failure_message_is_classified(message: str, outcome: BrowserOutcome) -> None:
    assert classify_browser_failure(message) is outcome


def test_cf_27_a_launch_that_timed_out_is_unavailable_not_a_timeout_at_the_origin() -> None:
    """Rule order: the specific rule outranks the word "timeout"."""
    assert (
        classify_browser_failure("BrowserType.launch: Timeout 180000ms exceeded")
        is BrowserOutcome.BROWSER_UNAVAILABLE
    )


def test_cf_27_a_finding_carries_the_adapter_and_both_versions() -> None:
    (finding, *_) = browser_findings(
        BrowserVisit(
            adapter="playwright",
            outcome=BrowserOutcome.OK,
            adapter_version="1.0.0",
            browser_version="131.0.6778.33",
            http_status=200,
            elapsed_ms=412.0,
        )
    )
    assert finding.code == "browser_ok"
    assert "playwright 131.0.6778.33 adapter 1.0.0" in finding.evidence
    assert "HTTP 200" in finding.evidence
    assert finding.severity is Severity.INFO


@pytest.mark.parametrize("outcome", list(BrowserOutcome))
def test_cf_27_every_outcome_produces_a_finding(outcome: BrowserOutcome) -> None:
    findings = browser_findings(BrowserVisit(adapter="playwright", outcome=outcome))
    assert findings[0].code == f"browser_{outcome.value}"
    assert findings[0].summary


@pytest.mark.parametrize("outcome", sorted(OURS))
def test_cf_27_outcomes_about_us_are_never_blamed_on_the_origin(outcome: BrowserOutcome) -> None:
    """A crash, a missing browser or an unapproved host: the origin said nothing."""
    (finding,) = browser_findings(BrowserVisit(adapter="camoufox", outcome=outcome, error="x"))
    assert finding.basis is EvidenceBasis.OUR_OWN_BEHAVIOUR
    assert finding.confidence is Confidence.CONFIRMED
    assert finding.remediation is not None


@pytest.mark.parametrize("outcome", list(BrowserOutcome))
def test_cf_27_no_remediation_proposes_another_client(outcome: BrowserOutcome) -> None:
    """The legacy advice after a crash was "try the other adapter". Not here."""
    for finding in browser_findings(BrowserVisit(adapter="playwright", outcome=outcome)):
        advice = (finding.remediation or "").lower()
        for forbidden in ("other adapter", "another adapter", "different browser", "switch adapter", "proxy"):
            assert forbidden not in advice


def test_cf_27_redirects_and_aborted_requests_are_reported() -> None:
    codes = [
        finding.code
        for finding in browser_findings(
            BrowserVisit(
                adapter="playwright", outcome=BrowserOutcome.OK, redirect_count=2, aborted_requests=7
            )
        )
    ]
    assert codes == ["browser_ok", "browser_redirects_checked", "browser_requests_aborted"]


def test_cf_27_long_errors_are_clipped() -> None:
    (finding,) = browser_findings(
        BrowserVisit(adapter="playwright", outcome=BrowserOutcome.BROWSER_CRASHED, error="x" * 1000)
    )
    assert len(finding.evidence) <= 200


# --------------------------------------------------------------------------- #
# CF-28: the operator allow-list


@pytest.mark.parametrize(
    "host", ["localhost", "LOCALHOST", "127.0.0.1", "127.8.9.10", "::1", "[::1]", "localhost."]
)
def test_cf_28_loopback_is_recognised_by_name(host: str) -> None:
    assert is_loopback_host(host)


@pytest.mark.parametrize(
    "host", ["127.0.0.1.example.test", "localhost.example.test", "10.0.0.1", "example.test"]
)
def test_cf_28_lookalikes_are_not_loopback(host: str) -> None:
    assert not is_loopback_host(host)


def test_cf_28_a_host_not_on_the_list_is_refused() -> None:
    allowed = normalise_allowed_hosts(["approved.example"])
    assert host_allowed("approved.example", None, allowed)
    assert host_allowed("APPROVED.example.", 443, allowed)
    assert not host_allowed("other.example", None, allowed)
    assert not host_allowed("sub.approved.example", None, allowed)


def test_cf_28_a_host_port_entry_allows_that_port_only() -> None:
    allowed = normalise_allowed_hosts(["approved.example:8443"])
    assert host_allowed("approved.example", 8443, allowed)
    assert not host_allowed("approved.example", 443, allowed)
    assert not host_allowed("approved.example", None, allowed)


def test_cf_28_no_list_means_any_host_and_an_empty_list_means_loopback_only() -> None:
    assert host_allowed("anything.example", None, None)
    assert not host_allowed("anything.example", None, frozenset())
    assert host_allowed("127.0.0.1", 8080, frozenset())


def test_cf_28_entries_are_normalised_and_blanks_dropped() -> None:
    assert normalise_allowed_hosts([" A.Example. ", "", "[::1]", "b.example:81"]) == frozenset(
        {"a.example", "::1", "b.example:81"}
    )


@pytest.mark.parametrize("entry", ["https://approved.example", "approved.example/robots.txt"])
def test_cf_28_a_url_is_refused_rather_than_widened_to_its_host(entry: str) -> None:
    with pytest.raises(ValueError, match="not a URL"):
        normalise_allowed_hosts([entry])
