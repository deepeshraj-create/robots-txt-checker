"""Classifying a failure that happened before any HTTP answer.

CF-09: a network error classified into a stable code — ECONNREFUSED,
ETIMEDOUT, ECONNRESET, EPROTO, DNS NXDOMAIN/SERVFAIL each mapped.

CF-10: the same, from an error a *caller* reported, with no request made here.
That is the capability, so the test for it monkeypatches the network away.

The test that matters most in this file is
``test_the_fine_classification_never_contradicts_the_coarse_one``. Two
classifiers exist on purpose — the adapters read typed exceptions, this module
reads text — and a finer answer that disagreed with the status the ladder acts
on would be worse than no finer answer.
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from typing import Final

import pytest

from robots_intel.domain.diagnostics.network import (
    BEFORE_ANY_DECISION,
    EVIDENCE_LIMIT,
    EXPLANATIONS,
    NEVER_DISABLE_VERIFICATION,
    PROBEABLE_STATUSES,
    RETRIEVAL_STATUS_FOR_NETWORK_FAILURE,
    ROOT_CAUSE_FOR_NETWORK_FAILURE,
    answered,
    classify_network_error,
    diagnose_observed_errors,
    diagnose_reported_error,
    should_probe,
)
from robots_intel.domain.diagnostics.observation import Observation, ResponseObservation
from robots_intel.domain.status import (
    ESCALATABLE_STATUSES,
    Confidence,
    EvidenceBasis,
    NetworkFailureClass,
    RetrievalStatus,
    RootCause,
    Severity,
    may_escalate,
)

F = NetworkFailureClass

# The messages these three clients actually produce. Collected from the
# adapters' own classifiers and from the errors seen in this project's runs,
# not invented: see tests/integration/test_{http,curl,browser}_adapter.py.
REAL_MESSAGES: Final[tuple[tuple[str, NetworkFailureClass], ...]] = (
    # httpx / Python
    ("[Errno 11001] getaddrinfo failed", F.DNS_FAILURE),
    ("[Errno -2] Name or service not known", F.DNS_FAILURE),
    ("[Errno -3] Temporary failure in name resolution", F.DNS_FAILURE),
    ("All connection attempts failed", F.UNCLASSIFIED),
    ("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self signed certificate", F.TLS_FAILURE),
    ("[SSL: WRONG_VERSION_NUMBER] wrong version number", F.TLS_FAILURE),
    ("hostname 'example.test' doesn't match 'other.test'", F.TLS_FAILURE),
    ("timed out", F.CONNECT_TIMEOUT),
    (
        "[WinError 10061] No connection could be made because the target machine actively refused it",
        F.CONNECTION_REFUSED,
    ),
    ("[Errno 104] Connection reset by peer", F.CONNECTION_RESET),
    ("[Errno 101] Network is unreachable", F.NETWORK_UNREACHABLE),
    # curl_cffi
    ("Failed to perform, curl: (6) Could not resolve host: nope.invalid.", F.DNS_FAILURE),
    ("Failed to perform, curl: (60) SSL certificate problem: self-signed certificate", F.TLS_FAILURE),
    ("Failed to perform, curl: (28) Operation timed out after 500 milliseconds", F.CONNECT_TIMEOUT),
    ("Failed to perform, curl: (7) Couldn't connect to server", F.UNCLASSIFIED),
    ("Failed to perform, curl: (35) OpenSSL/3.0: error:0A000126", F.TLS_FAILURE),
    ("Failed to perform, curl: (56) OpenSSL SSL_read: error:0A000126", F.TLS_FAILURE),
    # Chromium, through Playwright
    ("net::ERR_NAME_NOT_RESOLVED at https://nope.invalid/robots.txt", F.DNS_FAILURE),
    ("net::ERR_CERT_AUTHORITY_INVALID at https://example.test/robots.txt", F.TLS_FAILURE),
    ("net::ERR_CONNECTION_REFUSED at http://127.0.0.1:1/robots.txt", F.CONNECTION_REFUSED),
    ("net::ERR_CONNECTION_RESET at https://example.test/robots.txt", F.CONNECTION_RESET),
    ("net::ERR_INTERNET_DISCONNECTED", F.NETWORK_UNREACHABLE),
    ("Timeout 5000ms exceeded.", F.CONNECT_TIMEOUT),
    # Node, from the legacy agent's own corpus
    ("ECONNREFUSED 104.26.0.1:443", F.CONNECTION_REFUSED),
    ("socket hang up", F.CONNECTION_RESET),
    ("ETIMEDOUT", F.CONNECT_TIMEOUT),
    ("EPROTO 40C0F7A0:error:0A00010B:SSL routines", F.TLS_FAILURE),
    ("HPE_INVALID_HEADER_TOKEN: Invalid header value char", F.MALFORMED_RESPONSE),
)


def response(**kwargs: object) -> ResponseObservation:
    base: dict[str, object] = {"source": "http", "status": None}
    base.update(kwargs)
    return ResponseObservation(**base)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# CF-09 — the classification
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(("message", "expected"), REAL_MESSAGES, ids=[m for m, _ in REAL_MESSAGES])
def test_a_real_client_error_is_classified(message: str, expected: NetworkFailureClass) -> None:
    """CF-09, against messages these clients really emit."""
    assert classify_network_error(message) is expected


@pytest.mark.parametrize("text", [None, "", "   ", "\n\t "])
def test_no_error_is_not_an_unclassified_error(text: str | None) -> None:
    """``None`` and ``UNCLASSIFIED`` are different facts.

    "Nothing failed" must never be reported as "something failed and we could
    not say what", which is what a single falsy answer would collapse them to.
    """
    assert classify_network_error(text) is None


def test_an_unrecognised_failure_is_unclassified_and_not_guessed() -> None:
    result = classify_network_error("the frobnicator declined to frob")

    assert result is NetworkFailureClass.UNCLASSIFIED


def test_the_classification_ignores_case() -> None:
    assert classify_network_error("ECONNREFUSED") is F.CONNECTION_REFUSED
    assert classify_network_error("econnrefused") is F.CONNECTION_REFUSED


# --------------------------------------------------------------------------- #
# The bounded patterns — the legacy regexes read these wrong
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("message", "expected", "legacy_said"),
    [
        (
            "Connection reset by peer while talking to the DNS server's proxy",
            F.CONNECTION_RESET,
            F.DNS_FAILURE,
        ),
        ("An uncertain outcome: the server gave up", F.UNCLASSIFIED, F.TLS_FAILURE),
        ("mutually assured destruction of the socket", F.UNCLASSIFIED, F.TLS_FAILURE),
        ("the request was concertinaed by a middlebox", F.UNCLASSIFIED, F.TLS_FAILURE),
    ],
)
def test_a_word_inside_another_word_is_not_a_signal(
    message: str, expected: NetworkFailureClass, legacy_said: NetworkFailureClass
) -> None:
    """The legacy regexes matched bare substrings anywhere in the message.

    ``/dns/`` caught "the DNS server's proxy" in a message about a reset;
    ``/cert|tls/`` caught "unCERTain", "muTuaLly"... each produced a confident,
    specific, wrong diagnosis. Bounded patterns are the departure, and these
    are the sentences that used to be misread.
    """
    result = classify_network_error(message)

    assert result is expected
    assert result is not legacy_said


def test_an_earlier_cause_wins_when_a_message_names_two() -> None:
    """A handshake that timed out is a TLS problem, not a timeout.

    Order is the classification, and this is the case that makes it visible: a
    second TLS stack may complete the handshake, while waiting longer for the
    same one will not.
    """
    assert classify_network_error("SSL handshake timed out after 5000 ms") is F.TLS_FAILURE


# --------------------------------------------------------------------------- #
# The two classifiers must agree
# --------------------------------------------------------------------------- #


def test_the_fine_classification_never_contradicts_the_coarse_one() -> None:
    """The test this file exists for.

    The adapters classify typed exceptions into ``RetrievalStatus``; this
    module classifies text into ``NetworkFailureClass``. Both run on the same
    failures. If the fine answer mapped back to a different status than the
    adapter assigned, a report would contradict the ladder that produced it.

    Checked against the adapters' real messages, using the same rules those
    classifiers apply, rather than by importing them — ``domain`` may not
    import ``infrastructure``.
    """
    coarse_by_hand = {
        "getaddrinfo": RetrievalStatus.DNS_FAILURE,
        "could not resolve": RetrievalStatus.DNS_FAILURE,
        "name_not_resolved": RetrievalStatus.DNS_FAILURE,
        "ssl": RetrievalStatus.TLS_FAILURE,
        "err_cert": RetrievalStatus.TLS_FAILURE,
        "certificate": RetrievalStatus.TLS_FAILURE,
        "timed out": RetrievalStatus.TIMEOUT,
        "timeout": RetrievalStatus.TIMEOUT,
        # The adapters reach these by exception type, where the text names
        # neither TLS nor a certificate. They are in the map so this test
        # fails if the patterns stop catching them.
        "doesn't match": RetrievalStatus.TLS_FAILURE,
        "openssl": RetrievalStatus.TLS_FAILURE,
    }
    for message, failure in REAL_MESSAGES:
        lowered = message.lower()
        for token, status in coarse_by_hand.items():
            if token in lowered:
                assert RETRIEVAL_STATUS_FOR_NETWORK_FAILURE[failure] is status, message
                break


def test_every_failure_class_has_a_status_and_a_root_cause_and_an_explanation() -> None:
    """Total maps, asserted as total.

    A new ``NetworkFailureClass`` without an entry would be a ``KeyError`` in a
    report — found by a user, at the worst moment.
    """
    for failure in NetworkFailureClass:
        assert failure in RETRIEVAL_STATUS_FOR_NETWORK_FAILURE
        assert failure in ROOT_CAUSE_FOR_NETWORK_FAILURE
        assert failure in EXPLANATIONS
        explanation, remediation = EXPLANATIONS[failure]
        assert explanation
        assert remediation


def test_a_network_failure_is_never_a_refusal_or_a_policy_cause() -> None:
    """None of these classes may map to a cause that means the origin decided
    something: every one of them happened before it could."""
    decisions = {
        RootCause.CHALLENGE,
        RootCause.ACCESS_DENIED_BY_WAF,
        RootCause.RATE_LIMITED,
        RootCause.ROBOTS_NOT_PUBLISHED,
        RootCause.BLOCKED_BY_OUR_POLICY,
    }
    assert not (set(ROOT_CAUSE_FOR_NETWORK_FAILURE.values()) & decisions)


# --------------------------------------------------------------------------- #
# CF-10 — from a reported error, with no request made
# --------------------------------------------------------------------------- #


def test_a_reported_error_produces_a_finding_without_touching_the_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CF-10. "No request made" is the capability, so it is asserted by taking
    the network away rather than by trusting the code to be pure."""
    forbidden = {"socket", "ssl", "httpx", "curl_cffi", "asyncio", "urllib.request"}
    real_import = builtins.__import__

    def refuse(name: str, *args: object, **kwargs: object) -> object:
        if name in forbidden:
            msg = f"the diagnosis imported {name}"
            raise AssertionError(msg)
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", refuse)

    failure, findings = diagnose_reported_error("ECONNREFUSED 93.184.216.34:443")

    assert failure is F.CONNECTION_REFUSED
    assert len(findings) == 1


