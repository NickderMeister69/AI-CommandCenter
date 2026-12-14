"""Mehrere Pfade je Projekt, Projektstatus (aktiv/archiviert), Repository-Adresse (ADR 0029).

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-14 10:00:00
"""

from __future__ import annotations

import ntpath
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _path_key(path: str) -> str:
    # Eingefroren: Stand von aicc.domain.paths.path_key bei dieser Migration (keine App-Logik importieren).
    p = path.strip().replace("/", "\\")
    if p.upper().startswith("\\\\?\\UNC\\"):
        p = "\\\\" + p[8:]
    elif p.startswith("\\\\?\\"):
        p = p[4:]
    return ntpath.normcase(ntpath.normpath(p))


def upgrade() -> None:
    conn = op.get_bind()
    projects = conn.execute(sa.text("SELECT id, name, path FROM projects ORDER BY name")).fetchall()
    # Zuerst prüfen, dann ändern: DDL ist unter SQLite nicht zuverlässig transaktional. Ein Abbruch
    # hier lässt Schema und Revision (0010) unverändert.
    by_key: dict[str, list[str]] = defaultdict(list)
    for _id, name, path in projects:
        by_key[_path_key(path or "")].append(name)
    clashes = {key: names for key, names in by_key.items() if len(names) > 1}
    if clashes:
        listed = "; ".join(f"{', '.join(names)} → {key}" for key, names in list(clashes.items())[:20])
        raise RuntimeError(
            "Migration 0011 abgebrochen: mehrere Projekte haben denselben Ordner: "
            f"{listed}. Bitte zuerst einen der Pfade ändern; die Datenbank wurde nicht verändert."
        )

    with op.batch_alter_table("projects") as batch_op:
        batch_op.add_column(
            sa.Column(
                "status",
                sa.Enum(
                    "active",
                    "archived",
                    name="project_status",
                    native_enum=False,
                    create_constraint=True,
                    length=32,
                ),
                server_default="active",
                nullable=False,
            )
        )
        batch_op.add_column(sa.Column("repo_url", sa.Text(), nullable=True))

    op.create_table(
        "project_paths",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("path_key", sa.Text(), nullable=False),
        sa.Column("is_primary", sa.Boolean(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_project_paths_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project_paths")),
        sa.UniqueConstraint("path_key", name=op.f("uq_project_paths_path_key")),
    )
    op.create_index(op.f("ix_project_paths_project_id"), "project_paths", ["project_id"], unique=False)
    op.create_index(
        op.f("uq_project_paths_primary"),
        "project_paths",
        ["project_id"],
        unique=True,
        sqlite_where=sa.text("is_primary = 1"),
    )

    # Altdaten: je Projekt genau ein primärer Eintrag = projects.path (Eindeutigkeit oben geprüft).
    # Format wie SQLAlchemys SQLite-DateTime; TZDateTime liest es als UTC.
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
    for project_id, _name, path in projects:
        conn.execute(
            sa.text(
                "INSERT INTO project_paths (project_id, path, path_key, is_primary, created_at) "
                "VALUES (:pid, :path, :key, 1, :now)"
            ),
            {"pid": project_id, "path": path or "", "key": _path_key(path or ""), "now": now},
        )


def downgrade() -> None:
    op.drop_index(op.f("uq_project_paths_primary"), table_name="project_paths")
    op.drop_index(op.f("ix_project_paths_project_id"), table_name="project_paths")
    op.drop_table("project_paths")
    with op.batch_alter_table("projects") as batch_op:
        batch_op.drop_constraint(op.f("ck_projects_project_status"), type_="check")
        batch_op.drop_column("repo_url")
        batch_op.drop_column("status")
