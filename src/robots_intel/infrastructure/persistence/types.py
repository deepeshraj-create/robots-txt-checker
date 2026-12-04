"""Column types that behave the same on SQLite and PostgreSQL.

Two differences between the backends would otherwise leak into the domain:

* SQLite has no timezone-aware timestamp type, so a value written as
  ``2026-12-04T22:15:30+00:00`` comes back naive. A naive timestamp cannot be
  compared with one from another run, and the evidence codec refuses to store
  one, so ``TzDateTime`` normalises to UTC on the way in and re-attaches UTC on
  the way out.
* ``JSON`` on PostgreSQL would be ``json``, not ``jsonb``, unless asked. The
  evidence documents are read whole and never queried by key, so plain ``JSON``
  is the right choice on both and is kept deliberately.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, Dialect, TypeDecorator

__all__ = ["TzDateTime"]


class TzDateTime(TypeDecorator[datetime]):
    """A timestamp that is always timezone-aware, stored in UTC."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, _dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            msg = (
                "a naive datetime reached the database layer. Timestamps come from the Clock "
                "port and are always timezone-aware; this is a bug, not bad input."
            )
            raise ValueError(msg)
        return value.astimezone(UTC)

    def process_result_value(self, value: Any, _dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if not isinstance(value, datetime):  # pragma: no cover - driver contract
            msg = f"expected a datetime from the driver, got {type(value).__name__}"
            raise TypeError(msg)
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
