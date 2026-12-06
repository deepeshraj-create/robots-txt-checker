"""A run executed through the job queue, one origin per job (Stage 9a, ADR 0004, ADR 0021).

``AnalyseRun`` still analyses a whole plan in one call (the CLI's path). This
module is the path the Stage 9 API and dashboard will use: the run is created
``PENDING``, each input origin becomes one ``RETRIEVE_ROBOTS`` job, the
:class:`~robots_intel.application.use_cases.job_worker.JobWorker` runs them, and
the run is closed when no job is left.

What the queued path deliberately does **not** do yet, and says so in ADR 0021:
discovery of additional origins and history collection. Both stay on the
synchronous path until Stage 9b decides how a queued run asks for them. A queued
origin's own evidence (Sitemap/Host/redirect candidates) is still recorded, never
fetched, exactly as on the synchronous path.

Nothing here widens what is requested: each job goes through the same
``AnalyseOrigin`` — the same SSRF guard, redirect validation, allow-lists, rate
limiter and ladder — as every other path.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from robots_intel.application.inputs import InputPlan, plan_origins
from robots_intel.application.ports.jobs import JobKey, JobQueue, JobRecord, JobState, JobType
from robots_intel.application.ports.repositories import RunRecord
from robots_intel.application.ports.system import Clock, IdGenerator, RateLimiter
from robots_intel.application.use_cases.analyse_origin import AnalysisOptions
from robots_intel.application.use_cases.analyse_run import AnalyseRun
from robots_intel.application.use_cases.discover_hosts import DiscoveryOptions
from robots_intel.application.use_cases.job_worker import JobOutcome
from robots_intel.domain.bots.models import BotCatalogue
from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.origins.models import RobotsResourceRef
from robots_intel.domain.status import (
    TRANSIENT_STATUSES,
    EffectivePolicyStatus,
    ParserProfile,
    RetrievalStatus,
    RunState,
)
from robots_intel.domain.urls.models import InputProvenance

__all__ = [
    "AnalyseQueuedOrigin",
    "EnqueueRun",
    "FinishRunWhenDone",
    "catalogue_label",
    "options_from_run",
    "origin_job_payload",
    "origin_resource_id",
    "recorded_catalogue",
    "resource_from_payload",
]

_SUCCEEDED = (RetrievalStatus.SUCCESS, RetrievalStatus.REDIRECTED_SUCCESS)
_NOT_STARTED = (RunState.PENDING,)
_CLOSED = (RunState.COMPLETED, RunState.COMPLETED_WITH_FAILURES, RunState.CANCELLED, RunState.FAILED)


# --------------------------------------------------------------------------- #
# Payloads
# --------------------------------------------------------------------------- #


def origin_job_payload(resource: RobotsResourceRef) -> str:
    """What a ``RETRIEVE_ROBOTS`` job needs: the origin and where it came from."""
    provenance = resource.provenance
    return json.dumps(
        {
            "origin_key": resource.origin.key,
            "provenance": dataclasses.asdict(provenance) if provenance is not None else None,
        },
        sort_keys=True,
    )


def origin_resource_id(origin_key: str) -> str:
    """The job's ``resource_id`` for an origin: SHA-1 hex of its key, 40 characters.

    The column is ``String(40)`` and an origin key (a full hostname) can be far
    longer; a digest keeps the idempotency key exact on every backend. Not a
    security use. The payload still carries the key itself.
    """
    return hashlib.sha1(origin_key.encode("utf-8"), usedforsecurity=False).hexdigest()


def resource_from_payload(payload: str) -> RobotsResourceRef:
    """Rebuild the resource exactly as planning built it.

    Re-planned from the origin key, which is already normalised, so the resource
    is the one the run was created with; the input's provenance is restored so a
    result still traces to its source row.
    """
    data: dict[str, Any] = json.loads(payload)
    plan = plan_origins([str(data["origin_key"])], source="queue")
    if len(plan.resources) != 1 or plan.resources[0].origin.key != data["origin_key"]:
        msg = f"a queued origin no longer plans to itself: {data['origin_key']!r}"
        raise ConfigurationError(msg)
    provenance = data.get("provenance")
    resource = plan.resources[0]
    if provenance is None:
        return resource
    return dataclasses.replace(resource, provenance=InputProvenance(**provenance))


def catalogue_label(catalogue: BotCatalogue | None) -> str | None:
    return f"{catalogue.source}@{catalogue.version}" if catalogue is not None else None


def recorded_catalogue(run: RunRecord) -> str | None:
    """The catalogue label a run was created with, as it recorded it."""
    value = json.loads(run.options).get("bot_catalogue")
    return None if value is None else str(value)


def options_from_run(
    run: RunRecord, catalogue: BotCatalogue | None, *, strict: bool = True
) -> AnalysisOptions:
    """The run's analysis options, from what the run recorded when it was created.

    ``strict`` (the queued handler): refuses rather than guesses when the
    configured catalogue is not the one the run was created with, because
    verdicts judged against a different catalogue would not be the run the
    operator asked for. Not strict (reading a stored run, Stage 9b): the current
    catalogue is used and the caller says so (``StoredOrigin.catalogue_note``).
    """
    data: dict[str, Any] = json.loads(run.options)
    recorded = data.get("bot_catalogue")
    current = catalogue_label(catalogue)
    if strict and recorded != current:
        msg = f"run {run.run_id} was created with bot catalogue {recorded!r}, the worker has {current!r}"
        raise ConfigurationError(msg)
    return AnalysisOptions(
        agents=tuple(data["agents"]),
        probe_paths=tuple(data["probe_paths"]),
        profile=ParserProfile(data["profile"]),
        user_agent=str(data["user_agent"]),
        timeout_seconds=float(data["timeout_seconds"]),
        max_bytes=int(data["max_bytes"]),
        max_redirects=int(data["max_redirects"]),
        catalogue=catalogue,
        compare_profiles=bool(data["compare_profiles"]),
    )


# --------------------------------------------------------------------------- #
# Use cases
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class EnqueueRun:
    """Create a ``PENDING`` run and one ``RETRIEVE_ROBOTS`` job per input origin."""

    runs: AnalyseRun
    jobs: JobQueue
    clock: Clock
    ids: IdGenerator
    max_attempts: int = 3

    async def __call__(self, plan: InputPlan, options: AnalysisOptions, *, note: str | None = None) -> str:
        run_id = await self.runs.open_run(plan, options, state=RunState.PENDING, note=note)
        now = self.clock.now()
        records = [
            JobRecord(
                job_id=self.ids.new_id("job"),
                key=JobKey(
                    run_id=run_id,
                    job_type=JobType.RETRIEVE_ROBOTS,
                    resource_id=origin_resource_id(resource.origin.key),
                ),
                state=JobState.PENDING,
                attempts=0,
                max_attempts=self.max_attempts,
                payload=origin_job_payload(resource),
                created_at=now,
                not_before=now,
            )
            for resource in plan.resources
        ]
        await self.jobs.enqueue(records)
        if not records:
            async with self.runs.unit_of_work() as uow:
                await uow.runs.set_state(run_id, RunState.COMPLETED, at=now)
                await uow.commit()
        return run_id


@dataclass(slots=True)
class AnalyseQueuedOrigin:
    """The ``RETRIEVE_ROBOTS`` handler: analyse one origin of a queued run and store it.

    Every stored result is ``DONE`` — a challenge, a refusal or a timeout is
    evidence about the origin, not a failure of the job, and is never retried by
    the queue. Only a crash before the evidence is stored is retried (by the
    worker). A job that finds its origin already stored completes without asking
    again, so a lease that expired after the commit cannot cause a second request.
    """

    runs: AnalyseRun
    clock: Clock
    catalogue: BotCatalogue | None = None
    rate_limiter: RateLimiter | None = None
    breaker_defer_seconds: float = 60.0

    async def __call__(self, job: JobRecord) -> JobOutcome:
        resource = resource_from_payload(job.payload)
        run_id = job.key.run_id
        async with self.runs.unit_of_work() as uow:
            run = await uow.runs.get(run_id)
            if run is None:
                return JobOutcome.fail(f"no such run: {run_id}")
            if run.state in _CLOSED:
                return JobOutcome.done()
            if await uow.origins.find_by_key(run_id, resource.origin.key) is not None:
                return JobOutcome.done()
            if run.state in _NOT_STARTED:
                await uow.runs.set_state(run_id, RunState.RUNNING, at=self.clock.now())
                await uow.commit()
        try:
            options = options_from_run(run, self.catalogue)
        except ConfigurationError as error:
            return JobOutcome.fail(str(error))

        host = resource.origin.host
        if self.rate_limiter is not None and self.rate_limiter.is_tripped(host):
            until = self.clock.now() + timedelta(seconds=self.breaker_defer_seconds)
            return JobOutcome.defer(until, f"circuit breaker open for {host}; nothing was sent")

        analysis = await self.runs.analyse_origin(
            resource, options, correlation_id=self.runs.ids.new_correlation_id()
        )
        if self.rate_limiter is not None:
            if analysis.retrieval_status in TRANSIENT_STATUSES:
                self.rate_limiter.note_failure(host)
            else:
                self.rate_limiter.note_success(host)
        # Discovery of additional origins is not run on the queued path (ADR 0021);
        # the origin's own evidence is still recorded, never fetched.
        outcome = await self.runs.discover_hosts(
            analysis, DiscoveryOptions(), now=self.clock.now(), already={resource.origin.key}
        )
        await self.runs.store(run_id, analysis, outcome, options)
        return JobOutcome.done()


@dataclass(slots=True)
class FinishRunWhenDone:
    """Close a queued run once none of its jobs is left, with an honest final state.

    ``COMPLETED`` only when every input origin's rules were read; an origin whose
    job failed outright has no stored result and makes it
    ``COMPLETED_WITH_FAILURES``, as a challenge or a timeout does.
    """

    runs: AnalyseRun
    jobs: JobQueue
    clock: Clock

    async def __call__(self, job: JobRecord) -> None:
        run_id = job.key.run_id
        if await self.jobs.pending_count(run_id) > 0:
            return
        async with self.runs.unit_of_work() as uow:
            run = await uow.runs.get(run_id)
            if run is None or run.state in _CLOSED:
                return
            stored = await uow.origins.list_for_run(run_id, limit=max(run.origin_count, 1))
            readable = [o for o in stored.items if o.policy_status is EffectivePolicyStatus.RULES_APPLY]
            complete = len(stored.items) == run.origin_count and len(readable) == run.origin_count
            state = RunState.COMPLETED if complete else RunState.COMPLETED_WITH_FAILURES
            # Final counts from what was stored (Stage 9b): an input whose job failed
            # outright stored nothing and counts as failed.
            succeeded = sum(1 for o in stored.items if o.retrieval_status in _SUCCEEDED)
            await uow.runs.set_counts(
                run_id, completed=succeeded, failed=max(run.origin_count - succeeded, 0)
            )
            await uow.runs.set_state(run_id, state, at=self.clock.now())
            await uow.commit()
