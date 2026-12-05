"""What a diagnosis may read, and what it must refuse.

CF-39: the diagnosis is **pure**. Asserted two ways — the layering contracts
already forbid the domain from importing an HTTP client or ``socket``, and
``test_a_whole_diagnosis_runs_with_the_network_taken_away`` runs the modules
with ``socket`` replaced by something that raises.

CF-40: observation validation, and a cookie value in the input refused rather
than quietly stripped. A value that reaches a diagnosis means redaction failed
upstream, and a quiet repair there would hide the failure while the next module
along puts the value in a finding.

CF-26: ``navigator.webdriver`` is read and never altered. The observation
carries it as a fact; nothing in this tree writes it, which
``tests/nocrawl/test_tree_contains_no_crawler.py`` enforces.
"""

from __future__ import annotations

import builtins
from typing import Any

import pytest

from robots_intel.domain.diagnostics.challenges import classify_challenge
from robots_intel.domain.diagnostics.managed_robots import split_managed_block
from robots_intel.domain.diagnostics.models import Finding
from robots_intel.domain.diagnostics.observation import (
    BODY_EXCERPT_LIMIT,
    Observation,
    ResponseObservation,
    cookie_names,
    excerpt,
    validate_observation,
)
from robots_intel.domain.diagnostics.providers import detect_providers
from robots_intel.domain.errors import ObservationRejectedError
from robots_intel.domain.status import Confidence, EvidenceBasis, Severity

URL = "https://example.test/robots.txt"


def http(**kwargs: Any) -> ResponseObservation:
    return ResponseObservation(source="http", **kwargs)


# --------------------------------------------------------------------------- #
# CF-40 — a cookie value may not enter a diagnosis
# --------------------------------------------------------------------------- #


def test_a_set_cookie_value_is_refused_not_stripped() -> None:
    """CF-40. Loud rather than quiet: a value here means the redaction that was
    supposed to happen in the adapter did not."""
    observation = Observation(
        url=URL,
        http=http(status=403, headers=(("set-cookie", "__cf_bm=A1b2C3d4e5; HttpOnly"),)),
    )

    with pytest.raises(ObservationRejectedError) as raised:
        validate_observation(observation)

    assert "still carries a cookie value" in raised.value.reason
    assert "A1b2C3d4e5" not in str(raised.value), "the refusal must not quote the value"


def test_a_request_cookie_value_is_refused_too() -> None:
    observation = Observation(url=URL, http=http(status=200, headers=(("cookie", "sid=abc123"),)))

    with pytest.raises(ObservationRejectedError):
        validate_observation(observation)


def test_a_redacted_cookie_passes() -> None:
    """The shape ``redact_cookie`` produces: the name survives as evidence, the
    value does not."""
    observation = Observation(
        url=URL,
        http=http(status=403, headers=(("set-cookie", "__cf_bm=[redacted]; HttpOnly; Secure"),)),
    )

    validate_observation(observation)


def test_a_value_less_cookie_header_passes() -> None:
    observation = Observation(url=URL, http=http(status=200, headers=(("set-cookie", "[redacted]"),)))
    validate_observation(observation)


def test_a_cookie_value_in_the_browser_response_is_refused_as_well() -> None:
    """Both responses are validated. One validated path and one unvalidated
    path is the same as none."""
    observation = Observation(
        url=URL,
        http=http(status=200),
        browser=ResponseObservation(
            source="playwright", status=403, headers=(("set-cookie", "datadome=real-value"),)
        ),
    )

    with pytest.raises(ObservationRejectedError):
        validate_observation(observation)


def test_an_observation_with_nothing_in_it_is_refused() -> None:
    """Diagnosing nothing produces a confident-looking "no problem found"."""
    with pytest.raises(ObservationRejectedError) as raised:
        validate_observation(Observation(url=URL))

    assert "says nothing" in raised.value.reason


def test_an_observation_of_a_bare_error_is_accepted() -> None:
    """No response is a legitimate observation when something is known about
    why: a DNS failure is a diagnosis, not an empty one."""
    validate_observation(Observation(url=URL, reported_error="getaddrinfo ENOTFOUND"))


# --------------------------------------------------------------------------- #
# Cookie names are evidence; values are not
# --------------------------------------------------------------------------- #


def test_cookie_names_are_read_in_order_without_duplicates() -> None:
    headers = (
        ("set-cookie", "__cf_bm=[redacted]; HttpOnly"),
        ("set-cookie", "cf_clearance=[redacted]"),
        ("set-cookie", "__cf_bm=[redacted]; Path=/"),
        ("content-type", "text/html"),
    )
    assert cookie_names(headers) == ("__cf_bm", "cf_clearance")


def test_a_set_cookie_header_with_no_equals_sign_yields_no_name() -> None:
    assert cookie_names((("set-cookie", "[redacted]"),)) == ()


# --------------------------------------------------------------------------- #
# Reading headers
# --------------------------------------------------------------------------- #


def test_the_first_value_of_a_header_is_the_one_read() -> None:
    """Joining two headers would let a marker match a string that never
    appeared in either."""
    response = http(status=200, headers=(("server", "cloudflare"), ("server", "nginx")))
    assert response.header("server") == "cloudflare"


