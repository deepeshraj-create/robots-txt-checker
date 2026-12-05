"""The ladder, and the one edge it must not have.

The requirement this file exists for is AUDIT.md CF-31: after a challenge,
escalation is *impossible*. "Impossible" is a claim about every path, so it is
tested two ways — the pure rule is asserted over the whole ``RetrievalStatus``
enum, and the ladder is driven with a fake adapter that reports a refusal and
asked whether it moved on.

The fakes are deliberate. A real adapter would make this an integration test of
sockets and browsers, and what is under test here is a decision, not a
retrieval.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest

from robots_intel.application.inputs import plan_origins
from robots_intel.application.ports.retrieval import (
    AdapterAvailability,
    AdapterExecution,
    AdapterHealth,
    RobotsFetchRequest,
    TimingBreakdown,
)
from robots_intel.application.use_cases.retrieve_robots import (
    AdapterLadder,
    StopReason,
)
from robots_intel.domain.errors import AdapterUnavailableError
from robots_intel.domain.status import (
    ESCALATABLE_STATUSES,
    REFUSAL_STATUSES,
    TRANSIENT_STATUSES,
    AdapterName,
    RetrievalStatus,
    may_escalate,
)

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def fetch_request(origin: str = "https://example.test") -> RobotsFetchRequest:
    return RobotsFetchRequest(
        resource=plan_origins([origin]).resources[0],
        user_agent="RobotsIntelTest/1.0 (+https://example.invalid/bot)",
        timeout_seconds=5.0,
        max_bytes=512 * 1024,
        max_redirects=5,
        correlation_id="corr_ladder",
    )


@dataclass
class FakeAdapter:
    """An adapter that answers with a given status and counts its calls."""

    name: AdapterName
    status: RetrievalStatus
    usable: bool = True
    reason: str | None = None
    calls: list[str] = field(default_factory=list)

    async def availability(self) -> AdapterAvailability:
        return AdapterAvailability(
            adapter=self.name,
            installed=self.usable,
            browser_present=None if self.usable else False,
            reason=self.reason,
            install_hint="install it" if not self.usable else None,
        )

    async def health(self) -> AdapterHealth:  # pragma: no cover - the ladder never calls it
        return AdapterHealth(adapter=self.name, healthy=True, checked_at=NOW)

    async def fetch(self, request: RobotsFetchRequest) -> AdapterExecution:
        self.calls.append(request.resource.url)
        return AdapterExecution(
            adapter=self.name,
            adapter_version="test",
            profile=f"{self.name.value}-test",
            requested_url=request.resource.url,
            final_url=request.resource.url,
            started_at=NOW,
            finished_at=NOW,
            status=self.status,
            http_status=None,
            headers=(),
            redirect_chain=(),
            resolved_ips=(),
            timing=TimingBreakdown(ttfb_ms=None, total_ms=1.0),
            tls=None,
            body=None,
            validation=None,
        )

    async def aclose(self) -> None:  # pragma: no cover - nothing to close
        return


@dataclass
class FakeUnlaunchableAdapter(FakeAdapter):
    """Passes every install check, then fails to start.

    Camoufox on the development host, in miniature: the browser is installed,
    ``availability()`` says usable, and the launch raises. The distinction this
    exists to protect is that the origin was never contacted.
    """

    async def fetch(self, request: RobotsFetchRequest) -> AdapterExecution:
        self.calls.append(request.resource.url)
        raise AdapterUnavailableError(str(self.name), reason="the browser would not start")


# --------------------------------------------------------------------------- #
# The pure rule, over every status there is
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("status", list(REFUSAL_STATUSES))
def test_a_refusal_is_never_escalated(status: RetrievalStatus) -> None:
    """The origin answered, and the answer was no. ADR 0003 section 3."""
    assert may_escalate(status) is False


def test_every_status_is_non_escalatable_unless_listed() -> None:
    """An allow-list, asserted as one.

    A new ``RetrievalStatus`` must arrive non-escalatable, so that adding one
    cannot quietly widen the set of failures this system pushes past.
    """
    for status in RetrievalStatus:
        assert may_escalate(status) is (status in ESCALATABLE_STATUSES), status


def test_the_escalatable_set_is_exactly_the_no_answer_failures() -> None:
    """Named explicitly, so widening it has to be a visible change."""
    assert {
        RetrievalStatus.TIMEOUT,
        RetrievalStatus.CONNECTION_FAILURE,
        RetrievalStatus.TLS_FAILURE,
    } == ESCALATABLE_STATUSES


def test_there_is_only_one_way_to_ask_whether_a_status_escalates() -> None:
    """The rule must have exactly one implementation.

    ``RetrievalStatus`` used to carry ``is_refusal``, ``is_transient`` and
    ``may_escalate`` properties backed by their own frozensets, beside the
    module-level sets. The copies had drifted: the property's set also held
    ``INVALID_CONTENT``, which the documented rule excludes (decision 24,
    ``docs/LIMITATIONS.md`` section 3.4). Nothing called the properties, so
    nothing failed — but ``status.may_escalate`` is the spelling a reader
    reaches for first, and it answered more permissively than the ladder does.

    Asserted as the absence of an attribute, because that is what went wrong.
    """
    for name in ("is_refusal", "is_transient", "may_escalate"):
        assert not hasattr(RetrievalStatus.TIMEOUT, name), (
            f"RetrievalStatus.{name} is a second copy of a rule that already has one home in this module"
        )


def test_transient_is_a_different_question_from_escalatable() -> None:
    """Neither set contains the other, and the difference is the point.

    ``SERVER_ERROR`` is worth asking again later and not worth asking again now
    with a different client; ``TLS_FAILURE`` is the reverse.
    """
    assert RetrievalStatus.SERVER_ERROR in TRANSIENT_STATUSES
    assert RetrievalStatus.SERVER_ERROR not in ESCALATABLE_STATUSES
    assert RetrievalStatus.TLS_FAILURE in ESCALATABLE_STATUSES
    assert RetrievalStatus.TLS_FAILURE not in TRANSIENT_STATUSES


def test_a_refusal_is_never_transient() -> None:
    """Rate limiting is honoured by waiting out ``Retry-After``, not retrying."""
    assert not (REFUSAL_STATUSES & TRANSIENT_STATUSES)


@pytest.mark.parametrize(
    "status",
    [
        RetrievalStatus.DNS_FAILURE,
        RetrievalStatus.SERVER_ERROR,
        RetrievalStatus.NOT_FOUND,
        RetrievalStatus.BLOCKED_BY_POLICY,
        RetrievalStatus.TOO_MANY_REDIRECTS,
        RetrievalStatus.INVALID_CONTENT,
        RetrievalStatus.OVERSIZE,
        RetrievalStatus.SUCCESS,
    ],
)
def test_these_are_answers_or_unfixable_and_are_not_escalated(status: RetrievalStatus) -> None:
    """Each absence from the escalatable set is a judgement, not an oversight.

    A 500 is an answer; a name that does not resolve does not resolve for any
    client; a redirect limit and a blocked address are our own decisions.
    """
    assert may_escalate(status) is False


# --------------------------------------------------------------------------- #
# The ladder
# --------------------------------------------------------------------------- #


async def test_a_success_on_the_first_rung_tries_nothing_else() -> None:
    http = FakeAdapter(AdapterName.HTTP, RetrievalStatus.SUCCESS)
    curl = FakeAdapter(AdapterName.CURL_CFFI, RetrievalStatus.SUCCESS)
    outcome = await AdapterLadder([http, curl]).retrieve(fetch_request())

    assert outcome.chosen is not None
    assert outcome.chosen.adapter is AdapterName.HTTP
    assert outcome.escalated is False
    assert outcome.stop_reason == StopReason.CONCLUSIVE
    assert curl.calls == []


@pytest.mark.parametrize("refusal", list(REFUSAL_STATUSES))
async def test_the_ladder_stops_dead_on_a_refusal(refusal: RetrievalStatus) -> None:
    """CF-31, on the ladder rather than on the rule.

    The second rung exists, is usable, and is never asked. A ladder that
    escalated here would be a system that argues with a refusal.
    """
    http = FakeAdapter(AdapterName.HTTP, refusal)
    curl = FakeAdapter(AdapterName.CURL_CFFI, RetrievalStatus.SUCCESS)
    browser = FakeAdapter(AdapterName.PLAYWRIGHT, RetrievalStatus.SUCCESS)

    outcome = await AdapterLadder([http, curl, browser]).retrieve(fetch_request())

    assert outcome.chosen is not None
    assert outcome.chosen.status is refusal
    assert len(outcome.attempts) == 1
    assert curl.calls == []
    assert browser.calls == []
    assert outcome.stop_reason == StopReason.REFUSED


@pytest.mark.parametrize("failure", list(ESCALATABLE_STATUSES))
async def test_a_no_answer_failure_takes_the_next_rung(failure: RetrievalStatus) -> None:
    http = FakeAdapter(AdapterName.HTTP, failure)
    curl = FakeAdapter(AdapterName.CURL_CFFI, RetrievalStatus.SUCCESS)

    outcome = await AdapterLadder([http, curl]).retrieve(fetch_request())

    assert outcome.chosen is not None
    assert outcome.chosen.adapter is AdapterName.CURL_CFFI
    assert outcome.escalated is True
    assert len(curl.calls) == 1


async def test_every_attempt_is_kept_including_the_one_that_failed() -> None:
    """The failed attempt is the evidence for why a later rung was used."""
    http = FakeAdapter(AdapterName.HTTP, RetrievalStatus.TLS_FAILURE)
    curl = FakeAdapter(AdapterName.CURL_CFFI, RetrievalStatus.CONNECTION_FAILURE)
    browser = FakeAdapter(AdapterName.PLAYWRIGHT, RetrievalStatus.SUCCESS)

    outcome = await AdapterLadder([http, curl, browser]).retrieve(fetch_request())

    assert [attempt.adapter for attempt in outcome.attempts] == [
        AdapterName.HTTP,
        AdapterName.CURL_CFFI,
        AdapterName.PLAYWRIGHT,
    ]
    assert [attempt.status for attempt in outcome.attempts[:2]] == [
        RetrievalStatus.TLS_FAILURE,
        RetrievalStatus.CONNECTION_FAILURE,
    ]


async def test_when_every_rung_fails_the_last_answer_is_the_one_reported() -> None:
    """Inconclusive, and reported as such rather than as a success or a refusal."""
    http = FakeAdapter(AdapterName.HTTP, RetrievalStatus.TIMEOUT)
    curl = FakeAdapter(AdapterName.CURL_CFFI, RetrievalStatus.CONNECTION_FAILURE)

    outcome = await AdapterLadder([http, curl]).retrieve(fetch_request())

    assert outcome.stop_reason == StopReason.EXHAUSTED
    assert outcome.chosen is not None
    assert outcome.chosen.status is RetrievalStatus.CONNECTION_FAILURE
    assert outcome.status is RetrievalStatus.CONNECTION_FAILURE


async def test_an_unusable_rung_is_skipped_and_the_skip_is_reported() -> None:
    """ "Never tried because it is not installed" and "tried and refused" are
    different facts about a run, and conflating them would mislead."""
    http = FakeAdapter(AdapterName.HTTP, RetrievalStatus.TIMEOUT)
    camoufox = FakeAdapter(
        AdapterName.CAMOUFOX,
        RetrievalStatus.SUCCESS,
        usable=False,
        reason="no Camoufox build is installed",
    )

    outcome = await AdapterLadder([http, camoufox]).retrieve(fetch_request())

    assert camoufox.calls == []
    assert len(outcome.skipped) == 1
    assert outcome.skipped[0].adapter is AdapterName.CAMOUFOX
    assert outcome.skipped[0].reason == "no Camoufox build is installed"
    assert outcome.skipped[0].install_hint == "install it"


async def test_no_usable_adapter_is_reported_rather_than_raised() -> None:
    """A run with nothing installed is a reported fact, not a crash."""
    camoufox = FakeAdapter(AdapterName.CAMOUFOX, RetrievalStatus.SUCCESS, usable=False)

    outcome = await AdapterLadder([camoufox]).retrieve(fetch_request())

    assert outcome.chosen is None
    assert outcome.status is None
    assert outcome.attempts == ()
    assert outcome.stop_reason == StopReason.NONE_USABLE


async def test_availability_is_asked_once_per_ladder_not_once_per_origin() -> None:
    """``availability()`` can start a browser driver, and a run of fifty
    thousand origins must not pay for that fifty thousand times."""

    class CountingAdapter(FakeAdapter):
        checks: int = 0

        async def availability(self) -> AdapterAvailability:
            self.checks += 1
            return await super().availability()

    adapter = CountingAdapter(AdapterName.HTTP, RetrievalStatus.SUCCESS)
    ladder = AdapterLadder([adapter])
    for host in ("a.test", "b.test", "c.test"):
        await ladder.retrieve(fetch_request(f"https://{host}"))

    assert adapter.checks == 1
    assert len(adapter.calls) == 3


# --------------------------------------------------------------------------- #
# An adapter that cannot start is skipped, not blamed on the origin
# --------------------------------------------------------------------------- #


async def test_a_launch_failure_is_a_skipped_rung_and_not_an_attempt() -> None:
    """Recording it as an attempt would claim a network event that never
    happened. The first version of the browser adapter did exactly that, and
    reported Camoufox's launch failure as ``connection_failure`` — a sentence
    the fixture server's empty request log contradicted."""
    broken = FakeUnlaunchableAdapter(AdapterName.CAMOUFOX, RetrievalStatus.SUCCESS)
    ladder = AdapterLadder(
        adapters=[
            FakeAdapter(AdapterName.HTTP, RetrievalStatus.TIMEOUT),
            broken,
        ]
    )

    outcome = await ladder.retrieve(fetch_request())

    assert [attempt.adapter for attempt in outcome.attempts] == [AdapterName.HTTP]
    assert [skip.adapter for skip in outcome.skipped] == [AdapterName.CAMOUFOX]
    assert outcome.skipped[0].reason == "the browser would not start"
    assert outcome.chosen is not None
    assert outcome.chosen.adapter is AdapterName.HTTP


async def test_an_adapter_that_cannot_start_is_not_retried_for_every_origin() -> None:
    """A run of fifty thousand origins must not pay for fifty thousand failed
    browser launches. The ladder remembers the failure the way it remembers an
    unusable install."""
    broken = FakeUnlaunchableAdapter(AdapterName.CAMOUFOX, RetrievalStatus.SUCCESS)
    ladder = AdapterLadder(adapters=[FakeAdapter(AdapterName.HTTP, RetrievalStatus.TIMEOUT), broken])

    for _ in range(3):
        outcome = await ladder.retrieve(fetch_request())
        assert [skip.adapter for skip in outcome.skipped] == [AdapterName.CAMOUFOX]

    assert len(broken.calls) == 1, broken.calls


async def test_a_ladder_of_one_unlaunchable_rung_has_nothing_to_choose() -> None:
    broken = FakeUnlaunchableAdapter(AdapterName.CAMOUFOX, RetrievalStatus.SUCCESS)
    outcome = await AdapterLadder(adapters=[broken]).retrieve(fetch_request())

    assert outcome.chosen is None
    assert outcome.attempts == ()
    assert outcome.stop_reason == StopReason.NONE_USABLE
