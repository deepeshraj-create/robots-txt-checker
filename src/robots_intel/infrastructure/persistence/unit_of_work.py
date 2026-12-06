"""The transaction boundary.

A use case opens one unit of work, writes through the repositories it exposes,
and commits once. Nothing inside a use case constructs a repository or touches a
session, which is what keeps the application layer free of SQLAlchemy.

Exiting the context without committing rolls back. That is deliberate: a crash
halfway through persisting a run must leave no half-written run behind, and
forgetting to commit must lose the write loudly rather than appear to work.
"""

from __future__ import annotations

from types import TracebackType
from typing import Self

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from robots_intel.application.ports.repositories import (
    AnalysisRepository,
    AttemptRepository,
    ExportRepository,
    OriginRepository,
    RawDocumentRepository,
    RunRepository,
)
from robots_intel.application.ports.system import Clock
from robots_intel.infrastructure.persistence.repositories import (
    SqlAnalysisRepository,
    SqlAttemptRepository,
    SqlExportRepository,
    SqlOriginRepository,
    SqlRawDocumentRepository,
    SqlRunRepository,
)

__all__ = ["SqlUnitOfWork"]


class SqlUnitOfWork:
    """One session, one transaction, five repositories.

    The repository attributes are annotated as their *ports*, not as the
    SQLAlchemy classes, so mypy checks this against the ``UnitOfWork`` protocol
    the application layer depends on. ``tests/integration`` asserts the
    conformance as well, since a protocol mismatch would otherwise only show up
    where the use case runs.
    """

    runs: RunRepository
    origins: OriginRepository
    attempts: AttemptRepository
    raw_documents: RawDocumentRepository
    analyses: AnalysisRepository
    exports: ExportRepository

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], clock: Clock) -> None:
        self._session_factory = session_factory
        self._clock = clock
        self._session: AsyncSession | None = None
        self._committed = False

    async def __aenter__(self) -> Self:
        self._session = self._session_factory()
        self._committed = False
        session = self._session
        self.runs = SqlRunRepository(session)
        self.origins = SqlOriginRepository(session)
        self.attempts = SqlAttemptRepository(session)
        self.raw_documents = SqlRawDocumentRepository(session, self._clock)
        self.analyses = SqlAnalysisRepository(session, self._clock)
        self.exports = SqlExportRepository(session)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        session = self._session
        if session is None:  # pragma: no cover - __aenter__ always runs first
            return
        try:
            if exc_type is not None or not self._committed:
                await session.rollback()
        finally:
            await session.close()
            self._session = None

    @property
    def session(self) -> AsyncSession:
        """The live session. For infrastructure only — never for a use case."""
        if self._session is None:
            msg = "the unit of work is not open: use it as an async context manager."
            raise RuntimeError(msg)
        return self._session

    async def commit(self) -> None:
        await self.session.commit()
        self._committed = True

    async def rollback(self) -> None:
        await self.session.rollback()
        self._committed = False
