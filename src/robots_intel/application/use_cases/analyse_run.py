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

import dataclasses
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from robots_intel.application.analysis_projection import project_analysis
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
from robots_intel.application.use_cases.collect_history import (
    CollectHistory,
    HistoryOptions,
    HistoryOutcome,
    store_history,
)
from robots_intel.application.use_cases.discover_hosts import (
    DiscoverHosts,
    DiscoveryOptions,
    DiscoveryOutcome,
)
from robots_intel.application.use_cases.history_changes import ExplainHistory, HistoryChanges
from robots_intel.domain.bots.models import BotCatalogue
from robots_intel.domain.origins.models import RobotsResourceRef
from robots_intel.domain.status import (
    EffectivePolicyStatus,
    ResourceKind,
    RetrievalStatus,
    RunState,
)
from robots_intel.domain.urls.models import InputProvenance

__all__ = ["AnalyseRun", "CompletedOrigin", "OriginConsumer", "OriginSummary", "RunResult"]


@dataclass(frozen=True, slots=True)
class OriginSummary:
    """What a run keeps about one origin once its analysis has been stored and handed on.

    Small on purpose (Stage 10 T2): a run of 1,000 large robots.txt files used
    to keep every parse and rule object alive until it returned, and these few
    fields are all the run's own bookkeeping reads.
    """

    origin_key: str
    kind: ResourceKind
    origin_id: str
    readable: bool
    succeeded: bool
    retrieval_status: RetrievalStatus
    policy_status: EffectivePolicyStatus
    stop_reason: str = ""

    @classmethod
    def of(cls, analysis: OriginAnalysis, origin_id: str) -> OriginSummary:
        return cls(
            origin_key=analysis.resource.origin.key,
            kind=analysis.resource.kind,
            origin_id=origin_id,
            readable=analysis.readable,
            succeeded=analysis.execution.succeeded,
            retrieval_status=analysis.retrieval_status,
            policy_status=analysis.policy_status,
            stop_reason=analysis.stop_reason,
        )


@dataclass(frozen=True, slots=True)
class CompletedOrigin:
    """One origin, stored, with everything a reporter needs to describe it.

    ``discovery`` is ``None`` when discovery was off for the run, exactly as
    :attr:`RunResult.discovery` has no entry for it then.
    """

    analysis: OriginAnalysis
    origin_id: str
    discovery: DiscoveryOutcome | None
    history: HistoryOutcome | None
    history_changes: HistoryChanges | None


type OriginConsumer = Callable[[CompletedOrigin], None]
"""Called once per origin, in run order, after the origin's evidence is committed."""


