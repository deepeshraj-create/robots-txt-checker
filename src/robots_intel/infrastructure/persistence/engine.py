"""Engine and session construction.

SQLite is the default and is configured deliberately rather than accepted as it
comes:

* ``PRAGMA foreign_keys=ON`` — SQLite enforces foreign keys only when asked, per
  connection. Without it the schema's cascades and ``RESTRICT`` on a referenced
  raw document are decoration.
* ``PRAGMA journal_mode=WAL`` — readers do not block the writer, which is what
  lets the dashboard poll a run while the worker writes to it.
* ``PRAGMA busy_timeout`` — wait for a writer instead of failing immediately.
* ``PRAGMA synchronous=NORMAL`` — the durability/throughput point WAL is built
  for. A lost final transaction after an OS crash costs one attempt, which the
  job queue re-leases.

PostgreSQL needs none of this and gets none of it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from robots_intel.config import DatabaseSettings

__all__ = [
    "SQLITE_PRAGMAS",
    "create_engine",
    "create_session_factory",
    "ping",
    "session_scope",
]

SQLITE_PRAGMAS: tuple[tuple[str, str], ...] = (
    ("foreign_keys", "ON"),
    ("journal_mode", "WAL"),
    ("synchronous", "NORMAL"),
    ("busy_timeout", "10000"),
)


def _sqlite_file(url: str) -> Path | None:
    """The database file a SQLite URL points at, or ``None`` for in-memory."""
    prefix, _, rest = url.partition(":///")
    if not prefix.startswith("sqlite") or not rest or rest.startswith(":memory:"):
        return None
    return Path(rest.split("?", 1)[0])


def create_engine(settings: DatabaseSettings) -> AsyncEngine:
    """Build the engine and install the SQLite pragmas on every connection."""
    kwargs: dict[str, Any] = {"echo": settings.echo, "future": True}

    if settings.is_sqlite:
        parent = _sqlite_file(settings.url)
        if parent is not None:
            parent.parent.mkdir(parents=True, exist_ok=True)
        if ":memory:" in settings.url:
            # One shared connection, or each session would get its own empty
            # database. Tests rely on this; production uses a file.
            kwargs["poolclass"] = StaticPool
            kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["pool_size"] = settings.pool_size
        kwargs["pool_pre_ping"] = True

    engine = create_async_engine(settings.url, **kwargs)

    if settings.is_sqlite:

        @event.listens_for(engine.sync_engine, "connect")
        def _apply_pragmas(dbapi_connection: Any, _record: Any) -> None:
            cursor = dbapi_connection.cursor()
            try:
                for pragma, value in SQLITE_PRAGMAS:
                    cursor.execute(f"PRAGMA {pragma}={value}")
            finally:
                cursor.close()

    return engine


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Sessions that do not expire attributes on commit.

    Repositories convert rows to frozen domain records before returning, so
    nothing is lazily re-fetched after the transaction closes — and with
    ``expire_on_commit=False`` a read-after-commit cannot emit a query against a
    session the caller has already left.
    """
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


@asynccontextmanager
async def session_scope(
    factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """A session that commits on success and rolls back on any exception."""
    session = factory()
    try:
        yield session
        await session.commit()
    except BaseException:
        await session.rollback()
        raise
    finally:
        await session.close()


async def ping(engine: AsyncEngine) -> bool:
    """Is the database reachable? Used by ``/readyz``; never raises."""
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except Exception:  # readiness reports a problem; it never crashes the process
        return False
    return True
