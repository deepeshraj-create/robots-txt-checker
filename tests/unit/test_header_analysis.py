"""Header hygiene on both sides of an attempt — CF-16.

The request half is a self-check, so most of this file is about our own
configuration. Two properties get their own tests because they are the ones a
future edit could quietly break: a cookie *value* never reaches a finding
(CF-40), and this module never reports who is in front of the origin, which is
``providers.py``'s answer and would otherwise be made twice.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from robots_intel.domain.diagnostics.http_headers import (
    header_findings,
    parse_retry_after,
    request_findings,
    response_findings,
)
from robots_intel.domain.diagnostics.observation import (
    Observation,
    RequestObservation,
    ResponseObservation,
    validate_observation,
)
from robots_intel.domain.errors import ObservationRejectedError
from robots_intel.domain.status import EvidenceBasis, Severity

NOW = datetime(2026, 10, 21, 7, 28, 0, tzinfo=UTC)
URL = "https://example.test/robots.txt"
HONEST_UA = "RobotsIntel/1.0 (+https://example.org/robots-intel)"

CLEAN_REQUEST = (
    ("user-agent", HONEST_UA),
    ("accept", "text/plain, */*;q=0.1"),
    ("host", "example.test"),
)


def request(*headers: tuple[str, str], method: str = "GET") -> RequestObservation:
    return RequestObservation(source="http", headers=headers, method=method)


def codes(findings: tuple[object, ...]) -> set[str]:
    return {finding.code for finding in findings}  # type: ignore[attr-defined]


def test_a_correctly_configured_request_produces_no_findings() -> None:
    """An empty tuple is the good news.

    The legacy module emitted a finding for every header it checked, fine or
    not — "User-Agent is set.", "Not required for crawlers; noted for
    completeness." — so a reader had to sort four notes from the one error.
    """
    assert request_findings(request(*CLEAN_REQUEST), url=URL) == ()


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        pytest.param((("accept", "*/*"),), "request_user_agent_missing", id="absent"),
        pytest.param((("user-agent", "   "), ("accept", "*/*")), "request_user_agent_empty", id="empty"),
        pytest.param(
            (("user-agent", "python-requests/2.32.3"), ("accept", "*/*")),
            "request_user_agent_is_a_library_default",
            id="library default",
        ),
        pytest.param(
            (("user-agent", "RobotsIntel/1.0"), ("accept", "*/*")),
            "request_user_agent_has_no_contact",
            id="named but unreachable",
        ),
    ],
)
def test_an_anonymous_user_agent_is_reported(headers: tuple[tuple[str, str], ...], expected: str) -> None:
    assert codes(request_findings(request(*headers), url=URL)) == {expected}


def test_a_browser_user_agent_is_an_error_because_the_validator_should_have_refused_it() -> None:
    """``config.py`` will not start on a browser-like User-Agent (ADR 0003).

    So a browser string observed here did not come through configuration, and
    the finding says the deployment is not the one that was reviewed rather
    than offering a tidier string.
    """
    chrome = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )
    findings = request_findings(request(("user-agent", chrome), ("accept", "*/*")), url=URL)
    assert codes(findings) == {"request_user_agent_imitates_a_browser"}
    assert findings[0].severity is Severity.ERROR
    remediation = findings[0].remediation or ""
    assert "Do not keep the browser string" in remediation, "it must not read as an acceptable option"


def test_identity_and_anonymity_are_separate_findings() -> None:
    """ "RobotsIntel/1.0" names us; it does not let anyone reach us.

    Both halves are needed and only the second is missing here, so the finding
    is the contact one and not the library-default one.
    """
    findings = request_findings(request(("user-agent", "RobotsIntel/1.0"), ("accept", "*/*")), url=URL)
    assert codes(findings) == {"request_user_agent_has_no_contact"}
    assert findings[0].severity is Severity.WARNING


def test_a_host_header_naming_another_origin_is_an_error() -> None:
    """Virtual hosting routes on Host, so the answer came from somewhere else."""
    findings = request_findings(
        request(("user-agent", HONEST_UA), ("accept", "*/*"), ("host", "other.test")),
        url=URL,
    )
    assert codes(findings) == {"request_host_mismatch"}
    assert "other.test" in findings[0].evidence
    assert findings[0].severity is Severity.ERROR


def test_a_host_header_matching_the_url_including_a_port_is_accepted() -> None:
    clean = request(("user-agent", HONEST_UA), ("accept", "*/*"), ("host", "example.test:8443"))
    assert request_findings(clean, url="https://example.test:8443/robots.txt") == ()


def test_a_referer_or_origin_is_reported_because_nothing_linked_us_here() -> None:
    findings = request_findings(
        request(
            ("user-agent", HONEST_UA),
            ("accept", "*/*"),
            ("referer", "https://example.test/"),
            ("origin", "https://example.test"),
        ),
        url=URL,
    )
    assert codes(findings) == {"request_referer_sent", "request_origin_sent"}


def test_a_cookie_is_counted_and_never_quoted() -> None:
    """CF-40, on the request side. The count is evidence; the value is a credential.

    ``session`` and ``tracker`` are both named in the header and neither name
    nor value may appear in the finding — only how many there were.
    """
    findings = request_findings(
        request(
            ("user-agent", HONEST_UA),
            ("accept", "*/*"),
            ("cookie", "session=[redacted]; tracker=[redacted]"),
        ),
        url=URL,
    )
    assert codes(findings) == {"request_cookie_sent"}
    evidence = findings[0].evidence
    assert "2 cookie(s)" in evidence
    assert "session" not in evidence
    assert "redacted" not in evidence
    assert "cookie replay" in (findings[0].remediation or "")


def test_a_control_character_in_a_header_is_an_error() -> None:
    findings = request_findings(
        request(("user-agent", HONEST_UA), ("accept", "*/*"), ("x-run", "abc\r\nx-injected: 1")),
        url=URL,
    )
    assert codes(findings) == {"request_header_has_control_characters"}
    assert "x-injected" not in findings[0].evidence, "a split attempt must not be echoed"


def test_a_tab_is_not_a_control_character() -> None:
    """Tab is legal whitespace in a header value; CR and LF are the split ones."""
    assert request_findings(request(*CLEAN_REQUEST, ("x-run", "a\tb")), url=URL) == ()


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "OPTIONS", "TRACE"])
def test_only_a_read_method_is_acceptable(method: str) -> None:
    findings = request_findings(request(*CLEAN_REQUEST, method=method), url=URL)
    assert codes(findings) == {"request_method_not_a_read"}


@pytest.mark.parametrize("method", ["GET", "HEAD", "get", " head "])
def test_get_and_head_are_both_reads(method: str) -> None:
    assert request_findings(request(*CLEAN_REQUEST, method=method), url=URL) == ()


def test_a_missing_accept_is_reported_because_its_absence_changes_answers() -> None:
    findings = request_findings(request(("user-agent", HONEST_UA)), url=URL)
    assert codes(findings) == {"request_accept_missing"}


def test_an_unparseable_url_does_not_stop_the_self_check() -> None:
    """A diagnosis runs on a failure and must not fail itself.

    With no target host the Host comparison cannot be made, so it is skipped —
    and every check that does not need the URL still runs.
    """
    findings = request_findings(request(("host", "other.test")), url="http://")
    assert "request_user_agent_missing" in codes(findings)
    assert "request_host_mismatch" not in codes(findings)


def response(**kwargs: object) -> ResponseObservation:
    return ResponseObservation(source="http", **kwargs)  # type: ignore[arg-type]


def test_a_retry_after_is_reported_with_the_seconds_it_resolved_to() -> None:
    findings = response_findings(
        response(
            status=429,
            headers=(("retry-after", "Wed, 21 Oct 2026 07:33:00 GMT"), ("content-type", "text/plain")),
        ),
        url=URL,
        now=NOW,
    )
    assert codes(findings) == {"response_retry_after_honoured"}
    assert "300 s" in findings[0].evidence
    assert findings[0].severity is Severity.INFO


def test_a_malformed_retry_after_says_which_wait_applies_instead() -> None:
    findings = response_findings(
        response(status=503, headers=(("retry-after", "soon"), ("content-type", "text/plain"))),
        url=URL,
        now=NOW,
    )
    assert codes(findings) == {"response_retry_after_malformed"}
    assert "configured interval" in (findings[0].remediation or "")


def test_an_unreasonable_retry_after_is_honest_about_the_bound() -> None:
    """A week is the origin saying 'not today'.

    The limiter's bound is shorter than a week, so the finding has to say that
    the wait actually held will be the bound and not what was asked — and the
    advice is to stop, not to wait the bound and try again.
    """
    findings = response_findings(
        response(status=503, headers=(("retry-after", "604800"), ("content-type", "text/plain"))),
        url=URL,
        now=NOW,
    )
    assert codes(findings) == {"response_retry_after_unreasonable"}
    assert "Do not retry this origin in this run" in (findings[0].remediation or "")


def test_html_served_for_robots_txt_is_never_read_as_no_robots_txt() -> None:
    """The dangerous misreading: an HTML error page as an absent policy.

    An absent robots.txt allows everything (RFC 9309 section 2.3.1.3), so
    treating a challenge page as "no robots.txt" converts a refusal into
    permission. The remediation says so in those words.
    """
    findings = response_findings(
        response(status=200, headers=(("content-type", "text/html; charset=utf-8"),)),
        url=URL,
        now=NOW,
    )
    assert codes(findings) == {"response_html_served_for_robots_txt"}
    assert "not permission" in (findings[0].remediation or "")


def test_html_for_a_url_that_is_not_robots_txt_is_not_that_finding() -> None:
    """The check is about the one document this system reads."""
    findings = response_findings(
        response(status=200, headers=(("content-type", "text/html"),)),
        url="https://example.test/index.html",
        now=NOW,
    )
    assert codes(findings) == set()


@pytest.mark.parametrize("status", [204, 304, 301, 302, 307])
def test_an_answer_that_carries_no_body_is_not_asked_for_a_content_type(status: int) -> None:
    assert response_findings(response(status=status), url=URL, now=NOW) == ()


def test_a_body_with_no_content_type_is_reported() -> None:
    findings = response_findings(response(status=200), url=URL, now=NOW)
    assert codes(findings) == {"response_content_type_missing"}


@pytest.mark.parametrize("value", ["abc", "-1", "12.5", "0x20", " "])
def test_a_malformed_content_length_is_a_framing_problem(value: str) -> None:
    findings = response_findings(
        response(status=200, headers=(("content-type", "text/plain"), ("content-length", value))),
        url=URL,
        now=NOW,
    )
    assert codes(findings) == {"response_content_length_malformed"}


def test_a_body_shorter_than_declared_is_reported_as_truncated() -> None:
    """A truncated robots.txt parses into a policy the origin never published."""
    findings = response_findings(
        response(
            status=200,
            headers=(("content-type", "text/plain"), ("content-length", "4096")),
            body_bytes=1200,
        ),
        url=URL,
        now=NOW,
    )
    assert codes(findings) == {"response_body_shorter_than_declared"}
    assert "do not parse a partial file" in (findings[0].remediation or "")


def test_a_body_matching_its_declared_length_is_not_reported() -> None:
    assert (
        response_findings(
            response(
                status=200,
                headers=(("content-type", "text/plain"), ("content-length", "1200")),
                body_bytes=1200,
            ),
            url=URL,
            now=NOW,
        )
        == ()
    )


def test_proxy_headers_are_reported_before_the_origin_is_blamed() -> None:
    findings = response_findings(
        response(
            status=403,
            headers=(("content-type", "text/plain"), ("via", "1.1 squid"), ("x-cache", "MISS")),
        ),
        url=URL,
        now=NOW,
    )
    assert codes(findings) == {"response_via_an_intermediate_proxy"}
    assert "via, x-cache" in findings[0].evidence
    assert "ask whoever runs it" in (findings[0].remediation or "")


def test_x_forwarded_for_is_not_treated_as_a_proxy_signal() -> None:
    """A departure from the legacy list.

    Plenty of origins echo ``x-forwarded-for`` from their own load balancer, so
    on a *response* it says nothing about the path between us and them.
    """
    findings = response_findings(
        response(status=200, headers=(("content-type", "text/plain"), ("x-forwarded-for", "203.0.113.7"))),
        url=URL,
        now=NOW,
    )
    assert codes(findings) == set()


def test_this_module_never_reports_who_is_in_front_of_the_origin() -> None:
    """The departure that matters most, because it is about duplication.

    The legacy ``headers.js`` reported ``server``, ``cf-ray`` and
    ``cf-mitigated`` alongside ``detector.js`` and the challenge classifier:
    three modules, three findings, one header. Provider identity is
    ``providers.py``'s answer at ``providers.py``'s confidence, and a reader
    correlating findings must not see it asserted twice.
    """
    findings = response_findings(
        response(
            status=403,
            headers=(
                ("content-type", "text/plain"),
                ("server", "cloudflare"),
                ("cf-ray", "8b2f1a0c5e3d4f21-LHR"),
                ("cf-mitigated", "challenge"),
            ),
        ),
        url=URL,
        now=NOW,
    )
    assert codes(findings) == set(), "header hygiene must not restate a provider or challenge verdict"


def test_the_entry_point_runs_the_request_check_once_and_the_response_check_per_side() -> None:
    """One request produced both answers, so its findings must not be doubled."""
    observation = Observation(
        url=URL,
        request=request(("user-agent", "curl/8.9.1")),
        http=response(status=503, headers=(("retry-after", "30"), ("content-type", "text/plain"))),
        browser=response(status=503, headers=(("retry-after", "30"), ("content-type", "text/plain"))),
    )
    findings = header_findings(observation, now=NOW)
    by_code = [finding.code for finding in findings]
    assert by_code.count("request_user_agent_is_a_library_default") == 1
    assert by_code.count("request_accept_missing") == 1
    assert by_code.count("response_retry_after_honoured") == 2


def test_an_observation_with_no_request_recorded_reports_nothing_about_the_request() -> None:
    """Not recorded and "we sent nothing" are different, and only one is a finding."""
    observation = Observation(url=URL, http=response(status=200, headers=(("content-type", "text/plain"),)))
    assert header_findings(observation, now=NOW) == ()


def test_a_cookie_value_in_a_request_header_is_refused_rather_than_stripped() -> None:
    """CF-40 again, and the reason it is an exception rather than a repair.

    A value that reached a diagnosis means redaction upstream failed. A silent
    strip here would hide that, and the next value would reach a stored
    finding.
    """
    observation = Observation(
        url=URL,
        request=request(("cookie", "session=a-real-value")),
        http=response(status=200, headers=(("content-type", "text/plain"),)),
    )
    with pytest.raises(ObservationRejectedError, match="still carries a cookie value"):
        validate_observation(observation)


def test_a_redacted_request_cookie_is_accepted() -> None:
    observation = Observation(
        url=URL,
        request=request(("cookie", "session=[redacted]")),
        http=response(status=200, headers=(("content-type", "text/plain"),)),
    )
    validate_observation(observation)


def test_every_request_finding_is_about_us_and_not_about_them() -> None:
    """The basis is the claim: ``OUR_OWN_BEHAVIOUR`` on every request finding.

    Running the whole set at once rather than checking one, because the point
    is a property of the half and not of any single check.
    """
    broken = request(
        ("user-agent", ""),
        ("host", "other.test"),
        ("referer", "https://elsewhere.test/"),
        ("cookie", "a=[redacted]"),
        ("x-run", "a\nb"),
        method="POST",
    )
    findings = request_findings(broken, url=URL)
    assert len(findings) >= 5
    assert {finding.basis for finding in findings} == {EvidenceBasis.OUR_OWN_BEHAVIOUR}


def test_the_retry_after_finding_and_the_parser_agree() -> None:
    """The finding quotes the number the limiter will act on, not a second parse."""
    header = "Wed, 21 Oct 2026 07:30:30 GMT"
    seconds = parse_retry_after(header, now=NOW)
    findings = response_findings(
        response(status=429, headers=(("retry-after", header), ("content-type", "text/plain"))),
        url=URL,
        now=NOW,
    )
    assert seconds is not None
    assert f"{seconds:.0f} s" in findings[0].evidence
