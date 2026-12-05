"""JavaScript capability (CF-24) and JavaScript-only versus challenge (CF-25).

The two questions are kept apart on purpose. CF-24 is about our own browser,
read from a probe page this system serves itself; CF-25 is about an origin's
HTML answer at a robots.txt URL, where a challenge and an application shell
look alike and mean opposite things: a refusal, or a file that is not there.
"""

from __future__ import annotations

import time

import pytest

from robots_intel.domain.diagnostics.browser import BrowserOutcome
from robots_intel.domain.diagnostics.javascript import (
    NOTHING_TO_RENDER,
    CapabilityProbe,
    JsCategory,
    JsRequirement,
    ProbeVisit,
    analyse_capabilities,
    diagnose_javascript,
    js_signals,
)
from robots_intel.domain.diagnostics.observation import Observation, ResponseObservation
from robots_intel.domain.status import ChallengeClass, Confidence, EvidenceBasis, Severity

HEALTHY = {
    "js": True,
    "domReady": True,
    "promise": True,
    "fetch": True,
    "localStorage": True,
    "sessionStorage": True,
    "cookies": True,
}


def visit(probe: dict[str, object] | None = None, **fields: object) -> ProbeVisit:
    data = dict(HEALTHY) if probe is None else probe
    return ProbeVisit(
        page="/probe",
        outcome=fields.pop("outcome", BrowserOutcome.OK),  # type: ignore[arg-type]
        probe=CapabilityProbe.from_mapping(data),
        **fields,  # type: ignore[arg-type]
    )


# --------------------------------------------------------------------------- #
# CF-24: one category per probe page


def test_cf_24_a_healthy_probe_is_ok_and_says_nothing() -> None:
    report = analyse_capabilities(visit())
    assert report.category is JsCategory.OK
    assert report.findings == ()


def test_cf_24_script_that_never_ran_is_a_configuration_issue() -> None:
    report = analyse_capabilities(visit({}))
    assert report.category is JsCategory.BROWSER_CONFIGURATION_ISSUE
    assert [f.code for f in report.findings] == ["js_did_not_run"]
    assert report.findings[0].remediation is not None


@pytest.mark.parametrize(
    ("key", "code"),
    [
        ("localStorage", "js_localstorage_unavailable"),
        ("cookies", "js_cookies_unavailable"),
        ("sessionStorage", "js_sessionstorage_unavailable"),
    ],
)
def test_cf_24_storage_switched_off_is_a_configuration_issue(key: str, code: str) -> None:
    report = analyse_capabilities(visit({**HEALTHY, key: False}))
    assert report.category is JsCategory.BROWSER_CONFIGURATION_ISSUE
    assert code in [f.code for f in report.findings]


def test_cf_24_an_uncaught_exception_is_an_execution_issue() -> None:
    report = analyse_capabilities(
        visit(uncaught_errors=("ReferenceError: undefinedFunctionCall is not defined",))
    )
    assert report.category is JsCategory.JAVASCRIPT_EXECUTION_ISSUE
    assert "js_uncaught_exception" in [f.code for f in report.findings]


def test_cf_24_a_promise_that_never_resolved_is_an_execution_issue() -> None:
    report = analyse_capabilities(visit({**HEALTHY, "promise": False}))
    assert report.category is JsCategory.JAVASCRIPT_EXECUTION_ISSUE


def test_cf_24_a_failed_resource_is_a_network_resource_failure() -> None:
    report = analyse_capabilities(visit(failed_resources=("/missing.js (404)", "/missing.png (404)")))
    assert report.category is JsCategory.NETWORK_RESOURCE_FAILURE
    assert [f.code for f in report.findings].count("js_resource_failed") == 2


def test_cf_24_a_failed_same_origin_fetch_is_a_network_resource_failure() -> None:
    report = analyse_capabilities(
        visit({**HEALTHY, "fetch": False, "fetchError": "TypeError: Failed to fetch"})
    )
    assert report.category is JsCategory.NETWORK_RESOURCE_FAILURE
    assert "Failed to fetch" in report.findings[-1].evidence