def test_a_reported_error_is_indicated_and_never_confirmed() -> None:
    """The text is a *description* of a failure, written by someone else's
    client. It can be truncated, localised or simply wrong."""
    _, findings = diagnose_reported_error("ETIMEDOUT")

    assert findings[0].confidence is Confidence.INDICATED
    assert findings[0].basis is EvidenceBasis.ADAPTER_ERROR
    assert findings[0].severity is Severity.ERROR


def test_a_reported_error_finding_says_the_origin_never_decided_anything() -> None:
    """The most useful sentence a report can carry about a network failure: it
    stops a reader concluding they were blocked."""
    _, findings = diagnose_reported_error("getaddrinfo ENOTFOUND nope.invalid")

    assert BEFORE_ANY_DECISION in findings[0].summary
    assert "Nothing here is a challenge, a block or a robots.txt rule" in findings[0].summary


def test_no_error_produces_no_finding() -> None:
    assert diagnose_reported_error(None) == (None, ())
    assert diagnose_reported_error("  ") == (None, ())


def test_the_quoted_evidence_is_bounded() -> None:
    """An error message can carry a whole stack trace."""
    _, findings = diagnose_reported_error("ECONNRESET " + "x" * 5_000)

    assert len(findings[0].evidence) <= EVIDENCE_LIMIT + len("http: ") + 10


