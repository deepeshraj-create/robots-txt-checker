"""The confirmation discipline, and the taxonomy it guards.

CF-01 is the test this file exists for: ``server: cloudflare`` plus a 403 plus
challenge-looking HTML yields at most an *indicator*, never ``CONFIRMED``. Only
``cf-mitigated: challenge`` confirms.

CF-02: the taxonomy — managed challenge, JS challenge, Turnstile, interactive
CAPTCHA, block page, rate-limit page — each classified from its own fixture.

CF-03: Cloudflare error-code pages, with the code extracted and its meaning
reported: 1020 (firewall block) and 1009 (geographic restriction) named by the
audit, plus 1010, 1012 and 1015.
"""

from __future__ import annotations

import pytest

from robots_intel.domain.diagnostics.challenges import (
    CLOUDFLARE_ERROR_CODES,
    CONFIRMING_HEADER,
    GATE_TEXT_LIMIT,
    GEO_MARKERS,
    NO_LOCATION_WORKAROUND,
    ORDINARY_RESTRICTION,
    STOP_AND_ASK,
    classify_challenge,
    gate_page_reason,
)
from robots_intel.domain.diagnostics.observation import (
    Observation,
    RedirectHop,
    ResponseObservation,
)
from robots_intel.domain.status import ChallengeClass, Confidence, EvidenceBasis

JUST_A_MOMENT = (
    "<!DOCTYPE html><html><head><title>Just a moment...</title></head>"
    "<body><div class='cf-wrapper'>Checking your browser before accessing the site."
    "<script>window._cf_chl_opt={cFPWv:'g'}</script></div></body></html>"
)
MANAGED = (
    "<!DOCTYPE html><html><body>"
    "<script src='/cdn-cgi/challenge-platform/h/g/orchestrate/managed/v1'></script>"
    "</body></html>"
)
TURNSTILE = (
    "<!DOCTYPE html><html><head><title>Verify you are human</title></head>"
    "<body><div class='cf-turnstile' data-sitekey='0x4'></div></body></html>"
)
CAPTCHA = (
    "<!DOCTYPE html><html><head><title>Security check</title></head>"
    "<body><div class='g-recaptcha' data-sitekey='6Le'></div></body></html>"
)
BLOCKED_1020 = (
    "<!DOCTYPE html><html><head><title>Attention Required! | Cloudflare</title></head>"
    "<body><h1>Sorry, you have been blocked</h1>"
    "<span class='cf-error-code'>1020</span></body></html>"
)
GEO_1009 = (
    "<!DOCTYPE html><html><body><h2>Error code: 1009</h2>"
    "<p>The owner of this website has banned the country or region your IP address is in.</p>"
    "</body></html>"
)
RATE_1015 = "<html><body><h2>Error code: 1015</h2><p>You are being rate limited</p></body></html>"
ORDINARY_FORM = (
    "<!DOCTYPE html><html><head><title>Contact us</title></head><body>"
    "<h1>Get in touch</h1><p>"
    + ("We answer every message within two working days, and we read each one carefully. " * 8)
    + "</p><form><input name='email'><div class='g-recaptcha'></div></form></body></html>"
)
PLAIN_ROBOTS = "User-agent: *\nDisallow: /admin\n"


def response(
    *,
    status: int | None = 200,
    headers: tuple[tuple[str, str], ...] = (),
    body: str = "",
    source: str = "http",
    redirects: tuple[str, ...] = (),
) -> ResponseObservation:
    return ResponseObservation(
        source=source,
        status=status,
        headers=headers,
        body=body.lower(),
        redirect_hops=tuple(RedirectHop(status=302, location=target) for target in redirects),
    )


def observe(**kwargs: object) -> Observation:
    return Observation(url="https://example.test/robots.txt", http=response(**kwargs))  # type: ignore[arg-type]


CLOUDFLARE = (("server", "cloudflare"), ("cf-ray", "8b2f1a0c5e3d4f21-LHR"))
CONFIRMS = ((CONFIRMING_HEADER, "challenge"),)
CONFIRMED_CF = (*CLOUDFLARE, *CONFIRMS)


