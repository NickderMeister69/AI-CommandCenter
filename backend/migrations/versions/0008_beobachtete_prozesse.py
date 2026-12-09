"""Prozess-ID und -Startzeit beobachteter Claude-Code-Sitzungen (ADR 0022).

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-09 12:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("observed_sessions") as batch:
        batch.add_column(sa.Column("process_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("process_started", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("observed_sessions") as batch:
        batch.drop_column("process_started")
        batch.drop_column("process_id")
