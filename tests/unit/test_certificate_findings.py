"""Reading a certificate, and the fixture matrix the legacy tests never had.

CF-11: validity window, hostname mismatch and issuer each produce their
finding from a fixture.

CF-12: handshake, protocol and ALPN reported, with no path anywhere that
disables verification or negotiates down to reach a server.

R-09 is the defect being closed: the legacy TLS diagnostics were verified
against **a self-signed certificate only** (`cloudflare-master-agent`'s own
test report, §8 of the audit). One fixture cannot distinguish "untrusted" from
"expired" from "wrong host", and those three have different causes and
different answers. The matrix here covers expired, not-yet-valid, wrong host,
wildcard-covered, wildcard-not-covered, no-SAN, self-signed and a broken chain.

Hostname matching is this tree's own code — ``ssl.match_hostname`` was removed
in Python 3.12 — so ``test_wildcards_match_exactly_one_label`` and the two
malformed-wildcard tests are load-bearing rather than decorative.
"""

from __future__ import annotations

from dataclasses import fields
from datetime import UTC, datetime, timedelta
from typing import Final

import pytest

from robots_intel.domain.diagnostics.certificates import (
    CHECK_THE_CLOCK,
    CHECK_THE_URL,
    EXPIRING_SOON,
    MODERN_TLS,
    NEVER_DISABLE,
    CertificateSummary,
    certificate_findings,
    hostname_matches,
    name_matches,
    tls_session_findings,
)
from robots_intel.domain.status import Confidence, EvidenceBasis, Severity

NOW: Final = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
HOST: Final = "example.test"


def summary(**kwargs: object) -> CertificateSummary:
    base: dict[str, object] = {
        "subject_common_name": HOST,
        "subject_alt_names": (HOST, f"www.{HOST}"),
        "issuer_common_name": "R11",
        "issuer_organization": "Let's Encrypt",
        "not_before": NOW - timedelta(days=30),
        "not_after": NOW + timedelta(days=60),
    }
    base.update(kwargs)
    return CertificateSummary(**base)  # type: ignore[arg-type]


def codes(**kwargs: object) -> set[str]:
    found = certificate_findings(summary(**kwargs), host=HOST, now=NOW)
    return {finding.code for finding in found}


# --------------------------------------------------------------------------- #
# A summary is a summary
# --------------------------------------------------------------------------- #


def test_the_summary_has_no_field_that_could_hold_the_certificate() -> None:
    """The promise the legacy module made in a comment, asserted here.

    A summary able to carry DER or a public key would put the whole certificate
    into every stored report and every log line that echoed one.
    """
    names = {field.name for field in fields(CertificateSummary)}

    for forbidden in ("der", "pem", "raw", "public_key", "private_key", "certificate", "chain"):
        assert forbidden not in names

    assert "fingerprint_sha256" in names, "a digest identifies one without storing it"


def test_the_issuer_shown_to_a_human_prefers_the_organisation() -> None:
    assert summary().issuer == "Let's Encrypt"
    assert summary(issuer_organization=None).issuer == "R11"


def test_no_certificate_produces_no_findings() -> None:
    assert certificate_findings(None, host=HOST, now=NOW) == ()


# --------------------------------------------------------------------------- #
# CF-11 — the validity window
# --------------------------------------------------------------------------- #


def test_a_healthy_certificate_produces_nothing_to_report() -> None:
    assert codes() == set()


def test_an_expired_certificate_is_a_finding() -> None:
    found = certificate_findings(summary(not_after=NOW - timedelta(days=3)), host=HOST, now=NOW)

    expired = next(f for f in found if f.code == "certificate_expired")
    assert expired.severity is Severity.ERROR
    assert expired.confidence is Confidence.CONFIRMED, "a date is a date"
    assert expired.basis is EvidenceBasis.TLS_CERTIFICATE
    assert "3 days ago" in expired.evidence
    assert expired.remediation == NEVER_DISABLE


