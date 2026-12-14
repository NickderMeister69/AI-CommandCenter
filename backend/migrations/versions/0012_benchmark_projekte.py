"""Dauerhafte Kennzeichnung der Arbeitsprojekte des Benchmarks (ADR 0029, Nachtrag P3-7).

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-14 18:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("projects") as batch_op:
        batch_op.add_column(sa.Column("benchmark", sa.Boolean(), server_default="0", nullable=False))
    # Altdaten: Arbeitsprojekte sind Projekte, an deren Aufgaben ein Benchmark-Durchgang hängt und die
    # keine anderen Aufgaben haben. Gemischte Projekte (vor 0012 per Name übernommene Benutzerprojekte)
    # bleiben unmarkiert und aktiv: eine Markierung wäre nicht mehr reaktivierbar.
    op.execute(
        "UPDATE projects SET benchmark = 1 WHERE "
        "EXISTS (SELECT 1 FROM tasks t JOIN benchmark_runs b ON b.task_id = t.id "
        "WHERE t.project_id = projects.id) AND "
        "NOT EXISTS (SELECT 1 FROM tasks t WHERE t.project_id = projects.id AND NOT EXISTS "
        "(SELECT 1 FROM benchmark_runs b WHERE b.task_id = t.id))"
    )
    # Erkannte Arbeitsprojekte sofort archivieren (0011 hatte alle Projekte auf 'active' gesetzt).
    op.execute("UPDATE projects SET status = 'archived' WHERE benchmark = 1")


def downgrade() -> None:
    # Der Status bleibt bewusst stehen: die Spalte gehört zu 0011, archiviert ist auch dort gültig.
    with op.batch_alter_table("projects") as batch_op:
        batch_op.drop_column("benchmark")
