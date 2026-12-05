"""The status line, the body facts and the chain, hop by hop — CF-17.

Three of these tests are about judgements this system has to make differently
from a general-purpose crawler diagnostic:

* 404 is ``INFO``. An unavailable robots.txt means everything is allowed
  (RFC 9309 section 2.3.1.3), so "no robots.txt" is a complete answer.
* a redirect whose target is not a ``/robots.txt`` is an ``ERROR``, because
  whatever is at the end of that chain is site content this system may not
  read and may never parse as a policy.
* a slow origin is advised for by asking it for *less*, never by parallelising.
"""

from __future__ import annotations

import pytest

from robots_intel.domain.diagnostics.http import (
    CLIENT_REQUEST_DEFECTS,
    MAX_POLITE_REDIRECTS,
    SLOW_RESPONSE_MS,
    body_findings,
    http_findings,
    redirect_findings,
    status_findings,
)
from robots_intel.domain.diagnostics.observation import (
    Observation,
    RedirectHop,
    ResponseObservation,
)
from robots_intel.domain.robots.models import MAX_ROBOTS_BYTES
from robots_intel.domain.status import EvidenceBasis, Severity

URL = "https://example.test/robots.txt"


def response(**kwargs: object) -> ResponseObservation:
    return ResponseObservation(source="http", **kwargs)  # type: ignore[arg-type]


def codes(findings: tuple[object, ...]) -> list[str]:
    return [finding.code for finding in findings]  # type: ignore[attr-defined]


def test_every_answer_gets_exactly_one_status_finding() -> None:
    """Including the successful one.

    A diagnosis that is silent about the HTTP layer reads the same whether the
    layer was fine or was never looked at, and those are different facts.
    """
    for status in (200, 204, 301, 400, 403, 404, 429, 451, 500, 503):
        findings = status_findings(response(status=status))
        assert len(findings) == 1, f"HTTP {status} produced {len(findings)} findings"


def test_no_answer_is_handed_to_the_network_diagnosis() -> None:
    findings = status_findings(response(status=None, error="connection reset by peer"))
    assert codes(findings) == ["http_no_answer"]
    assert findings[0].basis is EvidenceBasis.ADAPTER_ERROR
    assert "probe is invited" in (findings[0].remediation or "")


@pytest.mark.parametrize("status", [404, 410])
def test_a_missing_robots_txt_is_information_and_not_a_failure(status: int) -> None:
    """RFC 9309 section 2.3.1.3. The absence is the answer, and it allows access.

    Severity matters here beyond tidiness: a report that files this under
    errors invites an operator to retry an origin that answered correctly.
    """
    findings = status_findings(response(status=status))
    assert codes(findings) == ["http_robots_not_published"]
    assert findings[0].severity is Severity.INFO
    assert "do not retry" in (findings[0].remediation or "").lower()


@pytest.mark.parametrize("status", sorted(CLIENT_REQUEST_DEFECTS))
def test_a_status_that_means_our_request_was_wrong_is_attributed_to_us(status: int) -> None:
    """400, 405, 411, 413, 414, 415, 431 on a plain GET for one short URL.

    None of these is an access decision, and retrying an unchanged malformed
    request is how a crawler earns a block.
    """
    findings = status_findings(response(status=status))
    assert codes(findings) == ["http_request_rejected_as_malformed"]
    assert findings[0].severity is Severity.ERROR
    assert "our bug" in findings[0].summary


@pytest.mark.parametrize("status", [401, 403, 451])
def test_a_refusal_is_recorded_without_being_explained_here(status: int) -> None:
    """This module names the module that explains it and claims nothing itself."""
    findings = status_findings(response(status=status))
    assert codes(findings) == ["http_access_refused"]
    assert "provider and challenge diagnoses" in findings[0].summary
    assert "not permission to crawl" in (findings[0].remediation or "")


def test_a_rate_limit_answer_is_handed_to_the_rate_limit_diagnosis() -> None:
    findings = status_findings(response(status=429))
    assert codes(findings) == ["http_rate_limited"]
    assert "rate-limit diagnosis" in (findings[0].remediation or "")


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_a_server_error_is_transient_and_bounded(status: int) -> None:
    findings = status_findings(response(status=status))
    assert codes(findings) == ["http_server_error"]
    assert "bounded backoff" in (findings[0].remediation or "")


def test_a_redirect_returned_to_the_caller_means_the_chain_did_not_finish() -> None:
    findings = status_findings(response(status=308))
    assert codes(findings) == ["http_redirect_not_followed"]


def test_the_evidence_carries_the_timing_and_the_size_when_they_were_measured() -> None:
    findings = status_findings(response(status=200, elapsed_ms=142.6, body_bytes=317))
    assert findings[0].evidence == "http: HTTP 200 in 143 ms, 317 bytes"


def test_the_evidence_omits_what_was_not_measured() -> None:
    assert status_findings(response(status=200))[0].evidence == "http: HTTP 200"


