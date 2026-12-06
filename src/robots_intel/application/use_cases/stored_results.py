"""Read a stored run or origin back as the analysis it was (Stage 9b/9c, ADR 0022).

Everything the API, the exports and the dashboard show about an origin comes
from here, and none of it makes a request. The stored attempts carry their
bytes (content-addressed, immutable), so :func:`interpret_execution` — the same
pure function the live path uses — rebuilds the parse, the per-rule analysis,
the catalogued bots and the extension readings exactly. The diagnosis is the
passive one reports already use (``diagnosis_from_attempts``): no probe, no IP
lookup.

What a rebuilt analysis cannot have, and says so rather than inventing:

* the ladder's *skipped* adapters and its stop reason were never stored, so
  they are empty here (the attempts that were made are all present);
* an input's duplicate rows were collapsed before the run was stored, so a
  rebuilt :class:`RunResult` reports none;
* when the bot catalogue changed since the run was created, verdicts are
  recomputed with the current catalogue and ``catalogue_note`` says so.
"""

from __future__ import annotations

import dataclasses
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field

from robots_intel.application.inputs import InputPlan
from robots_intel.application.ports.repositories import AttemptRecord, OriginRecord, RunRecord, UnitOfWork
from robots_intel.application.use_cases.analyse_origin import (
    AnalysisOptions,
    OriginAnalysis,
    interpret_execution,
)
from robots_intel.application.use_cases.analyse_run import RunResult
from robots_intel.application.use_cases.collect_history import HistoryOutcome
from robots_intel.application.use_cases.discover_hosts import DiscoveryOutcome
from robots_intel.application.use_cases.history_changes import HistoryChanges
from robots_intel.application.use_cases.queued_run import (
    catalogue_label,
    options_from_run,
    recorded_catalogue,
)
from robots_intel.application.use_cases.report_diagnosis import diagnosis_from_attempts
from robots_intel.domain.bots.models import BotCatalogue
from robots_intel.domain.diagnostics.recovery import Authorization
from robots_intel.domain.history.snapshots import StoredSnapshot
from robots_intel.domain.origins.models import DiscoveredHost
from robots_intel.domain.status import HistoricalStatus, ParserProfile

__all__ = ["StoredOrigin", "StoredResults"]

PAGE = 200


@dataclass(frozen=True, slots=True)
class StoredOrigin:
    """One stored origin, rebuilt."""

    record: OriginRecord
    run: RunRecord
    attempts: tuple[AttemptRecord, ...]
    analysis: OriginAnalysis
    options: AnalysisOptions
    discovered: tuple[DiscoveredHost, ...] = ()
    snapshots: tuple[StoredSnapshot, ...] = ()
    catalogue_note: str = ""


@dataclass(slots=True)
class StoredResults:
    unit_of_work: Callable[[], UnitOfWork]
    catalogue: BotCatalogue | None = None
    authorization: Authorization = field(default_factory=Authorization)
    history_changes: Callable[[str], Awaitable[HistoryChanges | None]] | None = None
    """``ExplainHistory`` for the export's history section; ``None`` leaves it out."""

    async def origin(self, origin_id: str, *, profile: ParserProfile | None = None) -> StoredOrigin | None:
        """One origin, or ``None`` if it was never stored (or has no attempt to rebuild from)."""
        async with self.unit_of_work() as uow:
            record = await uow.origins.get(origin_id)
            if record is None:
                return None
            run = await uow.runs.get(record.run_id)
            attempts = await uow.attempts.list_for_origin(origin_id)
            discovered = await uow.origins.list_discovered_hosts(origin_id)
            snapshots = await uow.origins.list_snapshots(origin_id)
        if run is None or not attempts:
            return None
        return self._rebuild(record, run, attempts, discovered, snapshots, profile=profile)

    async def iter_origins(self, run_id: str) -> AsyncIterator[StoredOrigin]:
        """Every stored origin of a run, rebuilt one at a time (Stage 9c).

        Paged from storage and yielded one by one, so an export holds one
        origin's analysis in memory at a time, not the run's.
        """
        cursor: str | None = None
        while True:
            async with self.unit_of_work() as uow:
                page = await uow.origins.list_for_run(run_id, cursor=cursor, limit=PAGE)
            for record in page.items:
                found = await self.origin(record.origin_id)
                if found is not None:
                    yield found
            if page.next_cursor is None:
                return
            cursor = page.next_cursor

    async def run_result(self, run_id: str) -> tuple[RunResult, tuple[StoredOrigin, ...]] | None:
        """The whole run as a :class:`RunResult` (what the report writers take), plus each origin."""
        async with self.unit_of_work() as uow:
            run = await uow.runs.get(run_id)
            if run is None:
                return None
            rejected = await uow.runs.list_rejected_inputs(run_id)
            records: list[OriginRecord] = []
            cursor: str | None = None
            while True:
                page = await uow.origins.list_for_run(run_id, cursor=cursor, limit=PAGE)
                records.extend(page.items)
                if page.next_cursor is None:
                    break
                cursor = page.next_cursor
        stored: list[StoredOrigin] = []
        for record in records:
            found = await self.origin(record.origin_id)
            if found is not None:
                stored.append(found)
        changes: dict[str, HistoryChanges] = {}
        if self.history_changes is not None:
            for item in stored:
                if item.snapshots:
                    explained = await self.history_changes(item.record.origin_id)
                    if explained is not None:
                        changes[item.record.origin.key] = explained
        result = RunResult(
            run_id=run.run_id,
            state=run.state,
            analyses=tuple(item.analysis for item in stored),
            plan=InputPlan(resources=tuple(item.analysis.resource for item in stored), rejected=rejected),
            origin_ids={item.record.origin.key: item.record.origin_id for item in stored},
            discovery={
                item.record.origin.key: DiscoveryOutcome(item.record.discovery_status, hosts=item.discovered)
                for item in stored
            },
            history={
                item.record.origin.key: HistoryOutcome(
                    item.record.historical_status, snapshots=item.snapshots
                )
                for item in stored
                if item.record.historical_status is not HistoricalStatus.NOT_REQUESTED
            },
            history_changes=changes,
            catalogue=self.catalogue,
        )
        return result, tuple(stored)

    def _rebuild(
        self,
        record: OriginRecord,
        run: RunRecord,
        attempts: tuple[AttemptRecord, ...],
        discovered: tuple[DiscoveredHost, ...],
        snapshots: tuple[StoredSnapshot, ...],
        *,
        profile: ParserProfile | None,
    ) -> StoredOrigin:
        options = options_from_run(run, self.catalogue, strict=False)
        if profile is not None:
            options = dataclasses.replace(options, profile=profile)
        last = attempts[-1]
        analysis = interpret_execution(last.resource, last.execution, options)
        diagnosis = diagnosis_from_attempts(
            attempts, status=record.retrieval_status, authorization=self.authorization
        )
        analysis = dataclasses.replace(
            analysis,
            attempts=tuple(attempt.execution for attempt in attempts),
            diagnosis=diagnosis,
        )
        recorded = recorded_catalogue(run)
        current = catalogue_label(self.catalogue)
        note = (
            ""
            if recorded == current
            else (
                f"This run was created with bot catalogue {recorded!r}; its bot verdicts are "
                f"recomputed from the stored robots.txt with the current catalogue {current!r}."
            )
        )
        return StoredOrigin(
            record=record,
            run=run,
            attempts=attempts,
            analysis=analysis,
            options=options,
            discovered=discovered,
            snapshots=snapshots,
            catalogue_note=note,
        )
