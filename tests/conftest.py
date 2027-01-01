"""Shared fixtures.

Every test gets its own database. An in-memory SQLite held open by a single
pooled connection is enough for the repository and job-queue tests and keeps
them fast; the migration tests need a real file, because that is where SQLite's
batch ``ALTER`` behaviour actually happens.
"""

from __future__ import annotations

import io
import os
import sys
import threading
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, TextIO, cast

import pytest
import structlog
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from robots_intel.config import DatabaseSettings, RetrievalSettings, Settings
from robots_intel.infrastructure.persistence.engine import (
    create_engine,
    create_session_factory,
)
from robots_intel.infrastructure.persistence.tables import Base
from robots_intel.infrastructure.persistence.unit_of_work import SqlUnitOfWork
from robots_intel.interfaces.composition import Container, build_container
from tests.fixtures.server import FixtureServer

OPT_IN_MARKERS: Final = ("live", "browser", "camoufox")
"""Markers that are never collected unless the run asks for them by name.

``CLAUDE.md`` and ``tasks.ps1`` have claimed since Stage 3 that a plain
``pytest`` leaves these out, and until Stage 5b nothing implemented it: the
marks were decoration, and a default run on a host without a browser would
have failed rather than skipped. This hook is the implementation.

Named *by name*, not merely selected: ``pytest -m nocrawl`` runs the scope
harness without needing a browser, and ``pytest -m "nocrawl and browser"``
runs the browser half of it. That is what the CI jobs do.

An item is kept when *any* of its opt-in markers was named, not when all were.
The Camoufox rung of the scope harness is marked both ``browser`` and
``camoufox``, because it is a browser and it is Camoufox; requiring both to be
named would have hidden it from both jobs.
"""


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    expression = str(config.option.markexpr or "")
    asked_for = {marker for marker in OPT_IN_MARKERS if marker in expression}
    opt_in = set(OPT_IN_MARKERS)
    keep: list[pytest.Item] = []
    dropped: list[pytest.Item] = []
    for item in items:
        marks = {mark.name for mark in item.iter_markers()}
        unwanted = bool(marks & opt_in) and not (marks & asked_for)
        (dropped if unwanted else keep).append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = keep


AIOSQLITE_WORKER: Final = "(_connection_worker_thread)"


def _aiosqlite_workers() -> set[threading.Thread]:
    return {thread for thread in threading.enumerate() if thread.name.endswith(AIOSQLITE_WORKER)}


@pytest.fixture(autouse=True)
def no_aiosqlite_connection_outlives_its_test() -> Iterator[None]:
    """Open issue 28: fail the test that leaves a database connection open.

    aiosqlite runs each connection on its own thread, and that thread can only
    raise when it hands a result to an event loop that has already closed —
    which is what happens when a connection outlives the test (and the loop)
    that opened it and is closed later, by garbage collection. Reported then,
    the error lands on whichever test happens to be running
    (``PytestUnhandledThreadExceptionWarning`` on an unrelated test, twice in
    this project's history). Checked here, at the end of the test that opened
    the connection, it names the culprit instead. Autouse and set up first, so
    it is torn down after every database fixture has disposed its engine.
    """
    before = _aiosqlite_workers()
    yield
    left = _aiosqlite_workers() - before
    for thread in left:
        thread.join(timeout=2.0)
    still_open = [thread.name for thread in left if thread.is_alive()]
    if still_open:
        pytest.fail(
            f"{len(still_open)} aiosqlite connection(s) still open after this test "
            f"({', '.join(sorted(still_open))}); dispose the engine or close the connection (open issue 28)"
        )


START = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)


class FakeClock:
    """A clock the test drives, so nothing depends on wall-clock timing.

    ``sleep`` advances time instead of waiting: a lease-expiry test must not
    take 30 seconds to prove a 30-second lease expired.
    """

    def __init__(self, start: datetime = START) -> None:
        self._now = start
        self.slept: list[float] = []

    def now(self) -> datetime:
        return self._now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.advance(seconds)

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)


class SequentialIds:
    """Predictable identifiers, so assertions can name them."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}

    def new_id(self, prefix: str) -> str:
        self._counts[prefix] = self._counts.get(prefix, 0) + 1
        return f"{prefix}_{self._counts[prefix]:04d}"

    def new_correlation_id(self) -> str:
        return self.new_id("corr")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def ids() -> SequentialIds:
    return SequentialIds()


@pytest.fixture
def memory_settings() -> Settings:
    return Settings(
        environment="ci",
        database=DatabaseSettings(url="sqlite+aiosqlite:///:memory:"),
    )


@pytest.fixture
async def engine(memory_settings: Settings) -> AsyncIterator[AsyncEngine]:
    """A fresh schema per test, created from the models.

    Created with ``create_all`` rather than by running migrations: that keeps
    these tests about behaviour, and a separate test asserts the migrations
    produce the same schema the models describe.
    """
    built = create_engine(memory_settings.database)
    async with built.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield built
    finally:
        await built.dispose()


@pytest.fixture
def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return create_session_factory(engine)


@pytest.fixture
def uow(session_factory: async_sessionmaker[AsyncSession], clock: FakeClock) -> SqlUnitOfWork:
    return SqlUnitOfWork(session_factory, clock)


@pytest.fixture
def db_file(tmp_path: Path) -> Path:
    return tmp_path / "robots_intel_test.db"


@pytest.fixture
async def file_engine(db_file: Path) -> AsyncIterator[AsyncEngine]:
    """A file-backed database with a real connection pool.

    Needed wherever the behaviour under test *is* concurrency. The in-memory
    fixture pins one connection shared by every session, so two "workers" there
    are not isolated from each other and a race cannot be observed at all.
    """
    settings = DatabaseSettings(url=f"sqlite+aiosqlite:///{db_file.as_posix()}")
    built = create_engine(settings)
    async with built.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield built
    finally:
        await built.dispose()


@pytest.fixture
def file_session_factory(file_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return create_session_factory(file_engine)


@pytest.fixture
def file_uow(file_session_factory: async_sessionmaker[AsyncSession], clock: FakeClock) -> SqlUnitOfWork:
    return SqlUnitOfWork(file_session_factory, clock)


@pytest.fixture
def fixture_server() -> Iterator[FixtureServer]:
    """A local HTTP server serving robots.txt documents and bait pages.

    Loopback only, on an ephemeral port. Tests that use it must set
    ``retrieval.allow_private_addresses``, which is exactly why that switch
    exists and why ``Settings`` refuses it in production.
    """
    with FixtureServer() as server:
        yield server


PROJECT_ROOT: Final = Path(__file__).resolve().parents[1]
SETTINGS_PREFIX: Final = "ROBOTS_INTEL__"


def operator_settings(env_file: Path) -> Settings | None:
    """This machine's own settings: ``env_file`` plus the environment. ``None`` if unreadable."""
    try:
        return Settings(_env_file=env_file, environment="ci")  # type: ignore[call-arg]
    except ValueError:
        return None