def test_a_certificate_that_expires_today_is_already_expired() -> None:
    """The boundary, chosen deliberately: ``not_after <= now`` is expired.

    Reporting it as "expires soon" on the last day would tell an operator
    nothing is wrong at the moment retrieval starts failing.
    """
    assert "certificate_expired" in codes(not_after=NOW)


def test_a_certificate_expiring_soon_is_a_warning_and_not_an_error() -> None:
    found = certificate_findings(summary(not_after=NOW + timedelta(days=5)), host=HOST, now=NOW)

    expiring = next(f for f in found if f.code == "certificate_expiring")
    assert expiring.severity is Severity.WARNING
    assert "5 days left" in expiring.evidence
    assert "Nothing is wrong yet" in expiring.summary


def test_the_expiring_threshold_is_exactly_fourteen_days() -> None:
    assert timedelta(days=14) == EXPIRING_SOON
    assert "certificate_expiring" not in codes(not_after=NOW + timedelta(days=15))
    assert "certificate_expiring" in codes(not_after=NOW + timedelta(days=13))


def test_a_certificate_not_yet_valid_blames_our_clock_first() -> None:
    """Which way round to point matters. A site serving a certificate from the
    future is far less likely than our own clock being wrong."""
    found = certificate_findings(summary(not_before=NOW + timedelta(days=2)), host=HOST, now=NOW)

    not_yet = next(f for f in found if f.code == "certificate_not_yet_valid")
    assert not_yet.remediation == CHECK_THE_CLOCK
    assert "our own clock" in not_yet.summary


def test_a_certificate_with_no_dates_reports_nothing_about_dates() -> None:
    assert codes(not_before=None, not_after=None) == set()


# --------------------------------------------------------------------------- #
# CF-11 — hostname matching, this tree's own implementation
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("host", "pattern", "matches"),
    [
        ("example.test", "example.test", True),
        ("EXAMPLE.TEST", "example.test", True),
        ("example.test.", "example.test", True),
        ("example.test", "other.test", False),
        ("a.example.test", "*.example.test", True),
        ("a.example.test", "*.EXAMPLE.test", True),
        # One label, no more and no fewer.
        ("example.test", "*.example.test", False),
        ("a.b.example.test", "*.example.test", False),
        # Malformed wildcards match nothing.
        ("a.example.test", "a*.example.test", False),
        ("ab.example.test", "a*.example.test", False),
        ("a.b.example.test", "*.*.example.test", False),
        ("a.b.example.test", "a.*.example.test", False),
        ("anything.test", "*.test", False),
        ("anything", "*", False),
        ("example.test", "", False),
        ("", "example.test", False),
    ],
)
def test_wildcards_match_exactly_one_label(host: str, pattern: str, matches: bool) -> None:
    """RFC 6125 §6.4.3, implemented here because Python removed
    ``ssl.match_hostname`` in 3.12.

    ``*.test`` and a bare ``*`` are the ones worth reading twice: a permissive
    reading of either makes one certificate cover a whole suffix, or the
    internet.
    """
    assert name_matches(host, pattern) is matches


def test_a_wrong_host_is_a_finding_that_names_both_sides() -> None:
    found = certificate_findings(
        summary(subject_alt_names=("other.test", "www.other.test")), host=HOST, now=NOW
    )

    mismatch = next(f for f in found if f.code == "certificate_hostname_mismatch")
    assert HOST in mismatch.evidence
    assert "other.test" in mismatch.evidence
    assert mismatch.remediation == CHECK_THE_URL
    assert "www against the bare domain" in CHECK_THE_URL


def test_a_wildcard_certificate_covers_its_subdomain() -> None:
    found = certificate_findings(
        summary(subject_alt_names=("*.example.test",)), host="a.example.test", now=NOW
    )

    assert {f.code for f in found} == set()


