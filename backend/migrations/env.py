"""Alembic-Umgebung. Die Engine wird von aicc.db.run_migrations übergeben."""

from __future__ import annotations

from alembic import context
from sqlalchemy import Engine

from aicc import models  # noqa: F401 - registriert alle Tabellen in Base.metadata
from aicc.db import Base

target_metadata = Base.metadata


def run_migrations_online() -> None:
    engine = context.config.attributes.get("engine")
    if not isinstance(engine, Engine):
        raise RuntimeError(
            "Migrationen bitte über aicc.db.run_migrations bzw. 'python -m aicc migrate --target <revision>' starten."
        )
    is_sqlite = engine.dialect.name == "sqlite"
    with engine.connect() as connection:
        if is_sqlite:
            # SQLite baut Tabellen für ALTER TABLE neu auf (Batch-Modus). Mit aktiven Fremdschlüsseln
            # würde das Löschen der alten Tabelle über ON DELETE CASCADE abhängige Daten mitlöschen.
            # Daher während der Migration aus – und danach die Integrität ausdrücklich prüfen.
            # (PRAGMA foreign_keys wirkt nur außerhalb einer Transaktion.)
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.commit()
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,  # nötig für ALTER TABLE unter SQLite
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()
        connection.commit()
        if is_sqlite:
            violations = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.commit()
            if violations:
                raise RuntimeError(f"Fremdschlüssel-Verletzungen nach der Migration: {violations[:5]}")


if context.is_offline_mode():
    raise RuntimeError("Offline-Migrationen werden nicht unterstützt.")
run_migrations_online()
