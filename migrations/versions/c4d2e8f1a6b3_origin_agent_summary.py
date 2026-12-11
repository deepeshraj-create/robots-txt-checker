"""origin agent summary

ADR 0035: our own crawler's group match (matched / wildcard / no_match / not_applicable), the
rule counts of that group, the whole file's Allow, Disallow, Sitemap and group counts, and the
content validity, stored beside the origin's statuses so a listing can show "retrieved" and
"no match" side by side without reparsing. Every column is nullable; ``NULL`` on rows stored
before this migration means "not recorded". Reversible: the downgrade drops only these columns.

Revision ID: c4d2e8f1a6b3
Revises: b7e3c1d9a2f4
Created: 2026-12-11
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "c4d2e8f1a6b3"
down_revision: str | None = "b7e3c1d9a2f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS: tuple[tuple[str, sa.types.TypeEngine[Any]], ...] = (
    ("content_validity", sa.String(48)),
    ("agent_token", sa.String(128)),
    ("agent_match", sa.String(16)),
    ("agent_matched_token", sa.String(128)),
    ("agent_group_lines", sa.JSON()),
    ("agent_allow", sa.Integer()),
    ("agent_disallow", sa.Integer()),
    ("file_allow", sa.Integer()),
    ("file_disallow", sa.Integer()),
    ("file_sitemaps", sa.Integer()),
    ("file_groups", sa.Integer()),
)


def upgrade() -> None:
    with op.batch_alter_table("origins") as batch:
        for name, kind in _COLUMNS:
            batch.add_column(sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("origins") as batch:
        for name, _kind in reversed(_COLUMNS):
            batch.drop_column(name)