def test_cf_24_a_console_error_alone_is_an_execution_issue() -> None:
    report = analyse_capabilities(visit(console_errors=("probe: deliberate console error",)))
    assert report.category is JsCategory.JAVASCRIPT_EXECUTION_ISSUE


def test_cf_24_configuration_outranks_execution_and_the_network() -> None:
    """Storage off is the cause; the script error it provokes is a symptom."""
    report = analyse_capabilities(
        visit({**HEALTHY, "localStorage": False}, uncaught_errors=("x",), failed_resources=("y",))
    )
    assert report.category is JsCategory.BROWSER_CONFIGURATION_ISSUE


def test_cf_24_a_challenge_on_the_probe_is_a_challenge_indicator() -> None:
    report = analyse_capabilities(
        visit(outcome=BrowserOutcome.CHALLENGE, challenge="cf-mitigated: challenge")
    )
    assert report.category is JsCategory.WEBSITE_CHALLENGE_INDICATOR


@pytest.mark.parametrize(
    ("outcome", "category"),
    [
        (BrowserOutcome.BROWSER_UNAVAILABLE, JsCategory.BROWSER_CONFIGURATION_ISSUE),
        (BrowserOutcome.BROWSER_CRASHED, JsCategory.UNKNOWN),
        (BrowserOutcome.TIMEOUT, JsCategory.UNKNOWN),
    ],
)
def test_cf_24_a_probe_that_could_not_run_is_classified_by_why(
    outcome: BrowserOutcome, category: JsCategory
) -> None:
    report = analyse_capabilities(visit(outcome=outcome, error="boom"))
    assert report.category is category
    assert report.findings[0].code == "js_probe_could_not_run"


def test_cf_24_findings_are_about_our_own_browser() -> None:
    report = analyse_capabilities(visit({**HEALTHY, "cookies": False}, uncaught_errors=("x",)))
    assert {f.basis for f in report.findings} == {EvidenceBasis.OUR_OWN_BEHAVIOUR}
    assert {f.confidence for f in report.findings} == {Confidence.CONFIRMED}


def test_cf_24_a_record_with_non_boolean_values_reads_as_unrecorded() -> None:
    probe = CapabilityProbe.from_mapping({"js": "yes", "promise": "true", "fetch": 1})
    assert probe is not None
    assert probe.js_ran is False
    assert probe.promise is None
    assert probe.fetch is None
    assert CapabilityProbe.from_mapping(None) is None


def test_cf_24_errors_listed_are_bounded() -> None:
    report = analyse_capabilities(visit(console_errors=tuple(f"e{i}" for i in range(50))))
    assert [f.code for f in report.findings].count("js_console_error") == 5


# --------------------------------------------------------------------------- #
# CF-25: a JavaScript-only page is not a challenge, and a challenge is not one

JUST_A_MOMENT = (
    "<!DOCTYPE html><html><head><title>Just a moment...</title></head>"
    "<body><div class='cf-wrapper'>Checking your browser before accessing the site."
    "<script>window._cf_chl_opt={cFPWv:'g'}</script></div></body></html>"
)
REACT_SHELL = (
    "<!doctype html><html><head><title>Shop</title>"
    "<script defer src='/static/js/main.4f2a.js'></script></head>"
    "<body><noscript>You need to enable JavaScript to run this app.</noscript>"
    "<div id='root'></div></body></html>"
)
NEXT_SHELL = (
    "<!DOCTYPE html><html><head></head><body><div id='__next'></div>"
    "<script id='__NEXT_DATA__' type='application/json'>{}</script>"
    "<script src='/_next/static/chunks/main.js'></script></body></html>"
)
SERVER_RENDERED = (
    "<!DOCTYPE html><html><head><title>Not found</title></head><body data-reactroot>"
    + "<p>"
    + ("This page could not be found, but here is a lot of server-rendered text. " * 20)
    + "</p></body></html>"
)
ROBOTS = "User-agent: *\nDisallow: /private\nSitemap: https://example.test/sitemap.xml\n"


def observed(body: str, *, status: int = 200, headers: tuple[tuple[str, str], ...] = ()) -> Observation:
    return Observation(
        url="https://example.test/robots.txt",
        http=ResponseObservation(source="http", status=status, headers=headers, body=body.lower()),
    )


