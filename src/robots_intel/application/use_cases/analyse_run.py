"""Analyse a batch of origins as one run, and persist the evidence.

The transaction boundary and the run's bookkeeping live here. One origin at a
time in Stage 5a — the thin slice is about proving the whole path works end to
end, and concurrency, the job queue and the adapter ladder come after it, on
top of a path that is already correct.

What is persisted, and why each part:

* the **run**, with its options, so it can be explained and repeated;
* every **rejected input**, so a 500-row file that yields 480 results can
  account for the other 20;
* one **origin** row per analysed origin, carrying each status axis separately;
* the **attempt**, whose ``AdapterExecution`` document is the authoritative
  evidence (ADR 0007);
* the **raw bytes**, content-addressed, so re-analysis never refetches;
* the **parse result**, keyed by ``(raw_sha256, parser_version)``, so a parser
  fix can be re-applied to everything already stored.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from robots_intel.application.inputs import InputPlan
from robots_intel.application.ports.repositories import (
    AttemptRecord,
    OriginRecord,
    RunRecord,
    UnitOfWork,
)
from robots_intel.application.ports.system import Clock, IdGenerator
from robots_intel.application.use_cases.analyse_origin import (
    AnalyseOrigin,
    AnalysisOptions,
    OriginAnalysis,
)
from robots_intel.domain.status import RunState
from robots_intel.domain.urls.models import InputProvenance

__all__ = ["AnalyseRun", "RunResult"]


@dataclass(frozen=True, slots=True)
class RunResult:
    """What a finished run looked like, in memory."""

    run_id: str
    state: RunState
    analyses: tuple[OriginAnalysis, ...]
    plan: InputPlan
    origin_ids: dict[str, str] = field(default_factory=dict)
    """Origin key to the stored origin id, so a caller can link a report row to
    its database record without a second query."""

    @property
    def completed(self) -> int:
        return sum(1 for analysis in self.analyses if analysis.execution.succeeded)

    @property
    def failed(self) -> int:
        return len(self.analyses) - self.completed


@dataclass(slots=True)
class AnalyseRun:
    """Create a run, analyse each origin, store the evidence, close the run."""

    analyse_origin: AnalyseOrigin
    unit_of_work: Callable[[], UnitOfWork]
    clock: Clock
    ids: IdGenerator

    async def __call__(self, plan: InputPlan, options: AnalysisOptions) -> RunResult:
        run_id = self.ids.new_id("run")
        await self._open_run(run_id, plan, options)

        analyses: list[OriginAnalysis] = []
        origin_ids: dict[str, str] = {}
        for resource in plan.resources:
            correlation_id = self.ids.new_correlation_id()
            analysis = await self.analyse_origin(resource, options, correlation_id=correlation_id)
            analyses.append(analysis)
            origin_ids[resource.origin.key] = await self._store(run_id, analysis)

        state = _final_state(analyses)
        async with self.unit_of_work() as uow:
            await uow.runs.set_state(run_id, state, at=self.clock.now())
            await uow.commit()

        return RunResult(
            run_id=run_id,
            state=state,
            analyses=tuple(analyses),
            plan=plan,
            origin_ids=origin_ids,
        )

    # -- persistence ------------------------------------------------------- #

    async def _open_run(self, run_id: str, plan: InputPlan, options: AnalysisOptions) -> None:
        now = self.clock.now()
        async with self.unit_of_work() as uow:
            await uow.runs.create(
                RunRecord(
                    run_id=run_id,
                    state=RunState.RUNNING,
                    created_at=now,
                    started_at=now,
                    finished_at=None,
                    origin_count=plan.origin_count,
                    completed_count=0,
                    failed_count=0,
                    options=_serialise(options),
                )
            )
            if plan.rejected:
                await uow.runs.record_rejected_inputs(run_id, plan.rejected)
            await uow.commit()

    async def _store(self, run_id: str, analysis: OriginAnalysis) -> str:
        """Write one origin's evidence in a single transaction.

        One transaction per origin rather than one for the run: a run of
        thousands of origins must not hold a write transaction open for its
        whole duration, and a crash halfway through must leave the origins
        already analysed intact and readable.
        """
        origin_id = self.ids.new_id("org")
        resource = analysis.resource
        async with self.unit_of_work() as uow:
            await uow.origins.add_all(
                run_id,
                [
                    OriginRecord(
                        origin_id=origin_id,
                        run_id=run_id,
                        origin=resource.origin,
                        provenance=_provenance(analysis),
                        retrieval_status=analysis.retrieval_status,
                        policy_status=analysis.policy_status,
                        display_host="",
                    )
                ],
            )
            await uow.origins.add_resources(origin_id, [resource])

            # Every attempt the ladder made, not only the one that decided
            # the result: a stored run that showed a Playwright success with no
            # record of the httpx timeout before it would make the escalation
            # invisible, and the escalation is what explains the cost.
            for sequence, attempt in enumerate(analysis.attempts or (analysis.execution,), start=1):
                if attempt.body is not None:
                    await uow.raw_documents.put(attempt.body)
                await uow.attempts.add(
                    AttemptRecord(
                        attempt_id=self.ids.new_id("att"),
                        origin_id=origin_id,
                        resource=resource,
                        execution=attempt,
                        sequence=sequence,
                    )
                )
            if analysis.parse is not None and analysis.execution.body is not None:
                await uow.analyses.put_parse_result(
                    analysis.execution.body.sha256,
                    analysis.parse,
                )
            await uow.origins.set_statuses(
                origin_id,
                retrieval_status=analysis.retrieval_status,
                policy_status=analysis.policy_status,
            )
            await uow.commit()
        return origin_id


def _provenance(analysis: OriginAnalysis) -> InputProvenance:
    """The provenance of the input that produced this origin.

    Every resource this use case is given came from ``plan_origins``, which
    always sets one. The fallback exists because the field is optional on
    ``RobotsResourceRef`` — a discovered or historical resource has no input
    row — and a crash while storing is a worse outcome than a provenance that
    says where the origin actually came from.
    """
    provenance = analysis.resource.provenance
    if provenance is not None:
        return provenance
    return InputProvenance(source="derived", original=analysis.resource.url)


def _final_state(analyses: Sequence[OriginAnalysis]) -> RunState:
    """``COMPLETED`` only when every origin's rules were actually obtained.

    A run where half the origins answered with a challenge is not a completed
    run, and reporting it as one is how an operator comes to believe a dataset
    is better than it is.
    """
    if not analyses:
        return RunState.COMPLETED
    if all(analysis.readable for analysis in analyses):
        return RunState.COMPLETED
    return RunState.COMPLETED_WITH_FAILURES


def _serialise(options: AnalysisOptions) -> str:
    """The run's options as JSON, so the run can be explained or repeated.

    The User-Agent is included because it changes what an origin answers, and a
    run that cannot say which identity it used cannot be compared with another.
    It is not a credential.
    """
    return json.dumps(
        {
            "agents": list(options.agents),
            "probe_paths": list(options.probe_paths),
            "profile": str(options.profile),
            "user_agent": options.user_agent,
            "timeout_seconds": options.timeout_seconds,
            "max_bytes": options.max_bytes,
            "max_redirects": options.max_redirects,
        },
        sort_keys=True,
    )