# --------------------------------------------------------------------------- #
# CF-01 — the only confirming signal
# --------------------------------------------------------------------------- #


def test_cloudflare_headers_and_a_403_and_challenge_html_do_not_confirm() -> None:
    """CF-01, exactly as the audit words it.

    Everything a challenge usually brings with it, minus the one header that
    says so. The honest answer is an indicator.
    """
    result = classify_challenge(observe(status=403, headers=CLOUDFLARE, body=JUST_A_MOMENT))

    assert result.confidence is not Confidence.CONFIRMED
    assert result.is_confirmed is False
    assert result.confirming_header is None
    assert result.challenge_class is ChallengeClass.JS_CHALLENGE
    assert result.confidence is Confidence.POSSIBLE


def test_the_confirming_header_confirms() -> None:
    result = classify_challenge(observe(status=403, headers=CONFIRMED_CF))

    assert result.confidence is Confidence.CONFIRMED
    assert result.is_confirmed is True
    assert result.confirming_header == f"{CONFIRMING_HEADER}: challenge"


def test_the_confirming_header_is_read_from_a_list_of_tokens() -> None:
    """``cf-mitigated`` may carry several comma-separated values; any
    ``challenge`` among them confirms. Ported from ``detector.js``."""
    result = classify_challenge(observe(status=403, headers=((CONFIRMING_HEADER, "foo, challenge"),)))
    assert result.is_confirmed is True


def test_the_header_with_another_value_does_not_confirm() -> None:
    """Cloudflare acted on the request; nothing says it served a challenge."""
    result = classify_challenge(
        observe(status=403, headers=(*CLOUDFLARE, (CONFIRMING_HEADER, "transformed")))
    )
    assert result.is_confirmed is False


def test_a_bare_403_is_an_ordinary_restriction_and_says_so() -> None:
    """The difference that matters operationally: a 403 with no interstitial
    has a different remedy from a challenge, and calling it a challenge sends a
    caller looking for a way through something that was never there."""
    result = classify_challenge(observe(status=403, headers=(("server", "nginx"),)))

    assert result.challenge_class is ChallengeClass.NONE
    assert result.confidence is Confidence.UNKNOWN
    assert len(result.findings) == 1
    finding = result.findings[0]
    assert finding.code == "refusal_without_a_challenge"
    assert "ordinary access restriction" in finding.summary
    assert finding.remediation is not None
    assert "not a challenge" in finding.remediation


def test_a_confirmed_challenge_with_a_silent_body_is_unspecified_not_guessed() -> None:
    result = classify_challenge(observe(status=403, headers=CONFIRMS))

    assert result.challenge_class is ChallengeClass.UNSPECIFIED
    assert result.is_confirmed is True


# --------------------------------------------------------------------------- #
# CF-02 — the taxonomy, one fixture each
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (MANAGED, ChallengeClass.MANAGED_CHALLENGE),
        (TURNSTILE, ChallengeClass.TURNSTILE),
        (CAPTCHA, ChallengeClass.INTERACTIVE_CAPTCHA),
        (JUST_A_MOMENT, ChallengeClass.JS_CHALLENGE),
    ],
)
def test_a_confirmed_challenge_is_narrowed_by_its_body(body: str, expected: ChallengeClass) -> None:
    """CF-02. The kind comes from the body; the confirmation comes from the
    header. Two different questions, two different sources."""
    result = classify_challenge(observe(status=403, headers=CONFIRMED_CF, body=body))

    assert result.challenge_class is expected
    assert result.confidence is Confidence.CONFIRMED


def test_a_block_page_is_a_block_page_not_a_challenge() -> None:
    """CF-02. A block page is a refusal to serve, not an invitation to prove
    anything, and the two need different answers."""
    result = classify_challenge(observe(status=403, headers=CLOUDFLARE, body=BLOCKED_1020))

    assert result.challenge_class is ChallengeClass.BLOCK_PAGE
    assert result.confidence is Confidence.INDICATED
    assert result.is_confirmed is False


