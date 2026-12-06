"""Validate, start, cancel and resume queued runs (Stage 9b, ADR 0022).

The API's run lifecycle, below HTTP so it is tested without it. Every run
started here is a queued run (ADR 0021): the job worker analyses each origin
through the same ``AnalyseOrigin`` — SSRF guard, redirect validation,
allow-lists, rate limiter, ladder — as every other path. Nothing here makes a
request itself.

Two rules decided with the user before Stage 9b:

* **Options the queued path cannot honour are refused, never ignored.**
  Discovery of additional origins, the http/www variants and history are not
  run on the queued path yet (open issue 38), so asking for them is a 422.
  The adapter list must be exactly the configured ladder: a run cannot choose
  or enable a rung (Camoufox stays off unless the operator configured it).
* **Validating or uploading never starts a run.** :class:`ValidateInputs` only
  plans; :class:`StartRun` is the one thing that enqueues work.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from robots_intel.application.inputs import InputPlan, plan_numbered
from robots_intel.application.ports.jobs import JobQueue
from robots_intel.application.ports.repositories import RunRecord
from robots_intel.application.ports.system import Clock
from robots_intel.application.use_cases.analyse_origin import AnalysisOptions
from robots_intel.application.use_cases.analyse_run import AnalyseRun
from robots_intel.application.use_cases.queued_run import EnqueueRun
from robots_intel.domain.errors import RunStateConflictError, UnsafeUploadError, UnsupportedRunOptionError
from robots_intel.domain.status import AdapterName, ParserProfile, RunState

__all__ = [
    "CancelRun",
    "ResumeRun",
    "RunRequest",
    "StartRun",
    "ValidateInputs",
    "unsupported_options",
]

_CLOSED = (RunState.COMPLETED, RunState.COMPLETED_WITH_FAILURES, RunState.CANCELLED, RunState.FAILED)


@dataclass(frozen=True, slots=True)
class RunRequest:
    """What a caller asked for, in application terms (the API maps its model to this)."""

    rows: tuple[tuple[int, str], ...]
    source: str = "api"
    discover_hosts: bool = False
    include_http_variant: bool = False
    include_www_variant: bool = False
    include_history: bool = False
    ignore_cache: bool = False
    parser_profile: ParserProfile | None = None
    probe_paths: tuple[str, ...] | None = None
    adapters: tuple[AdapterName, ...] = (AdapterName.HTTP,)
    note: str | None = None


def unsupported_options(request: RunRequest, configured: tuple[AdapterName, ...]) -> tuple[str, ...]:
    """Every reason this request cannot run as asked. Empty means it can."""
    reasons: list[str] = []
    for name, wanted in (
        ("discover_hosts", request.discover_hosts),
        ("include_http_variant", request.include_http_variant),
        ("include_www_variant", request.include_www_variant),
        ("include_history", request.include_history),
    ):
        if wanted:
            reasons.append(
                f"{name}: not supported on a queued run yet (open issue 38); "
                "use the CLI's synchronous run for it"
            )
    if tuple(request.adapters) != tuple(configured):
        wanted_names = ", ".join(str(a) for a in request.adapters)
        have = ", ".join(str(a) for a in configured)
        reasons.append(
            f"adapters: a run uses the configured ladder ({have}); it cannot choose or enable a rung "
            f"(asked for {wanted_names})"
        )
    # ignore_cache: the queued path never reuses an earlier retrieval, so both values hold.
    return tuple(reasons)


@dataclass(slots=True)
class ValidateInputs:
    """Plan an input list without starting anything: accepted origins, duplicates, rejects."""

    max_rows: int

    def __call__(self, rows: Iterable[tuple[int, str]], *, source: str) -> InputPlan:
        listed = list(rows)
        if len(listed) > self.max_rows:
            msg = f"{len(listed)} input rows exceed the limit of {self.max_rows}"
            raise UnsafeUploadError(msg)
        return plan_numbered(listed, source=source)


@dataclass(slots=True)
class StartRun:
    """Plan, check, and enqueue a run. The one action that leads to requests."""

    validate: ValidateInputs
    enqueue: EnqueueRun
    options: Callable[[ParserProfile | None, tuple[str, ...] | None], AnalysisOptions]
    configured_adapters: tuple[AdapterName, ...]

    async def __call__(self, request: RunRequest) -> tuple[str, InputPlan]:
        refused = unsupported_options(request, self.configured_adapters)
        if refused:
            raise UnsupportedRunOptionError("; ".join(refused))
        plan = self.validate(request.rows, source=request.source)
        options = self.options(request.parser_profile, request.probe_paths)
        run_id = await self.enqueue(plan, options, note=request.note)
        return run_id, plan


@dataclass(slots=True)
class CancelRun:
    """Cancel a run's unfinished jobs and close it ``CANCELLED``.

    A job already being worked on finds its lease gone at the next heartbeat and
    records nothing (ADR 0021 §2). Cancelling a closed run is a conflict.
    """

    runs: AnalyseRun
    jobs: JobQueue
    clock: Clock

    async def __call__(self, run_id: str) -> RunRecord | None:
        async with self.runs.unit_of_work() as uow:
            run = await uow.runs.get(run_id)
            if run is None:
                return None
            if run.state in _CLOSED:
                msg = f"run {run_id} is already {run.state}; there is nothing to cancel"
                raise RunStateConflictError(msg)
        await self.jobs.cancel_run(run_id)
        async with self.runs.unit_of_work() as uow:
            await uow.runs.set_state(run_id, RunState.CANCELLED, at=self.clock.now())
            await uow.commit()
            return await uow.runs.get(run_id)


@dataclass(slots=True)
class ResumeRun:
    """Pick up whatever is unfinished.

    * ``PENDING`` / ``RUNNING``: expired leases are reclaimed now; nothing else to do.
    * ``CANCELLED``, ``FAILED``, ``COMPLETED_WITH_FAILURES``: failed and cancelled
      jobs are requeued with fresh attempts and the run reopens. An origin already
      stored completes without a request, so nothing is fetched twice.
    * ``COMPLETED``: a conflict — there is nothing unfinished.
    """

    runs: AnalyseRun
    jobs: JobQueue
    clock: Clock

    async def __call__(self, run_id: str) -> RunRecord | None:
        async with self.runs.unit_of_work() as uow:
            run = await uow.runs.get(run_id)
        if run is None:
            return None
        now = self.clock.now()
        if run.state is RunState.COMPLETED:
            msg = f"run {run_id} completed; there is nothing to resume"
            raise RunStateConflictError(msg)
        if run.state in (RunState.PENDING, RunState.RUNNING):
            await self.jobs.reclaim_expired(now=now)
            return run
        requeued = await self.jobs.requeue_run(run_id, now=now)
        if requeued == 0:
            msg = f"run {run_id} is {run.state} with no failed or cancelled job to resume"
            raise RunStateConflictError(msg)
        async with self.runs.unit_of_work() as uow:
            await uow.runs.set_state(run_id, RunState.PENDING, at=now)
            await uow.commit()
            return await uow.runs.get(run_id)