def test_cf_25_an_application_shell_is_javascript_only_and_not_a_challenge() -> None:
    diagnosis = diagnose_javascript(observed(REACT_SHELL))
    assert diagnosis.challenge is ChallengeClass.NONE
    assert diagnosis.requirement is JsRequirement.LIKELY
    assert diagnosis.is_application_shell
    assert [f.code for f in diagnosis.findings] == ["robots_txt_answered_by_a_javascript_application"]


def test_cf_25_a_next_js_shell_is_javascript_only() -> None:
    diagnosis = diagnose_javascript(observed(NEXT_SHELL))
    assert diagnosis.is_application_shell
    assert "Next.js" in js_signals(NEXT_SHELL).frameworks


def test_cf_25_a_challenge_page_is_a_challenge_even_though_it_is_scripted() -> None:
    """The distinction the capability exists for. Both are little text and a script."""
    diagnosis = diagnose_javascript(observed(JUST_A_MOMENT, status=403))
    assert diagnosis.challenge is not ChallengeClass.NONE
    assert not diagnosis.is_application_shell
    assert [f.code for f in diagnosis.findings] == ["script_page_is_a_challenge"]


def test_cf_25_a_confirmed_challenge_on_a_200_is_still_a_challenge() -> None:
    diagnosis = diagnose_javascript(observed(REACT_SHELL, headers=(("cf-mitigated", "challenge"),)))
    assert diagnosis.challenge is not ChallengeClass.NONE
    assert diagnosis.findings[0].confidence is Confidence.CONFIRMED
    assert not diagnosis.is_application_shell


def test_cf_25_a_plain_robots_txt_is_not_html_at_all() -> None:
    diagnosis = diagnose_javascript(observed(ROBOTS))
    assert diagnosis.requirement is JsRequirement.NOT_HTML
    assert diagnosis.findings == ()


def test_cf_25_server_rendered_html_with_framework_markers_is_only_possible() -> None:
    diagnosis = diagnose_javascript(observed(SERVER_RENDERED))
    assert diagnosis.requirement is JsRequirement.POSSIBLE
    assert diagnosis.findings[0].severity is Severity.INFO


def test_cf_25_the_advice_is_never_to_render_the_page() -> None:
    """The legacy module said "render it in a browser for extraction". Not here.

    Whatever a renderer would produce from an application shell is site
    content, which this system may not read, and it is never a robots.txt.
    """
    finding = diagnose_javascript(observed(REACT_SHELL)).findings[0]
    assert finding.remediation == NOTHING_TO_RENDER
    assert "extraction" not in NOTHING_TO_RENDER
    assert "nothing to render" in NOTHING_TO_RENDER.lower()


def test_cf_25_a_challenge_in_either_response_wins() -> None:
    observation = Observation(
        url="https://example.test/robots.txt",
        http=ResponseObservation(source="http", status=200, body=REACT_SHELL.lower()),
        browser=ResponseObservation(source="browser", status=403, body=JUST_A_MOMENT.lower()),
    )
    diagnosis = diagnose_javascript(observation)
    assert diagnosis.challenge is not ChallengeClass.NONE
    assert len(diagnosis.findings) == 2


def test_cf_25_the_strongest_requirement_wins_across_responses() -> None:
    observation = Observation(
        url="https://example.test/robots.txt",
        http=ResponseObservation(source="http", status=200, body=ROBOTS.lower()),
        browser=ResponseObservation(source="browser", status=200, body=REACT_SHELL.lower()),
    )
    assert diagnose_javascript(observation).requirement is JsRequirement.LIKELY


def test_an_observation_with_only_an_error_has_nothing_to_read() -> None:
    diagnosis = diagnose_javascript(
        Observation(url="https://example.test/robots.txt", reported_error="reset")
    )
    assert diagnosis.requirement is JsRequirement.NOT_HTML


def test_the_markup_scan_is_bounded_on_pathological_input() -> None:
    """Unclosed script tags are the worst case for the markup pattern."""
    body = "<html><script>" * 20_000
    started = time.perf_counter()
    js_signals(body)
    assert time.perf_counter() - started < 2.0
