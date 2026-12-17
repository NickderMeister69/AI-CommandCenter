"""Aufgabenkomplexität dauerhaft speichern (ADR 0031, Phase 2 Etappe 4d).

Bestehende Aufgaben bleiben NULL (nicht eingestuft) und gelten bei Freigaben weiter als „complex“.
Keine automatische Einstufung des Altbestands.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-14 22:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.add_column(
            sa.Column(
                "complexity",
                sa.Enum(
                    "simple",
                    "normal",
                    "complex",
                    name="task_complexity",
                    native_enum=False,
                    create_constraint=True,
                    length=32,
                ),
                nullable=True,
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.drop_constraint(op.f("ck_tasks_task_complexity"), type_="check")
        batch_op.drop_column("complexity")