def test_a_wildcard_certificate_does_not_cover_the_bare_domain() -> None:
    """The mistake that produces a real, confusing outage: ``*.example.test``
    is not a certificate for ``example.test``."""
    found = certificate_findings(summary(subject_alt_names=("*.example.test",)), host="example.test", now=NOW)

    assert "certificate_hostname_mismatch" in {f.code for f in found}


def test_the_common_name_is_used_only_when_there_are_no_sans() -> None:
    """What browsers settled on. A certificate with SANs that do not cover the
    host does not get a second chance from its CN.
    """
    no_sans = summary(subject_alt_names=(), subject_common_name=HOST)
    assert hostname_matches(HOST, no_sans) is True

    wrong_sans = summary(subject_alt_names=("other.test",), subject_common_name=HOST)
    assert hostname_matches(HOST, wrong_sans) is False


def test_a_certificate_with_neither_sans_nor_a_common_name_covers_nothing() -> None:
    assert hostname_matches(HOST, summary(subject_alt_names=(), subject_common_name=None)) is False


# --------------------------------------------------------------------------- #
# CF-11 — who issued it
# --------------------------------------------------------------------------- #


def test_a_self_signed_certificate_is_indicated_not_confirmed_untrusted() -> None:
    """The one fixture the legacy tests had (R-09).

    "Self-issued" is a fact read off the certificate; "therefore untrusted" is
    an inference, because an operator may legitimately have added that CA.
    """
    found = certificate_findings(
        summary(self_signed=True, issuer_organization=None, issuer_common_name=HOST),
        host=HOST,
        now=NOW,
        verified=False,
        verification_error="self signed certificate",
    )

    self_signed = next(f for f in found if f.code == "certificate_self_signed")
    assert self_signed.confidence is Confidence.INDICATED
    assert self_signed.remediation == NEVER_DISABLE
    assert "do not add this certificate to a trust store" in NEVER_DISABLE.lower()


@pytest.mark.parametrize(
    ("kwargs", "explained_by"),
    [
        ({"self_signed": True}, "certificate_self_signed"),
        ({"not_after": NOW - timedelta(days=1)}, "certificate_expired"),
        ({"not_before": NOW + timedelta(days=1)}, "certificate_not_yet_valid"),
        ({"subject_alt_names": ("other.test",)}, "certificate_hostname_mismatch"),
    ],
)
def test_a_specific_cause_is_not_also_reported_as_a_broken_chain(
    kwargs: dict[str, object], explained_by: str
) -> None:
    """One cause, one finding.

    Every certificate in this list is *also* unverified — OpenSSL refuses all
    four — so a naive reading would add ``certificate_chain_untrusted`` to each.
    Both findings would be true, and the pair reads as two problems: an
    operator with an expired certificate would go looking for an intercepting
    proxy that is not there.

    ``certificate_chain_untrusted`` is for "refused, and the certificate itself
    looks fine", which is the signature of a missing intermediate or a private
    CA. The integration test for the probe found this
    (``test_the_four_failures_are_told_apart``): four fixtures must give four
    distinct answers, and this branch made two of them overlap.
    """
    found = certificate_findings(
        summary(**kwargs), host=HOST, now=NOW, verified=False, verification_error="x"
    )
    codes = {f.code for f in found}

    assert explained_by in codes
    assert "certificate_chain_untrusted" not in codes


def test_an_unexplained_refusal_is_a_broken_chain() -> None:
    """The other side of the rule: a healthy-looking certificate that OpenSSL
    still refuses is the case the generic finding exists for."""
    found = certificate_findings(summary(), host=HOST, now=NOW, verified=False, verification_error="x")

    assert {f.code for f in found} == {"certificate_chain_untrusted"}


def test_a_broken_chain_suggests_looking_for_an_intercepting_proxy() -> None:
    """R-09's second fixture, which the legacy suite had no case for: a
    perfectly valid certificate whose chain this client cannot build."""
    found = certificate_findings(
        summary(),
        host=HOST,
        now=NOW,
        verified=False,
        verification_error="unable to get local issuer certificate",
    )

    chain = next(f for f in found if f.code == "certificate_chain_untrusted")
    assert chain.confidence is Confidence.INDICATED
    assert "intercepting" in (chain.remediation or "")
    assert "unable to get local issuer" in chain.evidence