def test_a_rate_limit_page_is_classified_from_the_status() -> None:
    result = classify_challenge(observe(status=429, headers=(*CLOUDFLARE, ("retry-after", "30"))))

    assert result.challenge_class is ChallengeClass.RATE_LIMIT_PAGE
    assert result.confidence is Confidence.INDICATED
    assert "retry-after: 30" in result.findings[0].evidence
    assert result.findings[0].remediation is not None
    assert "Do not raise concurrency" in result.findings[0].remediation


def test_every_challenge_class_is_reachable_from_some_fixture() -> None:
    """A class nothing can produce is a class that means nothing."""
    cases = [
        observe(status=403, headers=CONFIRMED_CF, body=MANAGED),
        observe(status=403, headers=CONFIRMED_CF, body=JUST_A_MOMENT),
        observe(status=403, headers=CONFIRMED_CF, body=TURNSTILE),
        observe(status=403, headers=CONFIRMED_CF, body=CAPTCHA),
        observe(status=403, headers=CLOUDFLARE, body=BLOCKED_1020),
        observe(status=429, headers=CLOUDFLARE, body=RATE_1015),
        observe(status=403, headers=CONFIRMS),
        observe(status=200, body=PLAIN_ROBOTS),
    ]
    produced = {classify_challenge(case).challenge_class for case in cases}

    assert produced == set(ChallengeClass)


# --------------------------------------------------------------------------- #
# CF-03 — provider error codes
# --------------------------------------------------------------------------- #


def test_the_firewall_block_code_is_extracted_with_its_meaning() -> None:
    """CF-03, the 1020 case the audit names."""
    result = classify_challenge(observe(status=403, headers=CLOUDFLARE, body=BLOCKED_1020))

    assert result.error_code == "1020"
    assert any("firewall rule" in finding.summary for finding in result.findings)


def test_the_geographic_restriction_code_is_extracted_with_its_meaning() -> None:
    """CF-03, the 1009 case."""
    result = classify_challenge(observe(status=403, headers=CLOUDFLARE, body=GEO_1009))

    assert result.error_code == "1009"
    assert result.challenge_class is ChallengeClass.BLOCK_PAGE
    assert any("country or region" in finding.summary for finding in result.findings)


def test_a_geographic_restriction_is_never_answered_with_a_proxy() -> None:
    """The remediation is the point. A location restriction has an obvious
    technical workaround, and proposing it would be circumvention."""
    result = classify_challenge(observe(status=403, headers=CLOUDFLARE, body=GEO_1009))

    remediations = " ".join(f.remediation or "" for f in result.findings)
    assert "Do not use a VPN, a proxy" in remediations


def test_the_rate_limit_code_classifies_as_a_rate_limit_page() -> None:
    result = classify_challenge(observe(status=429, headers=CLOUDFLARE, body=RATE_1015))

    assert result.error_code == "1015"
    assert result.challenge_class is ChallengeClass.RATE_LIMIT_PAGE


@pytest.mark.parametrize("code", sorted(CLOUDFLARE_ERROR_CODES))
def test_every_catalogued_error_code_is_recognised(code: str) -> None:
    """CF-03 over the whole catalogue. Each code carries a meaning, and a
    meaning nobody can produce is a meaning nobody checked."""
    body = f"<html><body><h2>error code: {code}</h2></body></html>"
    result = classify_challenge(observe(status=403, headers=CLOUDFLARE, body=body))

    assert result.error_code == code
    expected_class, meaning, remediation = CLOUDFLARE_ERROR_CODES[code]
    assert result.challenge_class is expected_class
    assert any(meaning in finding.summary for finding in result.findings)
    assert any(finding.remediation == remediation for finding in result.findings)


@pytest.mark.parametrize("code", sorted(CLOUDFLARE_ERROR_CODES))
def test_no_catalogued_code_is_answered_with_a_workaround(code: str) -> None:
    """Two of these have an obvious technical answer that is exactly what this
    system must not propose: 1009 is answered with a proxy and 1010 with a
    different client identity. The remediation travels with the code so that
    stays true as the table grows."""
    _, _, remediation = CLOUDFLARE_ERROR_CODES[code]
    lowered = remediation.lower()

    assert "do not" in lowered
    for forbidden in ("use a vpn", "rotate", "spoof", "solve the captcha"):
        assert f"{forbidden} to" not in lowered.replace("do not use a vpn", "")


