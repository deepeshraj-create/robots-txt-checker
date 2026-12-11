"""Reparse a stored origin with the current parser (Stage 9b, brief §6.4).

"Re-analysis must run from a stored RawDocument without refetching." The stored
attempt's bytes are reinterpreted with :func:`interpret_execution`; the parse
result is stored under the current parser version and the origin's analysis
projection (ADR 0021) is replaced. No adapter is involved and nothing is sent.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from robots_intel.application.analysis_projection import project_analysis
from robots_intel.application.ports.repositories import UnitOfWork
from robots_intel.application.use_cases.stored_results import StoredOrigin, StoredResults

__all__ = ["ReanalyseOrigin"]


@dataclass(slots=True)
class ReanalyseOrigin:
    stored: StoredResults
    unit_of_work: Callable[[], UnitOfWork]

    async def __call__(self, origin_id: str) -> StoredOrigin | None:
        found = await self.stored.origin(origin_id)
        if found is None:
            return None
        analysis = found.analysis
        async with self.unit_of_work() as uow:
            if analysis.parse is not None and analysis.execution.body is not None:
                await uow.analyses.put_parse_result(analysis.execution.body.sha256, analysis.parse)
            projection = project_analysis(analysis, profile=str(found.options.profile))
            if projection is not None:
                await uow.analyses.put_origin_projection(origin_id, projection)
            if analysis.summary is not None:
                await uow.origins.set_summary(origin_id, analysis.summary)
            await uow.commit()
        return found
