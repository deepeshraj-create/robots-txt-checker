"""The adapter ladder: try the cheap client first, and stop when told no.

Four adapters, in one fixed order — ``httpx``, ``curl_cffi``, Playwright,
Camoufox — from cheapest and plainest to most expensive. The ladder's whole
job is deciding when to take the next rung, and the answer is narrow on
purpose:

**Escalate only when the server gave no answer at all.** A timeout, a reset
connection, a TLS handshake that failed: those are technical incompatibilities
a different client can legitimately fix, and they are the only ones
(``domain.status.ESCALATABLE_STATUSES``).

**Stop on a refusal.** ``challenge_detected``, ``access_denied`` and
``rate_limited`` are answers. Trying a browser after one of them is not a
compatibility retry, it is asking the same question again in a different voice
until the answer changes — the thing this system does not do. The rule is an
allow-list in the domain and a test asserts each refusal status has no outgoing
edge (ADR 0003 §3, AUDIT.md CF-31).

**Stop on a success, and on an ordinary failure too.** A 404 is an answer, a
500 is an answer, an HTML body is an answer. None of them improves by being
asked again.

Every attempt is kept, not just the last one. The attempt that failed is the
evidence for why a later rung was used at all, and a report that showed only
the successful attempt would make the escalation invisible. That is also why
this module logs nothing: the application layer may not reach into
infrastructure, and ``LadderOutcome`` carries more than a log line could.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from robots_intel.application.ports.retrieval import (
    AdapterExecution,
    RetrievalAdapter,
    RobotsFetchRequest,
)
from robots_intel.domain.errors import AdapterLaunchError, AdapterSkippedError, AdapterUnavailableError
from robots_intel.domain.status import (
    REFUSAL_STATUSES,
    AdapterName,
    RetrievalStatus,
    may_escalate,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ["AdapterLadder", "LadderOutcome", "SkippedAdapter", "StopReason"]


@dataclass(frozen=True, slots=True)
class SkippedAdapter:
    """An adapter the ladder could not use, and why.

    A skip is reported rather than silent: "Camoufox was never tried because it
    is not installed" and "Camoufox was tried and refused" are different facts
    about a run, and a report that conflated them would be misleading.
    """

    adapter: AdapterName
    reason: str
    install_hint: str | None = None


class StopReason:
    """Why the ladder stopped, in words a report can print."""

    CONCLUSIVE = "the attempt produced a conclusive result"
    REFUSED = "the origin refused, and a refusal is not escalated past"
    EXHAUSTED = "every usable adapter was tried"
    NONE_USABLE = "no adapter in the ladder was usable"


@dataclass(frozen=True, slots=True)
class LadderOutcome:
    """Everything the ladder did, with the attempt that decided it named."""

    attempts: tuple[AdapterExecution, ...]
    skipped: tuple[SkippedAdapter, ...]
    stop_reason: str
    chosen: AdapterExecution | None = None

    @property
    def escalated(self) -> bool:
        return len(self.attempts) > 1

    @property
    def status(self) -> RetrievalStatus | None:
        return self.chosen.status if self.chosen is not None else None


@dataclass(slots=True)
class AdapterLadder:
    """Walks the rungs in order. Owns no adapter; it is given them."""

    adapters: Sequence[RetrievalAdapter]
    _checked: dict[AdapterName, SkippedAdapter | None] = field(default_factory=dict, repr=False)

    async def retrieve(self, request: RobotsFetchRequest) -> LadderOutcome:
        attempts: list[AdapterExecution] = []
        skipped: list[SkippedAdapter] = []

        for adapter in self.adapters:
            unusable = await self._unusable(adapter)
            if unusable is not None:
                skipped.append(unusable)
                continue

            try:
                execution = await adapter.fetch(request)
            except AdapterSkippedError as error:
                # Per request, and not remembered: a host missing from the
                # browser allow-list, or one browser crash, says nothing about
                # the next origin (CF-27, CF-28).
                skipped.append(SkippedAdapter(adapter=adapter.name, reason=error.reason))
                continue
            except AdapterUnavailableError as error:
                # Raised after ``availability()`` said yes: a browser that
                # passes every install check and then fails to start. Recorded
                # as a skip, and remembered, so a run of many origins does not
                # retry a browser that cannot launch once per origin. A launch
                # failure is remembered by the adapter instead, for the
                # configured time: remembering it here too would retire the rung
                # until the process restarts.
                unusable = SkippedAdapter(adapter=adapter.name, reason=error.reason)
                if not isinstance(error, AdapterLaunchError):
                    self._checked[adapter.name] = unusable
                skipped.append(unusable)
                continue
            attempts.append(execution)

            if not may_escalate(execution.status):
                return LadderOutcome(
                    attempts=tuple(attempts),
                    skipped=tuple(skipped),
                    stop_reason=_stop_reason(execution.status),
                    chosen=execution,
                )

        if not attempts:
            return LadderOutcome(
                attempts=(),
                skipped=tuple(skipped),
                stop_reason=StopReason.NONE_USABLE,
            )
        # Every rung gave an inconclusive technical failure. The last one is
        # the chosen attempt: it is the most capable client's answer, and the
        # earlier ones are kept as the evidence for why it was reached.
        return LadderOutcome(
            attempts=tuple(attempts),
            skipped=tuple(skipped),
            stop_reason=StopReason.EXHAUSTED,
            chosen=attempts[-1],
        )

    async def _unusable(self, adapter: RetrievalAdapter) -> SkippedAdapter | None:
        """Ask once per ladder, not once per origin.

        ``availability()`` can start a browser driver, and a run of fifty
        thousand origins must not pay for that fifty thousand times. An
        install does not appear halfway through a run.
        """
        if adapter.name in self._checked:
            return self._checked[adapter.name]

        availability = await adapter.availability()
        result = (
            None
            if availability.usable
            else SkippedAdapter(
                adapter=adapter.name,
                reason=availability.reason or "the adapter reported itself unusable",
                install_hint=availability.install_hint,
            )
        )
        self._checked[adapter.name] = result
        return result


def _stop_reason(status: RetrievalStatus) -> str:
    if status in REFUSAL_STATUSES:
        return StopReason.REFUSED
    return StopReason.CONCLUSIVE