def test_an_uncatalogued_error_code_is_not_given_an_invented_meaning() -> None:
    """Guessing at the rest of Cloudflare's range would put made-up sentences
    into reports. An unknown code falls through to the ordinary branches."""
    body = "<html><body><h2>error code: 1016</h2><p>origin dns error</p></body></html>"
    result = classify_challenge(observe(status=403, headers=CLOUDFLARE, body=body))

    assert result.challenge_class is ChallengeClass.NONE
    assert all("1016" not in (finding.summary or "") for finding in result.findings)


# --------------------------------------------------------------------------- #
# A widget that is a form, and a widget that is a gate
# --------------------------------------------------------------------------- #


def test_a_captcha_inside_a_real_page_is_probably_a_form() -> None:
    """Calling a contact form a challenge would stop a crawl nothing blocked."""
    result = classify_challenge(observe(status=200, body=ORDINARY_FORM))

    assert result.challenge_class is ChallengeClass.NONE
    assert result.findings[0].code == "widget_on_an_ordinary_page"


def test_a_widget_that_is_the_whole_page_is_a_gate_even_with_status_200() -> None:
    """Some verification services answer 200. The page having nothing else to
    read is what distinguishes a gate from a form."""
    result = classify_challenge(observe(status=200, body=TURNSTILE))

    assert result.challenge_class is ChallengeClass.TURNSTILE
    assert result.confidence is Confidence.POSSIBLE
    assert result.findings[0].code == "widget_is_the_page"


def test_a_verification_title_is_enough_to_call_a_page_a_gate() -> None:
    assert gate_page_reason("<title>Verify you are human</title>" + "x" * 5000) == ("a verification title")


def test_a_long_page_with_no_verification_title_is_not_a_gate() -> None:
    assert gate_page_reason("<p>" + "word " * 400 + "</p>") is None


def test_the_gate_threshold_counts_readable_text_not_markup() -> None:
    """Scripts and styles are stripped first: a page of nothing but a widget's
    JavaScript is a gate, however many bytes the script is."""
    body = "<html><body><script>" + ("var x = 1; " * 400) + "</script>hello</body></html>"
    reason = gate_page_reason(body)

    assert reason is not None
    assert "characters of readable text" in reason
    assert len(body) > GATE_TEXT_LIMIT


# --------------------------------------------------------------------------- #
# Redirects and the ordinary cases
# --------------------------------------------------------------------------- #


def test_a_redirect_to_a_challenge_path_is_an_indicator() -> None:
    result = classify_challenge(
        observe(
            status=302,
            headers=CLOUDFLARE,
            redirects=("https://example.test/cdn-cgi/challenge-platform/h/b/",),
        )
    )

    assert result.challenge_class is ChallengeClass.JS_CHALLENGE
    assert result.confidence is Confidence.POSSIBLE


def test_an_ordinary_robots_txt_is_not_a_challenge_of_any_kind() -> None:
    result = classify_challenge(observe(status=200, body=PLAIN_ROBOTS))

    assert result.challenge_class is ChallengeClass.NONE
    assert result.findings == ()


def test_a_404_with_challenge_looking_text_is_a_themed_error_page() -> None:
    """A marker on a 404 is decoration. Only a refusal status makes body text
    worth reading as an interstitial."""
    result = classify_challenge(observe(status=404, headers=CLOUDFLARE, body=JUST_A_MOMENT))
    assert result.challenge_class is ChallengeClass.NONE


def test_no_response_is_no_classification_rather_than_none() -> None:
    result = classify_challenge(Observation(url="https://example.test/robots.txt"))

    assert result.challenge_class is ChallengeClass.NONE
    assert result.confidence is Confidence.UNKNOWN
    assert result.findings == ()


# --------------------------------------------------------------------------- #
# Two clients, one origin
# --------------------------------------------------------------------------- #


