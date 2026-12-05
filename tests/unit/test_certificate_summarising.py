"""Turning DER bytes into a summary, including when they are not a certificate.

The probe's job is to explain failures, so its own failure paths matter more
than most: a diagnostic module that raises on a malformed input has nothing to
report at the moment it is most needed. These were found uncovered at 88% after
Stage 6b's integration tests passed.

``_summarize`` is private, and tested directly on purpose. Reaching these
branches through a real handshake would mean a server that presents a
deliberately corrupt certificate, which is a lot of machinery to exercise one
``except``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from robots_intel.infrastructure.network.probe import _summarize

pytest.importorskip("cryptography")

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def certificate_without_sans() -> bytes:
    """A certificate with no ``subjectAltName`` extension at all.

    Rare now and not generatable with ``trustme``, which always adds one — but
    it is the shape every certificate had before SANs became mandatory, and the
    reason ``hostname_matches`` falls back to the common name.
    """
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "legacy.test")])
    now = datetime.now(UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
    )
    return builder.sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.DER)


def test_no_bytes_is_no_certificate() -> None:
    """Distinct from "something unreadable": the server presented nothing."""
    assert _summarize(None) is None
    assert _summarize(b"") is None


def test_bytes_that_are_not_a_certificate_still_get_a_fingerprint() -> None:
    """ "The server presented something unreadable" is a real finding, and a
    different one from "the server presented nothing".

    The fingerprint is what makes it actionable: the same garbage seen twice is
    a server consistently misconfigured, not a transient corruption.
    """
    summary = _summarize(b"this is not a certificate")

    assert summary is not None
    assert summary.fingerprint_sha256 is not None
    assert len(summary.fingerprint_sha256) == 64
    assert summary.subject_common_name is None
    assert summary.subject_alt_names == ()
    assert summary.not_after is None, "no dates, so nothing is reported as expired"


def test_a_truncated_certificate_does_not_raise() -> None:
    """A real possibility on a connection cut mid-handshake."""
    valid = certificate_without_sans()
    summary = _summarize(valid[: len(valid) // 2])

    assert summary is not None
    assert summary.subject_common_name is None


def test_a_certificate_with_no_san_extension_is_read_from_its_subject() -> None:
    summary = _summarize(certificate_without_sans())

    assert summary is not None
    assert summary.subject_alt_names == ()
    assert summary.subject_common_name == "legacy.test"
    assert summary.self_signed is True
    assert summary.not_before is not None
    assert summary.not_after is not None


def test_the_summary_never_carries_the_bytes_it_parsed() -> None:
    """Stated against a real certificate, not only against the dataclass's
    field list: nothing in the returned object equals the input."""
    der = certificate_without_sans()
    summary = _summarize(der)

    assert summary is not None
    for value in vars(summary).values() if hasattr(summary, "__dict__") else ():
        assert value != der
    assert der.hex() not in repr(summary)
