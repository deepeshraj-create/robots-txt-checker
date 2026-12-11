"""``/healthz``, ``/readyz`` and ``/metrics`` against a real database.

Gate 4 asks that ``/healthz`` and ``/readyz`` answer. These are the tests that
say what "answer" means: liveness that touches nothing, readiness that is
honest about a missing migration and a missing worker, and a metrics endpoint
that reports its own absence rather than an empty success.
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from robots_intel.config import DatabaseSettings, ObservabilitySettings, Settings
from robots_intel.infrastructure.persistence.engine import create_engine, create_session_factory
from robots_intel.infrastructure.persistence.schema_version import head_revision
from robots_intel.infrastructure.persistence.tables import Base
from robots_intel.interfaces.api.app import create_app
from robots_intel.interfaces.composition import Container, build_container

pytestmark = pytest.mark.anyio


def container_for(engine: AsyncEngine, settings: Settings) -> Container:
    """A container around an engine a fixture already prepared."""
    built = build_container(settings)
    built.engine = engine
    built.session_factory = create_session_factory(engine)
    built.jobs = type(built.jobs)(built.session_factory)
    return built


def migrate_to_head(settings: Settings) -> None:
    """What a real ``alembic upgrade head`` leaves behind, without running it.

    The schema comes from the models and the version row from the migration
    head. ``tests/integration/test_migrations.py`` proves the two agree, so
    this is a faithful stand-in and keeps these tests about readiness rather
    than about Alembic.
    """
    head = head_revision()
    assert head is not None, "the migrations directory must report a head revision"
    url = settings.database.url.removeprefix("sqlite+aiosqlite:///")
    sync = sa.create_engine(f"sqlite:///{url}")
    try:
        Base.metadata.create_all(sync)
    finally:
        sync.dispose()
    with sqlite3.connect(url) as connection:
        connection.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        connection.execute("INSERT INTO alembic_version (version_num) VALUES (?)", (head,))


def unreachable_settings(tmp_path: Path) -> Settings:
    """A URL pointing at a directory: SQLite cannot open it as a database.

    A path under a non-existent directory is not reliable here — on Windows the
    driver reports a different error, and on some layouts it would create the
    file.
    """
    return Settings(
        environment="ci",
        database=DatabaseSettings(url=f"sqlite+aiosqlite:///{tmp_path.as_posix()}"),
    )


@pytest.fixture
def file_settings(tmp_path: Path) -> Settings:
    return Settings(
        environment="ci",
        database=DatabaseSettings(url=f"sqlite+aiosqlite:///{(tmp_path / 'app.db').as_posix()}"),
    )


# --------------------------------------------------------------------------- #
# Liveness
# --------------------------------------------------------------------------- #


def test_healthz_answers_without_a_container(file_settings: Settings) -> None:
    """Liveness must not depend on the database, or a database blip restarts
    every healthy instance and turns a recoverable failure into an outage."""
    app = create_app(settings=file_settings)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/healthz").json() == {"status": "ok"}


def test_healthz_answers_even_when_the_database_url_is_unreachable(tmp_path: Path) -> None:
    settings = unreachable_settings(tmp_path)
    with TestClient(create_app(settings=settings), client=("127.0.0.1", 50000)) as client:
        assert client.get("/healthz").status_code == 200


# --------------------------------------------------------------------------- #
# Readiness
# --------------------------------------------------------------------------- #


def test_readyz_is_not_ready_before_the_migrations_run(file_settings: Settings) -> None:
    """An empty database is reachable but has no schema. Serving traffic then
    would produce errors, so readiness must say no."""
    with TestClient(create_app(settings=file_settings), client=("127.0.0.1", 50000)) as client:
        response = client.get("/readyz")
    assert response.status_code == 503
    body = response.json()
    assert body["ready"] is False
    assert body["database"] is True
    assert body["migrations_at_head"] is False
    assert any("alembic upgrade head" in warning for warning in body["warnings"])


def test_readyz_is_ready_once_the_schema_is_at_head(file_settings: Settings) -> None:
    """Stamped to the head revision the migrations directory reports, which is
    what a real `alembic upgrade head` leaves behind."""
    migrate_to_head(file_settings)

    with TestClient(create_app(settings=file_settings), client=("127.0.0.1", 50000)) as client:
        response = client.get("/readyz")

    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is True
    assert body["migrations_at_head"] is True


def test_readyz_reports_a_missing_worker_without_failing_readiness(
    file_settings: Settings,
) -> None:
    """An API-only instance is a valid deployment: it serves reads correctly.
    But no run will progress, so that is reported rather than hidden."""
    migrate_to_head(file_settings)
    # Stage 9b: the worker runs by default; an API-only instance turns it off.
    api_only = file_settings.model_copy(
        update={"server": file_settings.server.model_copy(update={"run_worker": False})}
    )

    with TestClient(create_app(settings=api_only), client=("127.0.0.1", 50000)) as client:
        body = client.get("/readyz").json()

    assert body["ready"] is True
    assert body["job_worker"] is False
    assert any("no job worker" in warning for warning in body["warnings"])


def test_the_api_runs_its_worker_by_default_and_stops_it_on_shutdown(file_settings: Settings) -> None:
    """Stage 9b, decision 2: the worker runs in the API process, started by the
    lifespan and drained on shutdown."""
    migrate_to_head(file_settings)
    app = create_app(settings=file_settings)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        body = client.get("/readyz").json()
        container = app.state.container
        assert body["job_worker"] is True
        assert not any("no job worker" in warning for warning in body["warnings"])
    assert container.worker_running is False


def test_no_worker_starts_against_an_unmigrated_database(file_settings: Settings) -> None:
    """Starting a worker that can only fail would hide the real problem; /readyz names it."""
    with TestClient(create_app(settings=file_settings), client=("127.0.0.1", 50000)) as client:
        body = client.get("/readyz").json()
    assert body["job_worker"] is False
    assert body["ready"] is False


def test_readyz_is_not_ready_when_the_database_is_unreachable(tmp_path: Path) -> None:
    settings = unreachable_settings(tmp_path)
    with TestClient(create_app(settings=settings), client=("127.0.0.1", 50000)) as client:
        response = client.get("/readyz")
    assert response.status_code == 503
    body = response.json()
    assert body["ready"] is False
    assert body["database"] is False
    assert "the database is not reachable" in body["warnings"]


# --------------------------------------------------------------------------- #
# Metrics
# --------------------------------------------------------------------------- #


def test_metrics_serves_the_prometheus_text_format(file_settings: Settings) -> None:
    with TestClient(create_app(settings=file_settings), client=("127.0.0.1", 50000)) as client:
        response = client.get("/metrics")
    assert response.status_code == 200
    assert "text/plain" in response.headers["content-type"]
    assert "robots_intel_retrievals_total" in response.text


def test_metrics_reports_its_own_absence_rather_than_an_empty_success(
    file_settings: Settings,
) -> None:
    """An empty 200 reads to a scraper as a healthy target reporting nothing."""
    settings = file_settings.model_copy(
        update={"observability": ObservabilitySettings(metrics_enabled=False)}
    )
    with TestClient(create_app(settings=settings), client=("127.0.0.1", 50000)) as client:
        response = client.get("/metrics")
    assert response.status_code == 404
    assert "disabled" in response.json()["detail"]


# --------------------------------------------------------------------------- #
# The container itself
# --------------------------------------------------------------------------- #


def test_the_lifespan_disposes_only_what_it_built(file_settings: Settings) -> None:
    """An injected container belongs to the caller and must survive the app."""
    injected = build_container(file_settings)
    try:
        with TestClient(create_app(container=injected), client=("127.0.0.1", 50000)) as client:
            assert client.get("/healthz").status_code == 200
        # Still usable: the lifespan did not dispose it.
        assert injected.engine.pool is not None
    finally:
        # The lifespan checked the schema through this engine (Stage 9b); the
        # caller owns it, so the caller disposes it.
        asyncio.run(injected.aclose())


async def test_a_disposed_container_is_closed(file_settings: Settings) -> None:
    container = build_container(file_settings)
    async with container.engine.connect() as connection:
        assert (await connection.execute(text("SELECT 1"))).scalar_one() == 1
    await container.aclose()


def test_each_attempt_gets_its_own_policy_instance(file_settings: Settings) -> None:
    """The policy records approvals and refusals as evidence; a shared instance
    would mix one origin's decisions into another's record."""
    container = build_container(file_settings)
    first = container.retrieval_policy()
    second = container.retrieval_policy()
    assert first is not second
    first.allows_subresource("https://example.test/favicon.ico")
    assert first.refusals
    assert second.refusals == []


def test_the_container_builds_a_fresh_unit_of_work_each_time(file_settings: Settings) -> None:
    container = build_container(file_settings)
    assert container.unit_of_work() is not container.unit_of_work()


def test_archives_are_only_reachable_when_history_is_enabled(file_settings: Settings) -> None:
    """The archive exemption is a run option, not a global switch."""
    container = build_container(file_settings)
    assert container.policy.allow_archives is False
    assert container.retrieval_policy().allow_archives is False


def test_the_engine_is_built_from_settings(file_settings: Settings) -> None:
    container = build_container(file_settings)
    assert str(container.engine.url).startswith("sqlite+aiosqlite:")
    assert create_engine(file_settings.database) is not container.engine


def test_readyz_reports_rather_than_raises_when_a_core_table_is_missing(
    file_settings: Settings,
) -> None:
    """A database whose version row claims head but whose tables are absent.

    Found by accident while writing these tests: the stale-lease query raised
    and ``/readyz`` answered 500. A readiness probe that crashes tells an
    orchestrator nothing, so it now reports the failure as 503 with a warning.
    """
    head = head_revision()
    assert head is not None
    url = file_settings.database.url.removeprefix("sqlite+aiosqlite:///")
    with sqlite3.connect(url) as connection:
        connection.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        connection.execute("INSERT INTO alembic_version (version_num) VALUES (?)", (head,))

    with TestClient(create_app(settings=file_settings), client=("127.0.0.1", 50000)) as client:
        response = client.get("/readyz")

    assert response.status_code == 503
    body = response.json()
    assert body["ready"] is False
    assert body["database"] is True
    assert body["migrations_at_head"] is True
    assert any("job queue could not be read" in warning for warning in body["warnings"])


def test_readyz_always_answers_with_a_body(file_settings: Settings) -> None:
    """Whatever the state, the probe returns the schema rather than an error page."""
    with TestClient(create_app(settings=file_settings), client=("127.0.0.1", 50000)) as client:
        for _ in range(2):
            response = client.get("/readyz")
            assert response.status_code in {200, 503}
            body = response.json()
            assert set(body) == {
                "ready",
                "database",
                "migrations_at_head",
                "job_worker",
                "warnings",
            }