def test_a_confirmed_challenge_in_the_browser_confirms_it_for_the_origin() -> None:
    observation = Observation(
        url="https://example.test/robots.txt",
        http=response(status=403, headers=(("server", "cloudflare"),)),
        browser=response(status=403, headers=CONFIRMS, source="playwright"),
    )
    result = classify_challenge(observation)

    assert result.confidence is Confidence.CONFIRMED
    assert len(result.findings) >= 2, "both clients' evidence is kept"


def test_the_findings_say_which_client_saw_what() -> None:
    observation = Observation(
        url="https://example.test/robots.txt",
        http=response(status=403, headers=(("server", "nginx"),)),
        browser=response(status=403, headers=CONFIRMS, source="camoufox"),
    )
    result = classify_challenge(observation)

    sources = {finding.evidence.split(":", 1)[0] for finding in result.findings}
    assert sources == {"http", "camoufox"}


def test_every_finding_carries_a_basis_that_names_its_evidence() -> None:
    result = classify_challenge(observe(status=403, headers=CONFIRMED_CF, body=MANAGED))

    assert {finding.basis for finding in result.findings} <= set(EvidenceBasis)
    assert result.findings[0].basis is EvidenceBasis.RESPONSE_HEADER


# --------------------------------------------------------------------------- #
# CF-02 — the unconfirmed middle
#
# Four classification branches that coverage showed no test had ever executed.
# They are the hardest part of the taxonomy, because each one has to decide
# what a page *is* without a header saying so. Added at Stage 6a after
# ``coverage report --include="*/domain/diagnostics/*"`` reported 92% on this
# module with these whole blocks unreached.
# --------------------------------------------------------------------------- #


def test_a_451_is_a_geographic_block_and_never_gets_a_workaround() -> None:
    """451 is the status for a legal restriction, so the body need not say so."""
    result = classify_challenge(observe(status=451, headers=CLOUDFLARE))

    assert result.challenge_class is ChallengeClass.BLOCK_PAGE
    assert result.confidence is Confidence.INDICATED
    geo = [f for f in result.findings if f.code == "geographic_restriction"]
    assert geo, "451 is the geographic branch"
    assert geo[0].remediation == NO_LOCATION_WORKAROUND
    assert "HTTP 451" in geo[0].evidence


@pytest.mark.parametrize("marker", GEO_MARKERS)
def test_geographic_wording_on_a_refusal_is_a_geographic_block(marker: str) -> None:
    """Without an error code to key on — not every provider prints one — the
    body's own wording is the evidence, and it is still only an indicator."""
    body = f"<html><body><p>Sorry. The site {marker}.</p></body></html>"
    result = classify_challenge(observe(status=403, body=body))

    assert result.challenge_class is ChallengeClass.BLOCK_PAGE
    assert result.confidence is Confidence.INDICATED
    geo = [f for f in result.findings if f.code == "geographic_restriction"]
    assert geo[0].remediation == NO_LOCATION_WORKAROUND
    assert marker in geo[0].evidence


def test_a_geographic_block_is_told_not_to_change_address() -> None:
    """The refusal that matters. A geographic block has an obvious technical
    workaround, and proposing it would be exactly the circumvention this system
    is built not to do.

    The remediation *names* a VPN and a proxy — in order to rule them out, and
    this test asserts the frame rather than the absence of the words. An
    assertion that merely forbade the word "vpn" would pass on a remediation
    that said nothing at all about the obvious thing an operator will try next.
    """
    result = classify_challenge(observe(status=451))

    remediation = next(f.remediation for f in result.findings if f.remediation)
    lowered = remediation.lower()
    assert lowered.startswith("do not use")
    for ruled_out in ("vpn", "proxy", "another address"):
        assert ruled_out in lowered
    assert "ask the site owner" in lowered


def test_a_turnstile_widget_on_a_refusal_is_classified_without_a_header() -> None:
    result = classify_challenge(observe(status=403, headers=CLOUDFLARE, body=TURNSTILE))

    assert result.challenge_class is ChallengeClass.TURNSTILE
    assert result.confidence is Confidence.INDICATED
    assert result.is_confirmed is False
    widget = [f for f in result.findings if f.code == "widget_on_a_refusal"]
    assert f"no {CONFIRMING_HEADER} header" in widget[0].evidence
    assert widget[0].remediation == STOP_AND_ASK


