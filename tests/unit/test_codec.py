"""The JSON codec must round-trip stored evidence exactly.

Stored evidence is the product of this system. If the codec loses a field, a
tuple becomes a list, or a byte is re-encoded, then a re-analysis months later
silently disagrees with the original report. These tests exist to make that
impossible rather than unlikely.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from robots_intel.application.ports.retrieval import (
    AdapterExecution,
    ContentValidation,
    RawBody,
    RedirectHop,
    TimingBreakdown,
    TlsInfo,
)
from robots_intel.domain.origins.models import DiscoveredHost, Origin, RobotsResourceRef
from robots_intel.domain.robots.models import (
    AnalysisWarning,
    EncodingReport,
    RobotsDirective,
    RobotsRule,
    UserAgentGroup,
)
from robots_intel.domain.status import (
    AdapterName,
    ContentValidity,
    DirectiveClass,
    DirectiveStanding,
    DiscoverySource,
    EolStyle,
    ResourceKind,
    RetrievalStatus,
    Severity,
    WarningCode,
)
from robots_intel.domain.urls.models import InputProvenance, RejectedInput
from robots_intel.infrastructure.persistence.codec import (
    CodecError,
    from_jsonable,
    to_jsonable,
)

NOW = datetime(2026, 12, 4, 22, 15, 30, tzinfo=UTC)


def roundtrip[T](value: T) -> T:
    """Encode, serialise, parse and decode — the full storage path."""
    encoded = json.loads(json.dumps(to_jsonable(value)))
    return from_jsonable(type(value), encoded)


# --------------------------------------------------------------------------- #
# Real domain objects
# --------------------------------------------------------------------------- #


def test_origin_roundtrips() -> None:
    origin = Origin(scheme="https", host="xn--bcher-kva.example", port=8443)
    restored = roundtrip(origin)
    assert restored == origin
    assert restored.robots_url == "https://xn--bcher-kva.example:8443/robots.txt"


def test_raw_bytes_survive_untouched() -> None:
    """The stored robots.txt must come back byte-identical, invalid UTF-8 included."""
    body = RawBody(
        content=b"User-agent: *\r\nDisallow: /caf\xe9\n\x00\xff",
        sha256="a" * 64,
        truncated=True,
        declared_length=999_999,
    )
    restored = roundtrip(body)
    assert restored.content == body.content
    assert restored == body


def test_a_full_adapter_execution_roundtrips() -> None:
    execution = AdapterExecution(
        adapter=AdapterName.HTTP,
        adapter_version="httpx/0.27.2",
        profile="default",
        requested_url="https://example.test/robots.txt",
        final_url="https://www.example.test/robots.txt",
        started_at=NOW,
        finished_at=NOW,
        status=RetrievalStatus.REDIRECTED_SUCCESS,
        http_status=200,
        headers=(("content-type", "text/plain"), ("server", "example")),
        redirect_chain=(
            RedirectHop(
                index=0,
                url="https://example.test/robots.txt",
                status=301,
                location="https://www.example.test/robots.txt",
                headers=(("location", "https://www.example.test/robots.txt"),),
                resolved_ip="203.0.113.7",
                elapsed_ms=12.5,
            ),
        ),
        resolved_ips=("203.0.113.7", "2001:db8::1"),
        timing=TimingBreakdown(dns_ms=1.0, connect_ms=2.0, tls_ms=3.0, ttfb_ms=4.0, total_ms=10.0),
        tls=TlsInfo(
            version="TLSv1.3",
            cipher="TLS_AES_128_GCM_SHA256",
            alpn="h2",
            subject_alt_names=("example.test", "www.example.test"),
        ),
        body=RawBody(content=b"User-agent: *\nAllow: /\n", sha256="b" * 64, truncated=False),
        validation=ContentValidation(
            validity=ContentValidity.VALID_ROBOTS,
            content_type="text/plain",
            declared_charset="utf-8",
            detected_charset="utf-8",
            looks_like_html=False,
            notes=("content-type agrees with the body",),
        ),
        aborted_requests=("https://example.test/favicon.ico",),
    )
    restored = roundtrip(execution)
    assert restored == execution
    assert restored.redirect_chain[0].resolved_ip == "203.0.113.7"
    assert restored.succeeded is True


def test_tuples_stay_tuples_not_lists() -> None:
    """Domain models are frozen and hashable; a list would break both."""
    restored = roundtrip(
        UserAgentGroup(
            index=0,
            start_line=1,
            tokens=("*", "googlebot"),
            rules=(
                RobotsRule(
                    line=2,
                    allow=False,
                    pattern="/admin",
                    normalized_pattern="/admin",
                    has_wildcard=False,
                    is_anchored=False,
                    specificity=6,
                ),
            ),
            crawl_delays=((3, "10"), (4, "bogus")),
        )
    )
    assert isinstance(restored.tokens, tuple)
    assert isinstance(restored.rules, tuple)
    assert isinstance(restored.crawl_delays, tuple)
    assert isinstance(restored.crawl_delays[0], tuple)
    assert restored.crawl_delays == ((3, "10"), (4, "bogus"))


def test_optional_nested_dataclasses_roundtrip() -> None:
    minimal = AdapterExecution(
        adapter=AdapterName.CURL_CFFI,
        adapter_version="curl_cffi/0.7.0",
        profile="chrome124",
        requested_url="https://example.test/robots.txt",
        final_url="https://example.test/robots.txt",
        started_at=NOW,
        finished_at=NOW,
        status=RetrievalStatus.TIMEOUT,
        http_status=None,
        headers=(),
        redirect_chain=(),
        resolved_ips=(),
        timing=TimingBreakdown(),
        tls=None,
        body=None,
        validation=None,
        error_class="ReadTimeout",
    )
    restored = roundtrip(minimal)
    assert restored == minimal
    assert restored.tls is None
    assert restored.body is None
    assert restored.succeeded is False


def test_nested_dataclass_inside_a_dataclass_roundtrips() -> None:
    reference = RobotsResourceRef(
        url="https://shop.example.test/robots.txt",
        origin=Origin(scheme="https", host="shop.example.test"),
        kind=ResourceKind.ADDITIONAL,
        provenance=InputProvenance(source="hosts.csv", original="shop.example.test", row=12, column="url"),
        discovered_from=DiscoveredHost(
            host="shop.example.test",
            source=DiscoverySource.CERTIFICATE_TRANSPARENCY,
            evidence="crt.sh id 123456",
            discovered_at=NOW,
            confidence=0.9,
        ),
        notes=("from a certificate SAN",),
    )
    restored = roundtrip(reference)
    assert restored == reference
    assert restored.is_fetchable_by_default is True


def test_enums_are_stored_by_value() -> None:
    """Stored as the value, so a member rename does not orphan old evidence."""
    encoded = to_jsonable(
        AnalysisWarning(
            code=WarningCode.CRAWL_DELAY_NOT_NUMERIC,
            severity=Severity.WARNING,
            message="Crawl-delay: soon",
            line=7,
        )
    )
    assert encoded["code"] == WarningCode.CRAWL_DELAY_NOT_NUMERIC.value
    assert encoded["severity"] == "warning"
    assert isinstance(encoded["code"], str)


def test_defaults_are_filled_when_a_field_is_absent() -> None:
    """Evidence written before a field existed still loads."""
    restored = from_jsonable(TimingBreakdown, {"total_ms": 5.0})
    assert restored == TimingBreakdown(total_ms=5.0)


def test_an_unknown_field_is_refused_rather_than_ignored() -> None:
    with pytest.raises(CodecError, match="has no field"):
        from_jsonable(TimingBreakdown, {"total_ms": 1.0, "warp_ms": 2.0})


def test_a_missing_required_field_is_refused() -> None:
    with pytest.raises(CodecError, match="missing required field"):
        from_jsonable(Origin, {"host": "example.test"})


# --------------------------------------------------------------------------- #
# Guardrails
# --------------------------------------------------------------------------- #


def test_a_naive_datetime_is_refused() -> None:
    """A naive timestamp cannot be compared across runs, so it is never stored."""
    with pytest.raises(CodecError, match="naive datetimes"):
        to_jsonable(datetime(2026, 12, 4, 22, 15, 30))  # noqa: DTZ001 - the point of the test


def test_an_unrepresentable_value_is_refused() -> None:
    with pytest.raises(CodecError, match="no JSON representation"):
        to_jsonable(object())


def test_a_non_string_mapping_key_is_refused() -> None:
    with pytest.raises(CodecError, match="string-keyed"):
        to_jsonable({1: "one"})


def test_a_null_for_a_required_field_is_refused() -> None:
    with pytest.raises(CodecError, match="non-optional"):
        from_jsonable(Origin, {"scheme": None, "host": "example.test", "port": None})


def test_a_wrong_scalar_type_is_refused() -> None:
    with pytest.raises(CodecError, match="expected str"):
        from_jsonable(Origin, {"scheme": 443, "host": "example.test", "port": None})


def test_a_boolean_is_not_accepted_as_a_number() -> None:
    with pytest.raises(CodecError, match="expected a number"):
        from_jsonable(TimingBreakdown, {"total_ms": True})


def test_an_ambiguous_union_is_refused_at_decode_time() -> None:
    @dataclasses.dataclass(frozen=True)
    class Ambiguous:
        value: int | str

    with pytest.raises(CodecError, match="unions of more than one value type"):
        from_jsonable(Ambiguous, {"value": 1})


def test_an_unknown_enum_value_is_refused() -> None:
    with pytest.raises(ValueError, match="is not a valid"):
        from_jsonable(Severity, "catastrophic")


def test_a_stored_datetime_without_a_timezone_is_refused() -> None:
    """Old evidence with a naive timestamp must fail loudly, not load wrong."""
    with pytest.raises(CodecError, match="no timezone"):
        from_jsonable(_Timestamped, {"when": "2026-12-04T22:15:30"})


def test_an_aware_stored_datetime_loads() -> None:
    restored = from_jsonable(_Timestamped, {"when": "2026-12-04T22:15:30+00:00"})
    assert restored.when == NOW


@dataclasses.dataclass(frozen=True)
class _Timestamped:
    when: datetime


# --------------------------------------------------------------------------- #
# Properties
# --------------------------------------------------------------------------- #


@given(
    scheme=st.sampled_from(["http", "https"]),
    host=st.text(
        alphabet="abcdefghijklmnopqrstuvwxyz0123456789-.",
        min_size=1,
        max_size=40,
    ),
    port=st.one_of(st.none(), st.integers(min_value=1, max_value=65535)),
)
def test_any_origin_roundtrips(scheme: str, host: str, port: int | None) -> None:
    origin = Origin(scheme=scheme, host=host, port=port)
    assert roundtrip(origin) == origin


@given(content=st.binary(max_size=4096), truncated=st.booleans())
def test_any_byte_string_roundtrips(content: bytes, truncated: bool) -> None:
    body = RawBody(content=content, sha256="c" * 64, truncated=truncated)
    assert roundtrip(body).content == content


@given(
    raw=st.text(max_size=200),
    line=st.integers(min_value=1, max_value=100_000),
    classification=st.sampled_from(list(DirectiveClass)),
)
def test_any_directive_roundtrips(raw: str, line: int, classification: DirectiveClass) -> None:
    directive = RobotsDirective(
        line=line,
        raw=raw,
        key=None,
        value="",
        comment=None,
        classification=classification,
        standing=DirectiveStanding.UNKNOWN,
    )
    assert roundtrip(directive) == directive


@given(
    encoding=st.sampled_from(["utf-8", "latin-1", "utf-16", "windows-1252"]),
    confidence=st.floats(min_value=0.0, max_value=1.0, allow_nan=False),
    had_bom=st.booleans(),
    lossy=st.booleans(),
)
def test_any_encoding_report_roundtrips(encoding: str, confidence: float, had_bom: bool, lossy: bool) -> None:
    report = EncodingReport(
        encoding=encoding,
        confidence=confidence,
        had_bom=had_bom,
        declared_charset=None,
        lossy=lossy,
        eol_style=EolStyle.LF,
        byte_length=1234,
        truncated=False,
    )
    assert roundtrip(report) == report


@given(
    code=st.text(min_size=1, max_size=40),
    reason=st.text(min_size=1, max_size=200),
    notes=st.lists(st.text(max_size=80), max_size=4),
)
def test_any_rejected_input_roundtrips(code: str, reason: str, notes: list[str]) -> None:
    rejected = RejectedInput(
        provenance=InputProvenance(source="text", original="??", row=None),
        code=code,
        reason=reason,
        notes=tuple(notes),
    )
    assert roundtrip(rejected) == rejected