def test_the_source_is_recorded_so_two_clients_can_be_told_apart() -> None:
    _, findings = diagnose_reported_error("ETIMEDOUT", source="camoufox")

    assert findings[0].evidence.startswith("camoufox: ")


# --------------------------------------------------------------------------- #
# A TLS failure is never answered with "turn verification off"
# --------------------------------------------------------------------------- #


def test_a_tls_failure_is_told_not_to_disable_verification() -> None:
    """The legacy module says this too, and it is the one piece of its wording
    worth preserving exactly."""
    _, findings = diagnose_reported_error("certificate verify failed: unable to get local issuer")

    assert findings[0].remediation == NEVER_DISABLE_VERIFICATION
    assert "Do not disable certificate verification" in NEVER_DISABLE_VERIFICATION


def test_no_remediation_anywhere_proposes_weakening_a_check() -> None:
    joined = " ".join(remediation for _, remediation in EXPLANATIONS.values()).lower()
    for forbidden in ("insecure", "rejectunauthorized", "verify=false", "--no-check-certificate"):
        assert forbidden not in joined


# --------------------------------------------------------------------------- #
# Across an observation
# --------------------------------------------------------------------------- #


def test_both_clients_failures_are_kept() -> None:
    """A plain client and a browser failing differently on one URL is itself
    evidence about the origin."""
    observation = Observation(
        url="https://example.test/robots.txt",
        http=response(source="http", error="certificate verify failed"),
        browser=response(source="playwright", error="net::ERR_CONNECTION_RESET"),
    )
    findings = diagnose_observed_errors(observation)

    assert len(findings) == 2
    assert {f.code for f in findings} == {"network_tls_failure", "network_connection_reset"}