@dataclass(frozen=True, slots=True)
class RunResult:
    """What a finished run looked like, in memory.

    ``analyses`` holds the full analyses only when the caller asked for them
    (``retain_analyses=True``); otherwise it is empty and each analysis went to
    the caller's consumer as it was stored. ``origins`` always has one compact
    summary per analysed origin, in run order, and the counts come from it.
    """

    run_id: str
    state: RunState
    analyses: tuple[OriginAnalysis, ...]
    plan: InputPlan
    origin_ids: dict[str, str] = field(default_factory=dict)
    """Origin key to the stored origin id, so a caller can link a report row to
    its database record without a second query."""
    discovery: dict[str, DiscoveryOutcome] = field(default_factory=dict)
    """Origin key to what discovery found for it (Stage 7a). Empty when off."""
    history: dict[str, HistoryOutcome] = field(default_factory=dict)
    """Input origin key to what the archives held (Stage 7e, ADR 0019). Empty when off."""
    history_changes: dict[str, HistoryChanges] = field(default_factory=dict)
    """Input origin key to the diffs and per-bot timeline, live result last. Empty when off."""
    catalogue: BotCatalogue | None = None
    """The bot catalogue every origin's ``bots`` were judged against (Stage 8, ADR 0020)."""
    origins: tuple[OriginSummary, ...] = ()
    """One summary per analysed origin, in run order. A result built from full
    analyses alone (a stored run, a test fixture) leaves it empty and
    :attr:`summaries` derives it from them."""

    @property
    def summaries(self) -> tuple[OriginSummary, ...]:
        """Every analysed origin, compactly, whether or not the analyses were kept."""
        if self.origins or not self.analyses:
            return self.origins
        return tuple(
            OriginSummary.of(a, self.origin_ids.get(a.resource.origin.key, "")) for a in self.analyses
        )

    @property
    def inputs(self) -> tuple[OriginAnalysis, ...]:
        """The analyses of origins the operator asked about, not additional ones.

        Only with ``retain_analyses=True``; see :attr:`input_summaries` otherwise.
        """
        return tuple(a for a in self.analyses if a.resource.kind is ResourceKind.AUTHORITATIVE)

    @property
    def input_summaries(self) -> tuple[OriginSummary, ...]:
        """The summaries of origins the operator asked about, not additional ones."""
        return tuple(s for s in self.summaries if s.kind is ResourceKind.AUTHORITATIVE)

    @property
    def completed(self) -> int:
        return sum(1 for summary in self.summaries if summary.succeeded)

    @property
    def failed(self) -> int:
        return len(self.summaries) - self.completed

    @property
    def readable(self) -> int:
        return sum(1 for summary in self.summaries if summary.readable)