def test_a_header_lookup_is_case_insensitive_on_the_name() -> None:
    assert http(status=200, headers=(("cf-ray", "abc"),)).header("CF-Ray") == "abc"


def test_a_header_family_is_found_by_prefix_and_sorted() -> None:
    response = http(status=200, headers=(("x-kpsdk-ct", "1"), ("x-kpsdk-cd", "2")))
    assert response.has_prefixed("x-kpsdk-") == ("x-kpsdk-cd", "x-kpsdk-ct")


def test_a_status_however_unwelcome_counts_as_an_answer() -> None:
    assert http(status=403).answered is True
    assert http(status=None, error="timed out").answered is False


# --------------------------------------------------------------------------- #
# Decoding a body for marker matching
# --------------------------------------------------------------------------- #


def test_the_excerpt_is_lower_cased_so_markers_match_once() -> None:
    assert excerpt(b"<TITLE>Just A Moment</TITLE>") == "<title>just a moment</title>"


def test_the_excerpt_is_capped() -> None:
    assert len(excerpt(b"x" * (BODY_EXCERPT_LIMIT * 2))) == BODY_EXCERPT_LIMIT


def test_undecodable_bytes_do_not_raise() -> None:
    """A body is whatever a server sent. A mis-decode here changes nothing,
    unlike in ``domain/robots/decoding.py`` where it would change a policy."""
    assert excerpt(b"\xff\xfe just a moment").endswith("just a moment")


# --------------------------------------------------------------------------- #
# CF-26 — webdriver is read, never written
# --------------------------------------------------------------------------- #


def test_a_browser_that_declares_automation_is_recorded_as_declaring_it() -> None:
    """CF-26. The flag is read and reported. There is no code in this tree that
    sets it, and overriding it would be lying about being automated."""
    response = ResponseObservation(source="playwright", status=200, webdriver=True)
    assert response.webdriver is True


def test_the_webdriver_flag_is_unknown_when_no_browser_was_used() -> None:
    assert http(status=200).webdriver is None


# --------------------------------------------------------------------------- #
# CF-39 — purity
# --------------------------------------------------------------------------- #


def test_a_whole_diagnosis_runs_with_the_network_taken_away(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CF-39, asserted rather than argued.

    The layering contracts already forbid the domain from importing ``socket``
    or an HTTP client, which is the structural half. This is the behavioural
    half: ``__import__`` is replaced so that reaching for any networking module
    raises, and then every Stage 6a module runs over a realistic observation.
    """
    forbidden = {"socket", "ssl", "httpx", "curl_cffi", "urllib.request", "asyncio"}
    real_import = builtins.__import__

    def refuse(name: str, *args: object, **kwargs: object) -> Any:
        if name in forbidden:
            message = f"a diagnosis tried to import {name!r}"
            raise AssertionError(message)
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", refuse)

    observation = Observation(
        url=URL,
        http=http(
            status=403,
            headers=(
                ("server", "cloudflare"),
                ("cf-ray", "8b2f1a0c5e3d4f21-LHR"),
                ("cf-mitigated", "challenge"),
                ("set-cookie", "__cf_bm=[redacted]; HttpOnly"),
            ),
            body=excerpt(b"<html><body><script src='/cdn-cgi/challenge-platform/h/b/'></script>"),
        ),
    )

    validate_observation(observation)
    providers = detect_providers(observation)
    challenge = classify_challenge(observation)
    managed = split_managed_block("User-agent: *\nDisallow: /\n")

    assert providers.detected is True
    assert challenge.is_confirmed is True
    assert managed.detected is False


# --------------------------------------------------------------------------- #
# The two guards, exercised
#
# Both were unreached until coverage said so. A safety guard nothing tests is
# a comment: it can be broken by an edit and the suite stays green.
# --------------------------------------------------------------------------- #


def test_a_finding_refuses_to_carry_a_cookie_value() -> None:
    """The guard inside ``Finding`` itself, independent of
    ``validate_observation``. Two layers on purpose: the observation check
    stops an unredacted header at the boundary, and this one stops a module
    that builds a finding out of something else.
    """
    with pytest.raises(ValueError, match="never the value"):
        Finding(
            module="providers",
            code="provider_cookie_name",
            severity=Severity.INFO,
            confidence=Confidence.INDICATED,
            basis=EvidenceBasis.COOKIE_NAME,
            summary="A cookie was set.",
            evidence="__cf_bm=d4f1a0c5e3",
        )


def test_a_cookie_name_finding_with_only_the_name_is_accepted() -> None:
    finding = Finding(
        module="providers",
        code="provider_cookie_name",
        severity=Severity.INFO,
        confidence=Confidence.INDICATED,
        basis=EvidenceBasis.COOKIE_NAME,
        summary="A cookie was set.",
        evidence="set a cookie named __cf_bm",
    )

    assert "=" not in finding.evidence


def test_has_answers_for_a_header_that_is_present_and_one_that_is_not() -> None:
    observed = ResponseObservation(source="http", status=200, headers=(("cf-ray", "abc-LHR"),))

    assert observed.has("cf-ray") is True
    assert observed.has("CF-Ray") is True, "the name is matched case-insensitively"
    assert observed.has("x-amz-cf-id") is False
