"""Ausführungsversuche je Aufgabe, Fehlerart je Lauf, höchstens ein aktiver Lauf je Aufgabe (ADR 0026).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-13 18:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Eingefroren: Stand von ACTIVE_RUN_STATES bei dieser Migration (Migrationen importieren keine App-Logik).
_ACTIVE = "status IN ('queued', 'running')"


def upgrade() -> None:
    conn = op.get_bind()
    # Zuerst prüfen, dann ändern: DDL ist unter SQLite nicht zuverlässig transaktional. Ein Abbruch
    # hier lässt Schema und Revision (0009) unverändert.
    duplicates = conn.execute(
        sa.text(
            "SELECT task_id, count(*) FROM runs WHERE status IN ('queued', 'running') "
            "GROUP BY task_id HAVING count(*) > 1"
        )
    ).fetchall()
    if duplicates:
        listed = ", ".join(f"{task_id} ({n} aktive Läufe)" for task_id, n in duplicates[:20])
        raise RuntimeError(
            "Migration 0010 abgebrochen: Aufgaben mit mehreren aktiven Läufen (queued/running): "
            f"{listed}. Bitte diese Läufe zuerst klären; die Datenbank wurde nicht verändert."
        )

    op.add_column("tasks", sa.Column("attempts", sa.Integer(), server_default="0", nullable=False))
    op.add_column("runs", sa.Column("failure_kind", sa.String(length=32), nullable=True))

    # Altdaten: Anzahl vorhandener Läufe je Aufgabe; ohne Lauf bleibt 0. failure_kind bleibt NULL
    # (unbekannt) – nachträglich nicht ehrlich ableitbar (ADR 0004).
    conn.execute(
        sa.text("UPDATE tasks SET attempts = (SELECT count(*) FROM runs WHERE runs.task_id = tasks.id)")
    )

    op.create_index(
        op.f("uq_runs_task_id_active"),
        "runs",
        ["task_id"],
        unique=True,
        sqlite_where=sa.text(_ACTIVE),
    )


def downgrade() -> None:
    op.drop_index(op.f("uq_runs_task_id_active"), table_name="runs")
    with op.batch_alter_table("runs") as batch_op:
        batch_op.drop_column("failure_kind")
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.drop_column("attempts")
