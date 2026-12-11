"""The retrieval axis for a challenged answer, whatever its status code.

The Master Agent's defect catalogue (``domain/diagnostics/defects.py``) names three ways a
client mishandles a confirmed challenge: classifying it by its status code
(``MISSING_CHALLENGE_HEADER_DETECTION``), parsing it as content
(``CHALLENGE_PARSED_AS_CONTENT``) and reading it as an absent file
(``CHALLENGE_TREATED_AS_MISSING_ROBOTS``). ``classify_outcome`` used to look for a challenge
only on 403, 429 and 503, so the last two were live in this tree: a 404 carrying
``cf-mitigated: challenge`` became ``NOT_FOUND`` — full allow under RFC 9309 — and a 200
challenge page became ``INVALID_CONTENT``. These tests are the catalogue's own patch tests.

``cf-mitigated: challenge`` confirms at any status. A forged one can only make this system
stop, which is the safe direction (CLAUDE.md, "Confirmation discipline"). Body markers alone
still confirm nothing outside 403/429/503: a real robots.txt behind Cloudflare commonly
contains ``Disallow: /cdn-cgi/challenge-platform/``.
"""

from __future__ import annotations

import pytest

from robots_intel.domain.robots.validation import classify_content
from robots_intel.domain.status import RetrievalStatus
from robots_intel.infrastructure.retrieval.evidence import (
    classify_outcome,
    confirmed_challenge,
    detect_challenge,
    digest_body,
)

CHALLENGE_PAGE = (
    b"<!DOCTYPE html><html><head><title>Just a moment...</title></head>"
    b"<body><script>window._cf_chl_opt={}</script>__cf_chl_</body></html>"
)
CLOUDFLARE_ROBOTS = b"User-agent: *\nDisallow: /cdn-cgi/challenge-platform/\nDisallow: /private/\n"
CONFIRMED = (("cf-mitigated", "challenge"), ("content-type", "text/html"))
HTML = (("content-type", "text/html"),)
TEXT = (("content-type", "text/plain"),)


def outcome(status: int, headers: tuple[tuple[str, str], ...], body: bytes) -> RetrievalStatus:
    content_type = dict(headers).get("content-type")
    return classify_outcome(
        status,
        classify_content(body, content_type),
        digest_body(body, truncated=False, declared_length=len(body)),
        challenge=detect_challenge(headers, body),
        confirmed=confirmed_challenge(headers),
    )


@pytest.mark.parametrize("status", [200, 404, 410, 403, 429, 503, 500, 401])
def test_the_confirming_header_is_a_challenge_at_any_status(status: int) -> None:
    assert outcome(status, CONFIRMED, CHALLENGE_PAGE) is RetrievalStatus.CHALLENGE_DETECTED


def test_a_challenged_404_is_never_read_as_an_absent_file() -> None:
    """CHALLENGE_TREATED_AS_MISSING_ROBOTS: a refusal must not become full allow."""
    assert outcome(404, CONFIRMED, CHALLENGE_PAGE) is not RetrievalStatus.NOT_FOUND


def test_a_200_challenge_page_is_neither_a_success_nor_mere_invalid_content() -> None:
    """CHALLENGE_PARSED_AS_CONTENT: the challenge is named, and nothing is parsed as rules."""
    assert outcome(200, CONFIRMED, CHALLENGE_PAGE) is RetrievalStatus.CHALLENGE_DETECTED


def test_the_header_is_read_as_a_token_list_in_any_case() -> None:
    assert confirmed_challenge((("CF-Mitigated", "Challenge, other"),)) == "Challenge, other"


@pytest.mark.parametrize("value", ["", "block", "managed", "challenged"])
def test_another_value_of_the_header_confirms_nothing(value: str) -> None:
    assert confirmed_challenge((("cf-mitigated", value),)) is None


def test_a_real_cloudflare_robots_txt_is_still_a_success() -> None:
    """The marker text inside a real file is a rule, not a challenge."""
    assert outcome(200, TEXT, CLOUDFLARE_ROBOTS) is RetrievalStatus.SUCCESS


def test_a_200_challenge_page_without_the_header_is_invalid_content_not_success() -> None:
    """Body markers alone do not confirm at 200, but HTML is never a robots.txt."""
    assert outcome(200, HTML, CHALLENGE_PAGE) is RetrievalStatus.INVALID_CONTENT


def test_a_404_with_challenge_looking_text_and_no_header_is_still_not_found() -> None:
    """A themed error page: without the header there is no challenge to report."""
    assert outcome(404, HTML, CHALLENGE_PAGE) is RetrievalStatus.NOT_FOUND


def test_a_bare_403_stays_access_denied() -> None:
    assert outcome(403, HTML, b"<html><body>Forbidden</body></html>") is RetrievalStatus.ACCESS_DENIED


def test_a_403_with_challenge_markers_but_no_header_is_still_a_challenge() -> None:
    """Unchanged: on a refusal status the body markers keep classifying as before."""
    assert outcome(403, HTML, CHALLENGE_PAGE) is RetrievalStatus.CHALLENGE_DETECTED


@pytest.mark.parametrize(
    ("headers", "body", "expected"),
    [
        (HTML, b"<html><body>Home</body></html>", RetrievalStatus.INVALID_CONTENT),
        (TEXT, b"", RetrievalStatus.SUCCESS),
        (TEXT, b"User-agent: *\nDisallow:\n", RetrievalStatus.SUCCESS),
    ],
)
def test_ordinary_answers_are_unchanged(
    headers: tuple[tuple[str, str], ...], body: bytes, expected: RetrievalStatus
) -> None:
    assert outcome(200, headers, body) is expected