def test_a_response_that_answered_contributes_nothing() -> None:
    observation = Observation(
        url="https://example.test/robots.txt",
        http=ResponseObservation(source="http", status=403),
    )

    assert diagnose_observed_errors(observation) == ()


def test_answered_distinguishes_an_unwelcome_answer_from_no_answer() -> None:
    assert answered(ResponseObservation(source="http", status=403)) is True
    assert answered(ResponseObservation(source="http", status=None)) is False
    assert answered(None) is False


# --------------------------------------------------------------------------- #
# When the probe may run
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("status", sorted(PROBEABLE_STATUSES))
def test_the_probe_runs_after_a_failure_with_no_answer(status: RetrievalStatus) -> None:
    assert should_probe(status) is True


@pytest.mark.parametrize(
    "status",
    sorted(set(RetrievalStatus) - PROBEABLE_STATUSES),
)
def test_the_probe_never_runs_after_an_answer(status: RetrievalStatus) -> None:
    """An allow-list, asserted over every status there is.

    The probe opens a TCP connection and a TLS handshake. After any answer from
    the origin — a 403, a challenge, a 404, a 500 — that is traffic the origin
    did not invite, asking a question it has already answered.
    """
    assert should_probe(status) is False


def test_a_refusal_is_never_probed() -> None:
    """Said separately because it is the one that matters: probing an origin
    that refused us is pushing on a closed door."""
    for status in (
        RetrievalStatus.CHALLENGE_DETECTED,
        RetrievalStatus.ACCESS_DENIED,
        RetrievalStatus.RATE_LIMITED,
    ):
        assert should_probe(status) is False


def test_a_dns_failure_is_probeable_but_not_escalatable() -> None:
    """The two rules answer different questions, and this is where they part.

    A probe *explains* a name that does not resolve; a second adapter would
    only fail at it again, through the same resolver.
    """
    assert should_probe(RetrievalStatus.DNS_FAILURE) is True
    assert may_escalate(RetrievalStatus.DNS_FAILURE) is False
    assert RetrievalStatus.DNS_FAILURE not in ESCALATABLE_STATUSES


def test_the_probeable_and_escalatable_sets_are_named_explicitly() -> None:
    """Widening either has to be a visible change in a diff."""
    assert {
        RetrievalStatus.DNS_FAILURE,
        RetrievalStatus.TLS_FAILURE,
        RetrievalStatus.CONNECTION_FAILURE,
        RetrievalStatus.TIMEOUT,
    } == PROBEABLE_STATUSES


def test_every_probeable_status_means_no_answer_arrived() -> None:
    """Stated as a property rather than a list: each of these is a failure the
    origin never got to decide about."""
    answers: Sequence[RetrievalStatus] = (
        RetrievalStatus.SUCCESS,
        RetrievalStatus.NOT_FOUND,
        RetrievalStatus.CLIENT_ERROR,
        RetrievalStatus.SERVER_ERROR,
        RetrievalStatus.CHALLENGE_DETECTED,
        RetrievalStatus.ACCESS_DENIED,
        RetrievalStatus.RATE_LIMITED,
        RetrievalStatus.INVALID_CONTENT,
    )
    assert not (set(answers) & PROBEABLE_STATUSES)