OPERATOR_SETTINGS: Final = operator_settings(PROJECT_ROOT / ".env")
"""Read once, here, before ``only_the_settings_a_test_sets`` hides them from every test.

From the project folder, wherever pytest was started. Two kinds of test may ask for them, and both
do it by this name: one that launches this machine's real browser, and the opt-in ``live`` ones.
"""


def configured_camoufox_executable() -> str | None:
    """Where this machine's Camoufox is, for the launch tests. ``None``: the package's own location.

    Passed on explicitly by each test, so no test depends on the folder it runs in.
    """
    return OPERATOR_SETTINGS.retrieval.camoufox_executable if OPERATOR_SETTINGS is not None else None


@pytest.fixture(scope="session", autouse=True)
def only_the_settings_a_test_sets() -> Iterator[None]:
    """No test reads the project's ``.env`` or a ``ROBOTS_INTEL__`` variable it did not set itself.

    Without this, ``Settings()`` means "the defaults" on one machine and "whatever the operator
    configured" on the next. Session-wide so that module-scoped fixtures are covered too. A test
    that wants a variable sets it with ``monkeypatch``, which takes it away again afterwards.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(Settings.model_config, "env_file", None)
        for name in [name for name in os.environ if name.upper().startswith(SETTINGS_PREFIX)]:
            patch.delenv(name)
        yield


class _CurrentStderr(io.TextIOBase):
    """Whatever ``sys.stderr`` is at the moment of writing."""

    def write(self, text: str) -> int:
        return sys.stderr.write(text)

    def flush(self) -> None:
        sys.stderr.flush()


@pytest.fixture(scope="session", autouse=True)
def logs_go_to_the_running_test() -> Iterator[None]:
    """A logger set up by one test never writes to that test's closed output stream.

    Building the application configures structlog for the whole process, on the ``sys.stderr`` of
    the moment, and module loggers keep it. Under pytest that stream belongs to one test and is
    closed after it, so the next test to log failed with "I/O operation on closed file", and which
    test that was depended on the order they ran in.
    """
    original = structlog.PrintLoggerFactory

    def factory(file: TextIO | None = None) -> structlog.PrintLoggerFactory:
        del file  # the stream of whichever test configured logging
        return original(file=cast("TextIO", _CurrentStderr()))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(structlog, "PrintLoggerFactory", factory)
        yield


EXTRA_RUNG_SWITCHES: Final = tuple(
    f"ROBOTS_INTEL__RETRIEVAL__ENABLE_{name}" for name in ("CURL_CFFI", "PLAYWRIGHT", "CAMOUFOX")
)


@pytest.fixture
def http_only_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The rungs above http off, for a test that configures the application through the environment.

    They are on by default (ADR 0036), and a test that is not about them must not start a real
    browser because its fixture server happened to answer slowly.
    """
    for name in EXTRA_RUNG_SWITCHES:
        monkeypatch.setenv(name, "false")


@pytest.fixture
def local_settings(tmp_path: Path) -> Settings:
    """Settings aimed at a local fixture server.

    ``allow_private_addresses`` is on, which is the entire reason that switch
    exists: loopback is refused everywhere else, and ``Settings`` warns about it
    outside a test environment. The rate limit is raised so a test that makes
    several requests to one host does not spend a second per request proving
    politeness that ``tests/integration/test_rate_limiter.py`` proves directly.

    Only the http rung is on, for the reason in ``http_only_environment``. What a
    default installation does is proved in ``tests/integration/test_default_ladder.py``,
    from ``Settings`` with nothing set.
    """
    return Settings(
        environment="ci",
        database=DatabaseSettings(url=f"sqlite+aiosqlite:///{(tmp_path / 'run.db').as_posix()}"),
        retrieval=RetrievalSettings(
            allow_private_addresses=True,
            requests_per_second_per_host=10.0,
            timeout_seconds=5.0,
            enable_curl_cffi=False,
            enable_playwright=False,
            enable_camoufox=False,
            # A test that asks for Camoufox by name never looks up a public host by accident.
            camoufox_public_hosts=False,
        ),
    )


@pytest.fixture
async def local_container(local_settings: Settings) -> AsyncIterator[Container]:
    """A real container — real adapter, real guard, real database.

    Built through ``build_container`` rather than assembled here, so these tests
    exercise the wiring the CLI and the API actually get. A fixture that built
    its own graph could pass while the composition root was broken.
    """
    container = build_container(local_settings)
    async with container.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield container
    finally:
        await container.aclose()
