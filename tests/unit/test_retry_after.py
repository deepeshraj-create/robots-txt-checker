"""``Retry-After``, in every form a server actually sends it — CF-18.

The legacy parser (``detector.js`` ``parseRetryAfter``) accepted delta-seconds
and gated the date form on ``/^[A-Za-z]{3},\\s/``, which admits IMF-fixdate and
rejects the two obsolete formats RFC 9110 section 5.6.7 says a recipient
**must** accept. This file is the proof that the Python parser takes all three,
and the reason it matters is in the first test: rejecting the header is the
*impolite* outcome, because a rejected header means no wait was recorded.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from robots_intel.domain.diagnostics.http_headers import (
    RETRY_AFTER_SANE_LIMIT,
    parse_retry_after,
)
from robots_intel.infrastructure.retrieval.evidence import retry_after_seconds

NOW = datetime(2026, 10, 21, 7, 28, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0", 0.0),
        ("1", 1.0),
        ("120", 120.0),
        ("  600  ", 600.0),
        ("86400", 86400.0),
    ],
)
def test_delta_seconds_is_read_as_a_number_of_seconds(value: str, expected: float) -> None:
    assert parse_retry_after(value, now=NOW) == expected


@pytest.mark.parametrize(
    ("form", "value"),
    [
        ("IMF-fixdate", "Wed, 21 Oct 2026 07:33:00 GMT"),
        ("RFC 850", "Wednesday, 21-Oct-26 07:33:00 GMT"),
        ("asctime", "Wed Oct 21 07:33:00 2026"),
    ],
)
def test_all_three_http_date_forms_are_accepted(form: str, value: str) -> None:
    """RFC 9110 section 5.6.7 requires a recipient to accept all three.

    The legacy regex gate admitted only the first: ``Wednesday,`` has six
    letters before the comma and ``Wed Oct`` has no comma at all, so two of the
    three returned ``null`` and the wait was silently dropped.
    """
    assert parse_retry_after(value, now=NOW) == pytest.approx(300.0), f"{form} was not read"


def test_a_date_already_past_means_no_further_wait_rather_than_an_unusable_header() -> None:
    """Zero and ``None`` are different answers and both are used.

    ``0.0`` is "the instant the server named has arrived"; ``None`` is "the
    header could not be read, so our own interval applies". A parser that
    returned ``None`` for a past date would make the two indistinguishable.
    """
    past = "Wed, 21 Oct 2026 07:00:00 GMT"
    assert parse_retry_after(past, now=NOW) == 0.0
    assert parse_retry_after("rubbish", now=NOW) is None


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "   ",
        "rubbish",
        "-5",
        "1.5",
        "120 seconds",
        "soon",
        "Mon, 32 Oct 2026 07:28:00 GMT",
        "Wed, 21 Oct 20X6 07:28:00 GMT",
    ],
)
def test_an_unusable_value_is_reported_as_unusable(value: str | None) -> None:
    """Including ``32 Oct``, which parses as a shape and cannot exist as a date,
    and ``-5``, which is a number and is not delta-seconds."""
    assert parse_retry_after(value, now=NOW) is None


def test_the_parse_does_not_cap_what_the_header_asked_for() -> None:
    """A parser that shortened the wait would make the limiter impolite.

    The bound belongs to the limiter (``max_retry_after_seconds``), which is
    the component that can also decide to stop instead. Here the number comes
    back whole, and :data:`RETRY_AFTER_SANE_LIMIT` only decides when a human is
    told that the two numbers will differ.
    """
    a_week = int(timedelta(days=7).total_seconds())
    parsed = parse_retry_after(str(a_week), now=NOW)
    assert parsed == float(a_week)
    assert parsed is not None
    assert parsed > RETRY_AFTER_SANE_LIMIT


def test_a_date_without_a_zone_is_read_as_gmt() -> None:
    """RFC 9110 section 5.6.7: every HTTP date is GMT. The asctime form has no
    zone at all, so reading a naive date as anything else would make that whole
    form wrong."""
    assert parse_retry_after("Wed, 21 Oct 2026 07:33:00", now=NOW) == pytest.approx(300.0)


def test_now_is_a_parameter_because_the_domain_has_no_clock() -> None:
    """The same header gives different answers at different instants, and the
    difference is the caller's to supply."""
    value = "Wed, 21 Oct 2026 08:28:00 GMT"
    assert parse_retry_after(value, now=NOW) == pytest.approx(3600.0)
    assert parse_retry_after(value, now=NOW + timedelta(minutes=30)) == pytest.approx(1800.0)


# --------------------------------------------------------------------------- #
# The adapters' helper delegates to the domain parser


def test_the_adapter_helper_reads_an_http_date() -> None:
    """CF-18 in the adapters, not only in the domain.

    ``evidence.retry_after_seconds`` used to read delta-seconds only, so every
    adapter dropped an HTTP-date ``Retry-After`` on the floor and the limiter
    recorded no wait. It now delegates to ``parse_retry_after``.
    """
    later = NOW + timedelta(seconds=90)
    header = later.strftime("%a, %d %b %Y %H:%M:%S GMT")

    assert retry_after_seconds(header, now=NOW) == pytest.approx(90.0)
    assert retry_after_seconds("Thursday, 21-Oct-26 07:29:30 GMT", now=NOW) == pytest.approx(90.0)
    assert retry_after_seconds("45", now=NOW) == 45.0
    assert retry_after_seconds(None, now=NOW) is None
    assert retry_after_seconds("soon", now=NOW) is None