def test_a_slow_answer_is_only_ever_answered_by_asking_for_less() -> None:
    findings = body_findings(response(status=200, elapsed_ms=SLOW_RESPONSE_MS + 1))
    assert codes(findings) == ["http_slow_answer"]
    remediation = findings[0].remediation or ""
    assert "lengthen its interval" in remediation
    assert "Never add parallel requests" in remediation


def test_a_quick_answer_says_nothing_about_timing() -> None:
    assert body_findings(response(status=200, elapsed_ms=SLOW_RESPONSE_MS - 1)) == ()


def test_a_document_past_the_rfc_floor_is_reported_as_truncated_rather_than_parsed_whole() -> None:
    """RFC 9309 section 2.5 requires parsing at least 500 KiB, and no more.

    A group that begins past the floor is not applied at all, so claiming a
    policy for rules nobody is required to read would be claiming a policy
    that other crawlers do not share.
    """
    findings = body_findings(response(status=200, body_bytes=MAX_ROBOTS_BYTES + 1))
    assert codes(findings) == ["http_robots_over_the_rfc_floor"]
    assert str(MAX_ROBOTS_BYTES) in findings[0].evidence


def test_a_document_exactly_at_the_floor_is_not_reported() -> None:
    assert body_findings(response(status=200, body_bytes=MAX_ROBOTS_BYTES)) == ()


def test_an_empty_robots_txt_is_a_policy_and_not_a_missing_one() -> None:
    findings = body_findings(response(status=200, body_bytes=0))
    assert codes(findings) == ["http_empty_document"]
    assert "everything is allowed" in findings[0].summary


def hops(*pairs: tuple[int, str]) -> tuple[RedirectHop, ...]:
    return tuple(RedirectHop(status=status, location=location) for status, location in pairs)


def test_no_redirect_means_no_redirect_findings() -> None:
    assert redirect_findings(response(status=200), url=URL) == ()


def test_a_redirect_to_another_hosts_robots_txt_is_recorded_as_a_different_policy() -> None:
    findings = redirect_findings(
        response(status=200, redirect_hops=hops((301, "https://www.example.test/robots.txt"))),
        url=URL,
    )
    assert codes(findings) == ["http_redirect_to_another_host"]
    assert "www.example.test" in findings[0].evidence


def test_a_redirect_away_from_robots_txt_is_an_error_because_the_target_is_site_content() -> None:
    """The scope rule as a finding.

    ``/robots.txt`` to ``/`` is the common shape and it is a soft-404: the body
    at the end is a homepage, which this system may not read and may never
    parse as a policy.
    """
    findings = redirect_findings(
        response(status=200, redirect_hops=hops((301, "https://example.test/"))),
        url=URL,
    )
    assert codes(findings) == ["http_redirect_leaves_robots_txt"]
    assert findings[0].severity is Severity.ERROR
    assert "soft-404" in findings[0].summary


def test_a_relative_location_is_resolved_against_the_origin() -> None:
    findings = redirect_findings(
        response(status=200, redirect_hops=hops((302, "/robots.txt.bak"))),
        url=URL,
    )
    assert codes(findings) == ["http_redirect_leaves_robots_txt"]
    assert "/robots.txt.bak" in findings[0].evidence


def test_a_protocol_relative_location_inherits_the_scheme() -> None:
    """The one piece a scheme-less normalisation would have to guess at."""
    findings = redirect_findings(
        response(status=200, redirect_hops=hops((302, "//cdn.example.test/robots.txt"))),
        url=URL,
    )
    assert codes(findings) == ["http_redirect_to_another_host"]
    assert "cdn.example.test" in findings[0].evidence


def test_a_challenge_endpoint_is_reported_instead_of_merely_another_host() -> None:
    """One fact, not two. A challenge path on another hostname is the challenge."""
    findings = redirect_findings(
        response(
            status=200,
            redirect_hops=hops((302, "https://challenges.example.test/cdn-cgi/challenge-platform/h/b/")),
        ),
        url=URL,
    )
    assert codes(findings) == ["http_redirect_to_a_challenge"]
    assert "no approved way" in (findings[0].remediation or "")


def test_a_sign_in_redirect_is_not_answered_by_signing_in() -> None:
    """An account would make this a different client than the policy is about."""
    findings = redirect_findings(
        response(status=200, redirect_hops=hops((302, "https://example.test/login?next=/robots.txt"))),
        url=URL,
    )
    assert codes(findings) == ["http_redirect_to_sign_in"]
    assert "Do not authenticate" in (findings[0].remediation or "")


def test_a_downgrade_to_http_is_reported_because_the_document_arrives_unauthenticated() -> None:
    findings = redirect_findings(
        response(status=200, redirect_hops=hops((301, "http://example.test/robots.txt"))),
        url=URL,
    )
    assert codes(findings) == ["http_redirect_downgrades_to_http"]