def test_a_verification_failure_with_no_reason_still_reports_one() -> None:
    found = certificate_findings(summary(), host=HOST, now=NOW, verified=False)

    chain = next(f for f in found if f.code == "certificate_chain_untrusted")
    assert "no reason given" in chain.evidence


def test_a_long_verification_error_is_bounded() -> None:
    found = certificate_findings(
        summary(), host=HOST, now=NOW, verified=False, verification_error="e" * 5_000
    )

    assert len(next(f for f in found if f.code == "certificate_chain_untrusted").evidence) < 300


def test_several_problems_are_all_reported() -> None:
    """Expired *and* for the wrong host is a real combination, and an operator
    fixing only the one we chose to mention would be back tomorrow."""
    found = codes(
        not_after=NOW - timedelta(days=1),
        subject_alt_names=("other.test",),
    )

    assert found == {"certificate_expired", "certificate_hostname_mismatch"}


# --------------------------------------------------------------------------- #
# CF-12 — the session, and what is never done to reach a server
# --------------------------------------------------------------------------- #


def test_a_verified_modern_session_says_tls_is_not_the_problem() -> None:
    found = tls_session_findings(negotiated_version="TLSv1.3", alpn="h2", verified=True)

    ok = next(f for f in found if f.code == "tls_verified")
    assert ok.severity is Severity.INFO
    assert "not a TLS problem" in ok.summary
    assert "ALPN h2" in ok.evidence


@pytest.mark.parametrize("version", ["TLSv1", "TLSv1.1", "SSLv3"])
def test_an_outdated_protocol_is_reported_and_not_worked_around(version: str) -> None:
    found = tls_session_findings(negotiated_version=version, alpn=None, verified=True)

    outdated = next(f for f in found if f.code == "tls_outdated_protocol")
    assert outdated.severity is Severity.WARNING
    assert "not worked around" in outdated.summary
    assert "does not offer a weaker protocol" in outdated.summary


@pytest.mark.parametrize("version", sorted(MODERN_TLS))
def test_a_modern_protocol_is_not_reported_as_outdated(version: str) -> None:
    found = tls_session_findings(negotiated_version=version, alpn="http/1.1", verified=True)

    assert "tls_outdated_protocol" not in {f.code for f in found}


def test_an_unverified_session_is_never_reported_as_verified() -> None:
    """``tls_verified`` is the finding a reader will use to rule TLS out. It
    must not appear when OpenSSL refused the chain."""
    found = tls_session_findings(negotiated_version="TLSv1.3", alpn="h2", verified=False)

    assert "tls_verified" not in {f.code for f in found}


def test_a_session_that_never_happened_reports_nothing() -> None:
    assert tls_session_findings(negotiated_version=None, alpn=None, verified=False) == ()
    assert tls_session_findings(negotiated_version=None, alpn=None, verified=True) == ()


def test_no_remediation_in_this_module_proposes_weakening_a_check() -> None:
    """CF-12's own assertion: no "disable verification" path exists, in the
    code or in the advice."""
    everything = certificate_findings(
        summary(self_signed=True, not_after=NOW - timedelta(days=1), subject_alt_names=()),
        host="other.test",
        now=NOW,
        verified=False,
        verification_error="self signed",
    ) + tls_session_findings(negotiated_version="TLSv1", alpn=None, verified=False)

    advice = " ".join(f.remediation or "" for f in everything).lower()
    for forbidden in (
        "insecure",
        "rejectunauthorized",
        "verify=false",
        "cert_none",
        "--no-check-certificate",
        "skip verification",
    ):
        assert forbidden not in advice
    assert "do not disable certificate verification" in advice
