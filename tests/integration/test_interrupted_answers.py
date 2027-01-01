"""An answer whose body is cut off, stalls or times out is still an answer (ADR 0036, Bug A).

The defect: an origin that sent ``403 Forbidden`` and then dropped the connection,
or never sent the body it promised, was recorded as a connection failure or a
timeout with no HTTP status. Those escalate, so the next method was pointed at an
origin that had already refused.

Every case runs on every method with the same expectations, because a rule that
held for three of them would still let the fourth one escalate past a refusal.
"""

from __future__ import annotations

import pytest

from robots_intel.application.use_cases.retrieve_robots import AdapterLadder, StopReason
from robots_intel.domain.status import AdapterName, RetrievalStatus, may_escalate
from robots_intel.infrastructure.retrieval.browser import answer_in_call_log
from tests.fixtures.broken import BrokenServer, Reply, head
from tests.integration.rungs import EVERY_RUNG, request_for, rung
from tests.integration.test_browser_policy import CountingLimiter
from tests.unit.test_escalation import FakeAdapter

CHALLENGE = "cf-mitigated: challenge"

INTERRUPTIONS = {
    "cut mid-body": (b"partial", False),
    "cut right after the headers": (b"", False),
    "stalled mid-body": (b"partial", True),
    "stalled right after the headers": (b"", True),
}
ANSWERS = {
    "403": (head("403 Forbidden"), RetrievalStatus.ACCESS_DENIED, 403),
    "401": (head("401 Unauthorized"), RetrievalStatus.ACCESS_DENIED, 401),
    "403 challenge": (head("403 Forbidden", CHALLENGE), RetrievalStatus.CHALLENGE_DETECTED, 403),
    "429": (head("429 Too Many Requests", "Retry-After: 7"), RetrievalStatus.RATE_LIMITED, 429),
    "429 challenge": (head("429 Too Many Requests", CHALLENGE), RetrievalStatus.CHALLENGE_DETECTED, 429),
    "200 challenge": (head("200 OK", CHALLENGE), RetrievalStatus.CHALLENGE_DETECTED, 200),
    "404": (head("404 Not Found"), RetrievalStatus.NOT_FOUND, 404),
    "503": (head("503 Service Unavailable"), RetrievalStatus.SERVER_ERROR, 503),
}


class NotingLimiter(CountingLimiter):
    """Keeps the ``Retry-After`` it is told about."""

    waits: list[float]

    def note_retry_after(self, host: str, seconds: float) -> None:
        self.waits = [*getattr(self, "waits", []), seconds]


@pytest.mark.parametrize("interruption", INTERRUPTIONS)
@pytest.mark.parametrize("answer", ANSWERS)
@pytest.mark.parametrize("name", EVERY_RUNG)
async def test_the_status_line_decides_when_the_body_never_finishes(
    name: AdapterName, answer: str, interruption: str
) -> None:
    sent, expected, http_status = ANSWERS[answer]
    partial, hold = INTERRUPTIONS[interruption]
    with BrokenServer((Reply(sent + partial, hold=hold),)) as server:
        async with rung(name) as adapter:
            execution = await adapter.fetch(request_for(server.origin))

        assert execution.status is expected, execution.error_detail
        assert execution.http_status == http_status
        assert not may_escalate(execution.status)
        assert ("cf-mitigated", "challenge") in execution.headers or "challenge" not in answer
        assert execution.body is not None
        assert execution.body.truncated, "a partial body must never look whole"
        assert execution.validation is not None
        assert "the body was interrupted" in execution.validation.notes[0]
        assert set(server.paths) == {"/robots.txt"}


@pytest.mark.parametrize("hold", [False, True], ids=["cut", "stalled"])
@pytest.mark.parametrize("name", EVERY_RUNG)
async def test_the_ladder_stops_at_an_interrupted_refusal(name: AdapterName, hold: bool) -> None:
    """The consequence that matters: no second method is pointed at an origin that refused."""
    following = FakeAdapter(AdapterName.CAMOUFOX, RetrievalStatus.SUCCESS)
    with BrokenServer((Reply(head("403 Forbidden") + b"partial", hold=hold),)) as server:
        async with rung(name) as adapter:
            outcome = await AdapterLadder(adapters=[adapter, following]).retrieve(request_for(server.origin))

    assert outcome.stop_reason == StopReason.REFUSED
    assert len(outcome.attempts) == 1
    assert following.calls == []


@pytest.mark.parametrize("name", EVERY_RUNG)
async def test_retry_after_survives_the_interruption(name: AdapterName) -> None:
    limiter = NotingLimiter()
    sent = head("429 Too Many Requests", "Retry-After: 7")
    with BrokenServer((Reply(sent, hold=True),)) as server:
        async with rung(name, limiter=limiter) as adapter:
            await adapter.fetch(request_for(server.origin))
    assert limiter.waits == [7.0]