@dataclass(slots=True)
class AnalyseRun:
    """Create a run, analyse each origin, store the evidence, close the run."""

    analyse_origin: AnalyseOrigin
    unit_of_work: Callable[[], UnitOfWork]
    clock: Clock
    ids: IdGenerator
    discovery: DiscoveryOptions = field(default_factory=DiscoveryOptions)
    """From configuration. A call may pass its own, for a per-run choice."""
    discover_hosts: DiscoverHosts = field(default_factory=DiscoverHosts)
    """The third-party sources (Stage 7b); none unless the container wires them."""
    history: HistoryOptions = field(default_factory=HistoryOptions)
    """From configuration. A call may pass its own, for a per-run choice."""
    collect_history: CollectHistory = field(default_factory=CollectHistory)
    """The archives (Stage 7c); none unless the container wires them."""

    async def __call__(
        self,
        plan: InputPlan,
        options: AnalysisOptions,
        *,
        discovery: DiscoveryOptions | None = None,
        history: HistoryOptions | None = None,
        consumer: OriginConsumer | None = None,
        retain_analyses: bool = False,
    ) -> RunResult:
        """Analyse every input origin, then the additional origins discovery planned.

        Inputs first, all of them, so an input is never analysed as somebody
        else's discovery. Additional origins after, each once, and their own
        evidence is not followed (one hop, ADR 0015).

        Each origin is handed to ``consumer`` once its evidence (and, for an
        input, its history) is committed, and is then let go: the run keeps an
        :class:`OriginSummary`, not the analysis (Stage 10 T2). A caller that
        needs every full analysis afterwards asks with ``retain_analyses=True``.
        """
        discovery = discovery or self.discovery
        history = history or self.history
        run_id = self.ids.new_id("run")
        await self._open_run(run_id, plan, options)

        analyses: list[OriginAnalysis] = []
        summaries: list[OriginSummary] = []
        origin_ids: dict[str, str] = {}
        outcomes: dict[str, DiscoveryOutcome] = {}
        histories: dict[str, HistoryOutcome] = {}
        changes: dict[str, HistoryChanges] = {}
        taken = {resource.origin.key for resource in plan.resources}
        additional: list[RobotsResourceRef] = []

        for resource in plan.resources:
            analysis = await self._analyse(resource, options)
            outcome = await self.discover_hosts(analysis, discovery, now=self.clock.now(), already=taken)
            for extra in outcome.additional:
                taken.add(extra.origin.key)
                additional.append(extra)
            outcomes[resource.origin.key] = outcome
            key = resource.origin.key
            origin_ids[key] = await self._store(run_id, analysis, outcome, options)
            if history.enabled:
                histories[key], explained = await self._history(origin_ids[key], resource, history, options)
                if explained is not None:
                    changes[key] = explained
            summaries.append(OriginSummary.of(analysis, origin_ids[key]))
            if retain_analyses:
                analyses.append(analysis)
            if consumer is not None:
                consumer(
                    CompletedOrigin(
                        analysis,
                        origin_ids[key],
                        outcome if discovery.enabled else None,
                        histories.get(key),
                        changes.get(key),
                    )
                )
            del analysis

        for resource in additional:
            analysis = await self._analyse(resource, options)
            outcome = await self.discover_hosts(analysis, discovery, now=self.clock.now())
            outcomes[resource.origin.key] = outcome
            origin_ids[resource.origin.key] = await self._store(run_id, analysis, outcome, options)
            summaries.append(OriginSummary.of(analysis, origin_ids[resource.origin.key]))
            if retain_analyses:
                analyses.append(analysis)
            if consumer is not None:
                consumer(
                    CompletedOrigin(
                        analysis,
                        origin_ids[resource.origin.key],
                        outcome if discovery.enabled else None,
                        None,
                        None,
                    )
                )
            del analysis

        state = _final_state([s for s in summaries if s.kind is ResourceKind.AUTHORITATIVE])
        async with self.unit_of_work() as uow:
            await uow.runs.set_state(run_id, state, at=self.clock.now())
            await uow.commit()

        return RunResult(
            run_id=run_id,
            state=state,
            analyses=tuple(analyses),
            plan=plan,
            origin_ids=origin_ids,
            discovery=outcomes if discovery.enabled else {},
            history=histories,
            history_changes=changes,
            catalogue=options.catalogue,
            origins=tuple(summaries),
        )

    async def _history(
        self,
        origin_id: str,
        resource: RobotsResourceRef,
        history: HistoryOptions,
        options: AnalysisOptions,
    ) -> tuple[HistoryOutcome, HistoryChanges | None]:
        """Archived copies of an *input* origin's robots.txt, stored, then explained.

        Input origins only: an additional origin is one hop from the evidence
        and its history was not asked for (ADR 0019). The live result is never
        altered; the explanation reads it as the last point.
        """
        outcome = await self.collect_history(resource.origin, history)
        async with self.unit_of_work() as uow:
            await store_history(uow, origin_id, outcome)
            await uow.commit()
        explain = ExplainHistory(
            self.unit_of_work, tokens=options.agents, probe_paths=options.probe_paths, profile=options.profile
        )
        return outcome, await explain(origin_id)

    async def _analyse(self, resource: RobotsResourceRef, options: AnalysisOptions) -> OriginAnalysis:
        correlation_id = self.ids.new_correlation_id()
        return await self.analyse_origin(resource, options, correlation_id=correlation_id)

    # -- persistence ------------------------------------------------------- #

    async def _open_run(
        self,
        run_id: str,
        plan: InputPlan,
        options: AnalysisOptions,
        *,
        state: RunState = RunState.RUNNING,
        note: str | None = None,
        discovery: DiscoveryOptions | None = None,
        history: HistoryOptions | None = None,
        egress: dict[str, object] | None = None,
    ) -> None:
        now = self.clock.now()
        async with self.unit_of_work() as uow:
            await uow.runs.create(
                RunRecord(
                    run_id=run_id,
                    state=state,
                    created_at=now,
                    started_at=now if state is RunState.RUNNING else None,
                    finished_at=None,
                    origin_count=plan.origin_count,
                    completed_count=0,
                    failed_count=0,
                    options=_serialise(options, discovery=discovery, history=history, egress=egress),
                    note=note,
                )
            )
            if plan.rejected:
                await uow.runs.record_rejected_inputs(run_id, plan.rejected)
            await uow.commit()

    async def open_run(
        self,
        plan: InputPlan,
        options: AnalysisOptions,
        *,
        state: RunState = RunState.PENDING,
        note: str | None = None,
        discovery: DiscoveryOptions | None = None,
        history: HistoryOptions | None = None,
        egress: dict[str, object] | None = None,
    ) -> str:
        """Create a run and record its rejected inputs, without analysing anything.

        The queued path (Stage 9a): the job worker analyses the origins later,
        one job each, so the run starts ``PENDING``.
        """
        run_id = self.ids.new_id("run")
        await self._open_run(
            run_id,
            plan,
            options,
            state=state,
            note=note,
            discovery=discovery,
            history=history,
            egress=egress,
        )
        return run_id

    async def collect_history_for(
        self, origin_id: str, resource: RobotsResourceRef, history: HistoryOptions, options: AnalysisOptions
    ) -> HistoryOutcome:
        """History for one stored *input* origin, as a run collects it (used by the queued path)."""
        outcome, _ = await self._history(origin_id, resource, history, options)
        return outcome

    async def store(
        self, run_id: str, analysis: OriginAnalysis, outcome: DiscoveryOutcome, options: AnalysisOptions
    ) -> str:
        """Store one origin's evidence and projection, as a run does (used by the queued path)."""
        return await self._store(run_id, analysis, outcome, options)

    async def _store(
        self, run_id: str, analysis: OriginAnalysis, outcome: DiscoveryOutcome, options: AnalysisOptions
    ) -> str:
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
                        skipped_adapters=tuple((s.adapter, s.reason) for s in analysis.skipped_adapters),
                    )
                ],
            )
            # The candidates go with the resource in one call: they are
            # recorded with the origin, never fetched (``is_fetchable_by_default``).
            await uow.origins.add_resources(origin_id, [resource, *outcome.candidates])
            if outcome.hosts:
                await uow.origins.add_discovered_hosts(origin_id, outcome.hosts)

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
            # The queryable projection (Stage 9a, ADR 0021), in the same
            # transaction, so an origin's rows can never disagree with its evidence.
            projection = project_analysis(analysis, profile=str(options.profile))
            if projection is not None:
                await uow.analyses.put_origin_projection(origin_id, projection)
            await uow.origins.set_statuses(
                origin_id,
                retrieval_status=analysis.retrieval_status,
                policy_status=analysis.policy_status,
                provider=(
                    str(analysis.diagnosis.diagnosis.provider.provider)
                    if analysis.diagnosis is not None
                    else None
                ),
                discovery_status=outcome.status,
            )
            if analysis.summary is not None:
                await uow.origins.set_summary(origin_id, analysis.summary)
            # Live progress (Stage 9b): the same "succeeded" RunResult counts.
            await uow.runs.add_progress(run_id, succeeded=analysis.execution.succeeded)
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
    if analysis.resource.kind is ResourceKind.ADDITIONAL:
        reason = analysis.resource.notes[0] if analysis.resource.notes else analysis.resource.url
        return InputProvenance(source="discovery", original=reason)
    return InputProvenance(source="derived", original=analysis.resource.url)


def _final_state(analyses: Sequence[OriginSummary]) -> RunState:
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


def _serialise(
    options: AnalysisOptions,
    *,
    discovery: DiscoveryOptions | None = None,
    history: HistoryOptions | None = None,
    egress: dict[str, object] | None = None,
) -> str:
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
            "bot_catalogue": (
                f"{options.catalogue.source}@{options.catalogue.version}" if options.catalogue else None
            ),
            "compare_profiles": options.compare_profiles,
            "adapters": None if options.adapters is None else [str(a) for a in options.adapters],
            # Recorded by the queued path, which runs them later from this record (ADR 0029).
            "discovery": None if discovery is None else dataclasses.asdict(discovery),
            "history": None if history is None else dataclasses.asdict(history),
            # ADR 0030: the egress check the run passed, without the address itself.
            "egress": egress,
        },
        sort_keys=True,
    )
