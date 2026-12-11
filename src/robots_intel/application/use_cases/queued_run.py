"""A run executed through the job queue, one origin per job (Stage 9a, ADR 0004, ADR 0021).

``AnalyseRun`` still analyses a whole plan in one call (the CLI's path). This
module is the path the Stage 9 API and dashboard will use: the run is created
``PENDING``, each input origin becomes one ``RETRIEVE_ROBOTS`` job, the
:class:`~robots_intel.application.use_cases.job_worker.JobWorker` runs them, and
the run is closed when no job is left.

Discovery and history (ADR 0029, resolving open issue 38): the run records the
discovery and history it was created with. An input's job follows that record:
it collects the input's history, and queues each additional origin discovery
planned as a job of its own. An additional origin's job never follows its own
evidence (one hop, ADR 0015), collects no history (ADR 0019) and does not count
towards the run's inputs. With discovery off, a queued origin's own evidence
(Sitemap/Host/redirect candidates) is still recorded, never fetched.

Retrieval methods: a run may choose its rungs and their order (ADR 0029); the
ladder still escalates only past a no-answer status (``may_escalate``).

Nothing here widens what is requested: each job goes through the same
``AnalyseOrigin`` — the same SSRF guard, redirect validation, allow-lists, rate
limiter and ladder — as every other path.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from robots_intel.application.inputs import InputPlan, plan_origins
from robots_intel.application.ports.jobs import JobKey, JobQueue, JobRecord, JobState, JobType
from robots_intel.application.ports.repositories import OriginRecord, RunRecord, UnitOfWork
from robots_intel.application.ports.system import Clock, IdGenerator, RateLimiter
from robots_intel.application.use_cases.analyse_origin import AnalysisOptions, OriginAnalysis
from robots_intel.application.use_cases.analyse_run import AnalyseRun
from robots_intel.application.use_cases.check_egress import CheckEgress
from robots_intel.application.use_cases.collect_history import HistoryOptions
from robots_intel.application.use_cases.discover_hosts import DiscoveryOptions, DiscoveryOutcome
from robots_intel.application.use_cases.job_worker import JobOutcome
from robots_intel.domain.bots.models import BotCatalogue
from robots_intel.domain.errors import ConfigurationError, NoUsableAdapterError
from robots_intel.domain.origins.models import DiscoveredHost, Origin, RobotsResourceRef
from robots_intel.domain.status import (
    TRANSIENT_STATUSES,
    AdapterName,
    DiscoverySource,
    EffectivePolicyStatus,
    ParserProfile,
    ResourceKind,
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
_DISCOVERY = "discovery"
"""The provenance source of an additional origin (``analyse_run._provenance``)."""
_CLOSED = (RunState.COMPLETED, RunState.COMPLETED_WITH_FAILURES, RunState.CANCELLED, RunState.FAILED)


# --------------------------------------------------------------------------- #
# Payloads
# --------------------------------------------------------------------------- #


def origin_job_payload(resource: RobotsResourceRef) -> str:
    """What a ``RETRIEVE_ROBOTS`` job needs: the origin and where it came from."""
    provenance = resource.provenance
    data: dict[str, Any] = {
        "origin_key": resource.origin.key,
        "provenance": dataclasses.asdict(provenance) if provenance is not None else None,
    }
    if resource.kind is ResourceKind.ADDITIONAL:
        # One hop (ADR 0015): the handler must know this origin came from evidence, so it
        # neither follows its evidence nor collects its history, nor counts it as an input.
        data["kind"] = "additional"
        data["notes"] = list(resource.notes)
        data["discovered_from"] = _host_out(resource.discovered_from)
    return json.dumps(data, sort_keys=True)


def _host_out(found: DiscoveredHost | None) -> dict[str, Any] | None:
    if found is None:
        return None
    hint = found.origin_hint
    return {
        "host": found.host,
        "source": str(found.source),
        "evidence": found.evidence,
        "discovered_at": found.discovered_at.isoformat(),
        "confidence": found.confidence,
        "origin_hint": None
        if hint is None
        else {"scheme": hint.scheme, "host": hint.host, "port": hint.port},
    }


def _host_in(data: dict[str, Any] | None) -> DiscoveredHost | None:
    if data is None:
        return None
    hint = data.get("origin_hint")
    return DiscoveredHost(
        host=str(data["host"]),
        source=DiscoverySource(data["source"]),
        evidence=str(data["evidence"]),
        discovered_at=datetime.fromisoformat(str(data["discovered_at"])),
        confidence=float(data["confidence"]),
        origin_hint=None if hint is None else Origin(str(hint["scheme"]), str(hint["host"]), hint["port"]),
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
    if data.get("kind") == "additional":
        return dataclasses.replace(
            resource,
            kind=ResourceKind.ADDITIONAL,
            provenance=None,
            discovered_from=_host_in(data.get("discovered_from")),
            notes=tuple(str(n) for n in data.get("notes", ())),
        )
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
        adapters=_recorded_adapters(data.get("adapters")),
    )


def discovery_from_run(run: RunRecord) -> DiscoveryOptions:
    """The discovery a run was created with; off for a run that recorded none (ADR 0029)."""
    value = json.loads(run.options).get("discovery")
    return DiscoveryOptions() if value is None else DiscoveryOptions(**value)


def history_from_run(run: RunRecord) -> HistoryOptions:
    """The history a run was created with; off for a run that recorded none (ADR 0029)."""
    value = json.loads(run.options).get("history")
    return HistoryOptions() if value is None else HistoryOptions(**value)


def _recorded_adapters(value: object) -> tuple[AdapterName, ...] | None:
    """A run's chosen rungs as recorded; absent (a run older than ADR 0029) means the configured ladder."""
    if value is None:
        return None
    if not isinstance(value, list) or not value:
        msg = f"a run recorded an unreadable adapter selection: {value!r}"
        raise ConfigurationError(msg)
    return tuple(AdapterName(str(name)) for name in value)