@pytest.mark.parametrize(
    ("hold", "expected"),
    [(False, RetrievalStatus.CONNECTION_FAILURE), (True, RetrievalStatus.TIMEOUT)],
    ids=["cut", "stalled"],
)
@pytest.mark.parametrize("name", EVERY_RUNG)
async def test_half_a_robots_txt_is_a_technical_failure_and_is_never_read(
    name: AdapterName, hold: bool, expected: RetrievalStatus
) -> None:
    """A 200 is no refusal, and its missing half may hold the ``Disallow``: the next method may try."""
    partial = b"User-agent: *\nAllow: /\n"
    chunked = b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nTransfer-Encoding: chunked\r\n\r\n"
    sent = chunked + f"{len(partial):x}\r\n".encode() + partial + b"\r\n"
    with BrokenServer((Reply(sent, hold=hold),)) as server:
        async with rung(name) as adapter:
            execution = await adapter.fetch(request_for(server.origin))

    assert execution.status is expected
    assert may_escalate(execution.status)
    assert execution.http_status == 200, "what did arrive is still on the record"
    assert execution.body is None, "a partial file must not be stored where it could be parsed"
    assert (execution.error_detail or "").startswith("HTTP 200 arrived, then its body was interrupted")


@pytest.mark.parametrize("name", [AdapterName.HTTP, AdapterName.CURL_CFFI])
async def test_half_an_html_page_is_still_not_a_robots_txt(name: AdapterName) -> None:
    """Only the streaming clients see a partial body. No second half makes markup a robots.txt."""
    with BrokenServer((Reply(head("200 OK") + b"<!doctype html><html><body>Sign in"),)) as server:
        async with rung(name) as adapter:
            execution = await adapter.fetch(request_for(server.origin))
    assert execution.status is RetrievalStatus.INVALID_CONTENT
    assert execution.http_status == 200


@pytest.mark.parametrize(
    ("hold", "expected"),
    [(False, RetrievalStatus.CONNECTION_FAILURE), (True, RetrievalStatus.TIMEOUT)],
    ids=["dropped", "silent"],
)
@pytest.mark.parametrize("name", EVERY_RUNG)
async def test_no_answer_is_still_no_answer(name: AdapterName, hold: bool, expected: RetrievalStatus) -> None:
    with BrokenServer((Reply(hold=hold),)) as server:
        async with rung(name) as adapter:
            execution = await adapter.fetch(request_for(server.origin))
    assert execution.status is expected
    assert execution.http_status is None
    assert execution.headers == ()


@pytest.mark.parametrize("name", EVERY_RUNG)
async def test_an_interrupted_redirect_is_followed_by_the_same_rules(name: AdapterName) -> None:
    """A redirect needs no body. Its target is still checked: a homepage is refused, unrequested."""
    with BrokenServer((Reply(head("302 Found", "Location: /") + b"partial"),)) as server:
        async with rung(name) as adapter:
            execution = await adapter.fetch(request_for(server.origin))
    assert execution.status is RetrievalStatus.BLOCKED_BY_POLICY
    assert set(server.paths) == {"/robots.txt"}


@pytest.mark.parametrize("status", ["403 Forbidden", "200 OK"])
@pytest.mark.parametrize("name", EVERY_RUNG)
async def test_an_interrupted_answer_leaks_no_cookie_value(name: AdapterName, status: str) -> None:
    """Playwright's error text lists the response headers, so it must not be stored as it is."""
    sent = head(status, "Set-Cookie: session=s3cretvalue; Path=/; HttpOnly")
    with BrokenServer((Reply(sent, hold=True),)) as server:
        async with rung(name) as adapter:
            execution = await adapter.fetch(request_for(server.origin))
    assert "set-cookie" in dict(execution.headers)
    assert "s3cretvalue" not in repr(execution)


# --------------------------------------------------------------------------- #
# Reading Playwright's call log, without a browser
# --------------------------------------------------------------------------- #

LOG = (
    "Route.fetch: Timeout 2000ms exceeded.\nCall log:\n"
    "  - \u2192 GET http://a.example/robots.txt\n    - user-agent: Bot/1.0\n"
)


def test_the_call_log_gives_the_status_and_headers_that_arrived() -> None:
    text = LOG + "  - \u2190 403 Forbidden\n    - cf-mitigated: challenge\n    - x-empty: \n"
    assert answer_in_call_log(RuntimeError(text)) == (
        403,
        (("cf-mitigated", "challenge"), ("x-empty", "")),
    )


@pytest.mark.parametrize(
    "text",
    [
        LOG,
        "Route.fetch: socket hang up",
        "a message that merely says \u2190 403 Forbidden",
        LOG + "    - x-note: \u2190 403 Forbidden\n",
    ],
    ids=["request only", "no log", "not in the log", "inside a header value"],
)
def test_nothing_is_invented_when_no_answer_arrived(text: str) -> None:
    assert answer_in_call_log(RuntimeError(text)) is None