def test_a_chain_longer_than_the_budget_is_reported_with_its_shape_and_both_ends() -> None:
    """Every status, then the first and last destination.

    Not the full join: seven ordinary URLs are well past the evidence cap, and
    a chain cut mid-URL tells a reader less than the two ends plus the shape.
    Each hop worth a judgement has its own finding anyway.
    """
    chain = hops(*[(301, f"https://example.test/robots.txt?hop={index}") for index in range(7)])
    findings = redirect_findings(response(status=301, redirect_hops=chain), url=URL)
    assert findings[0].code == "http_redirect_chain_too_long"
    assert f"budget of {MAX_POLITE_REDIRECTS}" in findings[0].summary
    evidence = findings[0].evidence
    assert evidence.startswith("7 hops (301,301,301,301,301,301,301): ")
    assert "hop=0" in evidence
    assert evidence.endswith("hop=6")
    assert len(evidence) <= 200, "the evidence cap must not cut the chain mid-URL"
    assert "Do not raise the limit" in (findings[0].remediation or "")


def test_a_chain_at_the_budget_is_not_reported_as_too_long() -> None:
    chain = hops(
        *[(301, f"https://example.test/robots.txt?hop={index}") for index in range(MAX_POLITE_REDIRECTS)]
    )
    findings = redirect_findings(response(status=301, redirect_hops=chain), url=URL)
    assert "http_redirect_chain_too_long" not in codes(findings)


def test_a_loop_stops_the_walk_rather_than_repeating_a_finding_per_lap() -> None:
    chain = hops(
        (301, "https://example.test/a/robots.txt"),
        (301, "https://example.test/b/robots.txt"),
        (301, "https://example.test/a/robots.txt"),
        (301, "https://example.test/b/robots.txt"),
    )
    findings = redirect_findings(response(status=301, redirect_hops=chain), url=URL)
    assert codes(findings).count("http_redirect_loop") == 1
    assert codes(findings)[-1] == "http_redirect_loop", "the walk stops at the repeat"


def test_an_unreadable_location_is_reported_rather_than_guessed_at() -> None:
    findings = redirect_findings(
        response(status=301, redirect_hops=hops((302, "http://"), (302, "   "))),
        url=URL,
    )
    assert codes(findings) == [
        "http_redirect_location_unreadable",
        "http_redirect_location_unreadable",
    ]
    assert "Do not guess" in (findings[0].remediation or "")


def test_one_hop_can_carry_two_independent_facts() -> None:
    """Leaving ``/robots.txt`` and leaving the host are separate problems.

    They are reported as two findings because the remediations differ: one says
    stop, the other says record which host answered.
    """
    findings = redirect_findings(
        response(status=200, redirect_hops=hops((301, "https://other.test/"))),
        url=URL,
    )
    assert codes(findings) == ["http_redirect_leaves_robots_txt", "http_redirect_to_another_host"]


def test_the_entry_point_covers_every_response_of_an_observation() -> None:
    observation = Observation(
        url=URL,
        http=response(status=403),
        browser=response(status=200, body_bytes=0, redirect_hops=hops((302, "https://example.test/"))),
    )
    assert codes(http_findings(observation)) == [
        "http_access_refused",
        "http_answered",
        "http_empty_document",
        "http_redirect_leaves_robots_txt",
    ]


def test_nothing_in_this_module_proposes_a_way_around_a_refusal() -> None:
    """The whole module's advice, read at once.

    Every finding it can produce, gathered from the statuses and chains above,
    and checked against the words that would mean circumvention. A new branch
    that suggested a proxy, another identity or a challenge solver would fail
    here without anybody remembering to test it.
    """
    forbidden = (
        "proxy rotation",
        "residential",
        "vpn",
        "another ip",
        "solve",
        "captcha",
        "bypass",
        "spoof",
        "randomise",
        "randomize",
        "impersonate",
        "pretend",
        "retry until",
    )
    statuses = [None, 200, 204, 301, 308, 400, 401, 403, 404, 410, 413, 429, 451, 500, 503]
    chains = [
        hops((301, "https://example.test/")),
        hops((302, "https://example.test/login")),
        hops((302, "https://example.test/cdn-cgi/challenge-platform/h/b/")),
        hops((301, "http://example.test/robots.txt")),
        hops((302, "http://")),
        hops(*[(301, f"https://example.test/robots.txt?h={index}") for index in range(7)]),
        hops((301, "https://a.test/robots.txt"), (301, "https://a.test/robots.txt")),
    ]
    advice: list[str] = []
    for status in statuses:
        observed = response(status=status, elapsed_ms=SLOW_RESPONSE_MS + 1, body_bytes=MAX_ROBOTS_BYTES + 1)
        for finding in status_findings(observed) + body_findings(observed):
            advice.append((finding.remediation or "").lower())
    for chain in chains:
        for finding in redirect_findings(response(status=301, redirect_hops=chain), url=URL):
            advice.append((finding.remediation or "").lower())
    assert advice, "the sweep found no advice to check, which would make this test vacuous"
    for text in advice:
        for word in forbidden:
            assert word not in text, f"advice {text!r} contains {word!r}"