def test_a_captcha_widget_on_a_refusal_is_an_interactive_captcha() -> None:
    result = classify_challenge(observe(status=403, body=CAPTCHA))

    assert result.challenge_class is ChallengeClass.INTERACTIVE_CAPTCHA
    assert result.confidence is Confidence.INDICATED


def test_a_widget_that_is_the_whole_page_is_a_gate_even_at_200() -> None:
    """A gate served with 200 is common: the status says the gate was
    delivered successfully, which it was."""
    result = classify_challenge(observe(status=200, body=TURNSTILE))

    assert result.challenge_class is ChallengeClass.TURNSTILE
    assert result.confidence is Confidence.POSSIBLE
    gate = [f for f in result.findings if f.code == "widget_is_the_page"]
    assert gate, "a short page that is only a widget is a gate"
    assert "HTTP 200" in gate[0].evidence


def test_a_widget_on_a_page_with_real_content_is_a_form_and_not_a_challenge() -> None:
    """The distinction that keeps this honest in the other direction. A contact
    form with a reCAPTCHA on it is not a bot challenge, and reporting one as a
    challenge would have the orchestrator stop on an origin that never
    refused."""
    result = classify_challenge(observe(status=200, body=ORDINARY_FORM))

    assert result.challenge_class is ChallengeClass.NONE
    assert result.confidence is Confidence.UNKNOWN
    note = [f for f in result.findings if f.code == "widget_on_an_ordinary_page"]
    assert "probably a form" in note[0].summary
    assert note[0].remediation is None, "there is nothing to remediate"


@pytest.mark.parametrize("status", [403, 503])
def test_a_block_page_marker_on_a_refusal_is_a_block_page(status: int) -> None:
    """Without an error code: the markers alone, on the two statuses a
    firewall block actually arrives with."""
    body = "<html><head><title>Access denied | example.test</title></head><body>no</body></html>"
    result = classify_challenge(observe(status=status, body=body))

    assert result.challenge_class is ChallengeClass.BLOCK_PAGE
    assert result.confidence is Confidence.INDICATED
    block = [f for f in result.findings if f.code == "block_page"]
    assert block[0].remediation == STOP_AND_ASK
    assert f"HTTP {status}" in block[0].evidence


def test_a_block_page_marker_on_a_200_is_not_a_block() -> None:
    """A page may discuss being blocked — a help article, a status page — and a
    200 is not a refusal. The status and the markers must agree."""
    body = "<html><body><h1>Sorry, you have been blocked</h1></body></html>"
    result = classify_challenge(observe(status=200, body=body))

    assert result.challenge_class is not ChallengeClass.BLOCK_PAGE


def test_managed_markers_with_no_confirming_header_are_only_possible() -> None:
    """The branch that most invites overreach: the managed-challenge
    orchestrator script is present, the status is a refusal, and still nothing
    *says* a challenge was issued."""
    result = classify_challenge(observe(status=403, headers=CLOUDFLARE, body=MANAGED))

    assert result.challenge_class is ChallengeClass.MANAGED_CHALLENGE
    assert result.confidence is Confidence.POSSIBLE
    assert result.is_confirmed is False
    finding = next(f for f in result.findings if f.code == "managed_challenge_indicated")
    assert f"no {CONFIRMING_HEADER}" in finding.evidence
    assert finding.remediation == ORDINARY_RESTRICTION


def test_the_gate_page_check_is_linear_on_unclosed_script_tags() -> None:
    """Regression: the old markup pattern took 31 s on 280 KB of unclosed tags.

    Found at Stage 6d. ``<(script|...)\b.*?</\1>`` starts a lazy scan to the
    end of the body at every unclosed tag, so an origin could stall a diagnosis
    by choosing its body. ``readable_text`` walks the body once.
    """
    import time  # noqa: PLC0415 - this test only

    body = "<html><script>" * 20_000
    started = time.perf_counter()
    reason = gate_page_reason(body)
    assert time.perf_counter() - started < 1.0
    assert reason is not None  # an unclosed script has no readable text after it