# --------------------------------------------------------------------------- #
# Use cases
# --------------------------------------------------------------------------- #


def origin_jobs(
    run_id: str,
    resources: Iterable[RobotsResourceRef],
    *,
    ids: IdGenerator,
    at: datetime,
    max_attempts: int,
) -> list[JobRecord]:
    """One ``RETRIEVE_ROBOTS`` job per origin. Keyed by origin, so an origin already queued in
    the run (an input that discovery also names, say) is never queued twice."""
    return [
        JobRecord(
            job_id=ids.new_id("job"),
            key=JobKey(
                run_id=run_id,
                job_type=JobType.RETRIEVE_ROBOTS,
                resource_id=origin_resource_id(resource.origin.key),
            ),
            state=JobState.PENDING,
            attempts=0,
            max_attempts=max_attempts,
            payload=origin_job_payload(resource),
            created_at=at,
            not_before=at,
        )
        for resource in resources
    ]


@dataclass(slots=True)
class EnqueueRun:
    """Create a ``PENDING`` run and one ``RETRIEVE_ROBOTS`` job per input origin."""

    runs: AnalyseRun
    jobs: JobQueue
    clock: Clock
    ids: IdGenerator
    max_attempts: int = 3

    async def __call__(
        self,
        plan: InputPlan,
        options: AnalysisOptions,
        *,
        note: str | None = None,
        discovery: DiscoveryOptions | None = None,
        history: HistoryOptions | None = None,
        egress: dict[str, object] | None = None,
    ) -> str:
        run_id = await self.runs.open_run(
            plan,
            options,
            state=RunState.PENDING,
            note=note,
            discovery=discovery,
            history=history,
            egress=egress,
        )
        now = self.clock.now()
        records = origin_jobs(run_id, plan.resources, ids=self.ids, at=now, max_attempts=self.max_attempts)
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
    jobs: JobQueue | None = None
    """Where an input's additional origins are queued (ADR 0029). ``None``: discovery records
    what it found and analyses nothing more."""
    max_attempts: int = 3
    egress: CheckEgress | None = None
    """ADR 0030: checked before each origin; unverified means wait, and nothing is sent."""
    egress_retry_seconds: float = 60.0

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
        analysis = await self._wait_or_analyse(resource, options)
        if isinstance(analysis, JobOutcome):
            return analysis
        if self.rate_limiter is not None:
            if analysis.retrieval_status in TRANSIENT_STATUSES:
                self.rate_limiter.note_failure(host)
            else:
                self.rate_limiter.note_success(host)
        # An input follows the discovery its run recorded; an additional origin never follows
        # its own evidence (one hop, ADR 0015) and has no history asked for (ADR 0019).
        is_input = resource.kind is not ResourceKind.ADDITIONAL
        discovery = discovery_from_run(run) if is_input else DiscoveryOptions()
        outcome = await self.runs.discover_hosts(
            analysis, discovery, now=self.clock.now(), already={resource.origin.key}
        )
        origin_id = await self.runs.store(run_id, analysis, outcome, options)
        if is_input:
            await self._follow_up(
                run,
                origin_id=origin_id,
                resource=resource,
                outcome=outcome,
                discovery=discovery,
                options=options,
            )
        return JobOutcome.done()

    async def _wait_or_analyse(
        self, resource: RobotsResourceRef, options: AnalysisOptions
    ) -> OriginAnalysis | JobOutcome:
        """The origin's analysis, or why there is none yet (a wait) or ever (a failure)."""
        wait = await self._must_wait(resource.origin.host)
        if wait is not None:
            return wait
        try:
            return await self.runs.analyse_origin(
                resource, options, correlation_id=self.runs.ids.new_correlation_id()
            )
        except NoUsableAdapterError as error:
            # Every chosen method was unusable or skipped for this host: trying again
            # cannot change that, and the origin was never asked, so nothing is stored.
            return JobOutcome.fail(f"no usable retrieval method: {error.reason}")

    async def _must_wait(self, host: str) -> JobOutcome | None:
        """A reason to send nothing yet: the host's circuit breaker, or an unverified egress."""
        if self.rate_limiter is not None and self.rate_limiter.is_tripped(host):
            until = self.clock.now() + timedelta(seconds=self.breaker_defer_seconds)
            return JobOutcome.defer(until, f"circuit breaker open for {host}; nothing was sent")
        if self.egress is not None:
            assessment = await self.egress()
            if not assessment.allows_requests:
                # A dropped tunnel or a changed region stops sending at once; the origin waits
                # and is checked again, and the operator can cancel the run (ADR 0030).
                until = self.clock.now() + timedelta(seconds=self.egress_retry_seconds)
                why = f"egress {assessment.status}: {assessment.reason}; nothing was sent"
                return JobOutcome.defer(until, why)
        return None

    async def _follow_up(
        self,
        run: RunRecord,
        *,
        origin_id: str,
        resource: RobotsResourceRef,
        outcome: DiscoveryOutcome,
        discovery: DiscoveryOptions,
        options: AnalysisOptions,
    ) -> None:
        """An input's history, then its additional origins as their own jobs (ADR 0029)."""
        history = history_from_run(run)
        if history.enabled:
            await self.runs.collect_history_for(origin_id, resource, history, options)
        if discovery.enabled and outcome.additional and self.jobs is not None:
            await self.jobs.enqueue(
                origin_jobs(
                    run.run_id,
                    outcome.additional,
                    ids=self.runs.ids,
                    at=self.clock.now(),
                    max_attempts=self.max_attempts,
                )
            )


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
            # Inputs only: an additional origin found by discovery is reported, but it
            # neither completes nor fails the run (as on the synchronous path).
            inputs = [o for o in await _all_origins(uow, run_id) if o.provenance.source != _DISCOVERY]
            readable = [o for o in inputs if o.policy_status is EffectivePolicyStatus.RULES_APPLY]
            complete = len(inputs) == run.origin_count and len(readable) == run.origin_count
            state = RunState.COMPLETED if complete else RunState.COMPLETED_WITH_FAILURES
            # Final counts from what was stored (Stage 9b): an input whose job failed
            # outright stored nothing and counts as failed.
            succeeded = sum(1 for o in inputs if o.retrieval_status in _SUCCEEDED)
            await uow.runs.set_counts(
                run_id, completed=succeeded, failed=max(run.origin_count - succeeded, 0)
            )
            await uow.runs.set_state(run_id, state, at=self.clock.now())
            await uow.commit()


async def _all_origins(uow: UnitOfWork, run_id: str) -> list[OriginRecord]:
    found: list[OriginRecord] = []
    cursor: str | None = None
    while True:
        page = await uow.origins.list_for_run(run_id, cursor=cursor, limit=500)
        found.extend(page.items)
        if page.next_cursor is None:
            return found
        cursor = page.next_cursor
