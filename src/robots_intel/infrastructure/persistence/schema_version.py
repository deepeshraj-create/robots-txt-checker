"""Is the database schema at the migration head?

``/readyz`` needs to answer this without running a migration and without
importing the FastAPI app into Alembic or the reverse. It reads the head
revision from the ``migrations/`` directory on disk and compares it to the
``alembic_version`` row the database carries.

A mismatch is a real readiness failure: the code expects columns the database
may not have, so serving traffic would produce errors rather than slowness.
"""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

__all__ = ["SchemaVersion", "head_revision", "read_schema_version"]

PROJECT_ROOT = Path(__file__).resolve().parents[4]
"""The repository root: ``src/robots_intel/infrastructure/persistence`` → up 4."""


class SchemaVersion:
    """What the database says, what the code expects, and whether they agree."""

    __slots__ = ("applied", "expected")

    def __init__(self, *, applied: str | None, expected: str | None) -> None:
        self.applied = applied
        self.expected = expected

    @property
    def at_head(self) -> bool:
        """Unknown on either side is not "at head": readiness must not guess."""
        return self.applied is not None and self.applied == self.expected

    def describe(self) -> str:
        if self.at_head:
            return f"schema at head ({self.applied})"
        if self.applied is None:
            return "no alembic_version row: run `uv run alembic upgrade head`"
        if self.expected is None:
            return "could not read the migration head from migrations/"
        return f"schema at {self.applied}, head is {self.expected}: run `uv run alembic upgrade head`"


def head_revision(project_root: Path | None = None) -> str | None:
    """The head revision in ``migrations/``, or ``None`` if it cannot be read.

    Never raises: a packaged deployment without the migrations directory should
    report an unknown head, not fail to start.
    """
    root = project_root or PROJECT_ROOT
    script_location = root / "migrations"
    if not script_location.is_dir():
        return None
    try:
        config = Config()
        config.set_main_option("script_location", str(script_location))
        return ScriptDirectory.from_config(config).get_current_head()
    except Exception:  # pragma: no cover - a broken migrations tree reports unknown
        return None


async def read_schema_version(engine: AsyncEngine, *, project_root: Path | None = None) -> SchemaVersion:
    """Compare the applied revision to the head. Never raises."""
    expected = head_revision(project_root)
    applied: str | None = None
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text("SELECT version_num FROM alembic_version"))
            row = result.first()
            applied = None if row is None else str(row[0])
    except Exception:  # the table is absent before the first migration
        applied = None
    return SchemaVersion(applied=applied, expected=expected)
