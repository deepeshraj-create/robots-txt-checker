"""origin skipped adapters

ADR 0029: the retrieval methods a run chose but the ladder could not use for an
origin (not installed, not on the browser allow-list, failed to launch), with
the reason, stored with the origin so a report never has to guess whether a
method was tried. One nullable JSON column; ``NULL`` on rows stored before it
means "not recorded". Reversible: the downgrade drops only this column.

Revision ID: b7e3c1d9a2f4
Revises: 65f9f365e9b2
Created: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7e3c1d9a2f4"
down_revision: str | None = "65f9f365e9b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("origins") as batch:
        batch.add_column(sa.Column("skipped_adapters", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("origins") as batch:
        batch.drop_column("skipped_adapters")
