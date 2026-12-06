"""Rebuild one origin's diagnosis from what the run stored. CF-43.

The legacy ``reports.js`` built reports from stored records on demand, so
deleting a record deleted its report; this keeps that property and makes it
structural. Nothing about a diagnosis is stored. The attempts are, and a
diagnosis is a pure function of them, so asking for the report recomputes it
— and once the run's rows are gone, there is nothing to recompute from and the
answer is ``None``.

**Passive only.** A report never re-runs the network probe or the
IP-information lookup: the first would be a new connection to the origin made
because somebody opened a report, and the second a new request to a third
party. Both are recorded as skipped, with that reason.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from robots_intel.application.ports.repositories import AttemptRecord, UnitOfWork
from robots_intel.application.use_cases.diagnose_retrieval import (
    RetrievalDiagnosis,
    observation_from_attempts,
)
from robots_intel.domain.diagnostics.defects import propose_patch
from robots_intel.domain.diagnostics.orchestrator import diagnose
from robots_intel.domain.diagnostics.recovery import Authorization, plan_recovery
from robots_intel.domain.status import RetrievalStatus

__all__ = ["NOT_RE_RUN", "ReportDiagnosis", "diagnosis_from_attempts"]

NOT_RE_RUN = "not re-run for a report: a report never makes a request"


@dataclass(slots=True)
class ReportDiagnosis:
    unit_of_work: Callable[[], UnitOfWork]
    authorization: Authorization = field(default_factory=Authorization)

    async def __call__(self, origin_id: str) -> RetrievalDiagnosis | None:
        async with self.unit_of_work() as uow:
            origin = await uow.origins.get(origin_id)
            attempts = await uow.attempts.list_for_origin(origin_id)
        if origin is None or not attempts:
            return None
        return diagnosis_from_attempts(
            attempts, status=origin.retrieval_status, authorization=self.authorization
        )


def diagnosis_from_attempts(
    attempts: Sequence[AttemptRecord],
    *,
    status: RetrievalStatus | None,
    authorization: Authorization,
) -> RetrievalDiagnosis:
    """The passive diagnosis of stored attempts (shared by reports and the API, Stage 9b)."""
    executions = tuple(record.execution for record in attempts)
    status = status or executions[-1].status
    diagnosis = diagnose(
        observation_from_attempts(attempts[-1].resource.url, executions),
        status=status,
        # The moment of the attempt, not of the report: a Retry-After date
        # is read against when it was received.
        now=executions[-1].finished_at,
        probe_skipped_because=NOT_RE_RUN,
        ip_skipped_because=NOT_RE_RUN,
    )
    plan = (
        plan_recovery(
            diagnosis.root_cause,
            url=attempts[-1].resource.url,
            authorization=authorization,
            rate_limit=diagnosis.rate_limit,
        )
        if diagnosis.root_cause is not None
        else None
    )
    patches = tuple(propose_patch(found.defect) for found in diagnosis.defects)
    return RetrievalDiagnosis(diagnosis, plan, patches)
