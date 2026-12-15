"""Datenbankzugriff: Engine, Sessions, Migrationen.

Die Anwendung spricht ausschließlich über SQLAlchemy mit der Datenbank. SQLite ist der
lokale Standard; ein Wechsel (z. B. PostgreSQL) erfordert nur eine andere
AICC_DATABASE_URL und das Ausführen der Migrationen. SQLite-spezifische Einstellungen
sind auf `_configure_sqlite` beschränkt.

Migrationen laufen nie beim Start (ADR 0032): der Start prüft nur das Schema
(`ensure_schema_current`), migriert wird ausdrücklich mit `migrate_to` auf ein festes Ziel.
"""

from __future__ import annotations

import contextlib
import socket
import sqlite3
import sys
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import IO, Any

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, MetaData, create_engine, event, inspect
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

BACKEND_ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = BACKEND_ROOT / "migrations"

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def _configure_sqlite(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn: Any, _record: Any) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=5000")
        # Mit WAL sicher und deutlich schneller beim Schreiben (viele kleine Hook-Ereignisse)
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()


def make_engine(url: str) -> Engine:
    parsed = make_url(url)
    kwargs: dict[str, Any] = {}
    if parsed.get_backend_name() == "sqlite":
        kwargs["connect_args"] = {"check_same_thread": False}
        if parsed.database and parsed.database != ":memory:":
            Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, **kwargs)
    if parsed.get_backend_name() == "sqlite":
        _configure_sqlite(engine)
    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def alembic_config(engine: Engine) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.attributes["engine"] = engine
    return cfg


def run_migrations(engine: Engine) -> None:
    """Bringt das Schema auf den neuesten Stand (idempotent).

    Nur für Tests und kontrollierte interne Aufrufe – nie beim Start; im Betrieb `migrate_to`.
    """
    command.upgrade(alembic_config(engine), "head")


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def session_scope(factory: Callable[[], Session]) -> Iterator[Session]:
    session = factory()
    try:
        yield session
    finally:
        session.close()


# ------------------------------------------------------------------ Schema-Prüfung und Migration (ADR 0032)
class SchemaError(RuntimeError):
    """Das Schema der Datenbank passt nicht zum Programmstand – der Start wird verweigert."""


class MigrationRefused(RuntimeError):
    """Vorprüfung abgelehnt; an der Datenbank wurde nichts verändert."""


class MigrationFailed(RuntimeError):
    """Migration oder Nachprüfung fehlgeschlagen; `backup` ist die geprüfte Sicherung (falls erstellt)."""

    def __init__(self, message: str, backup: Path | None) -> None:
        super().__init__(message)
        self.backup = backup


@dataclass(frozen=True)
class SchemaStatus:
    database: str
    exists: bool
    tables: int  # ohne sqlite_*-Tabellen; 0 = leer
    current: str | None
    head: str
    pending: list[str]
    known: bool  # current ist diesem Programmstand bekannt (oder None)

    @property
    def state(self) -> str:
        if not self.exists or self.tables == 0:
            return "leer"
        if not self.known:
            return "unbekannt"
        return "aktuell" if self.current == self.head else "veraltet"

    @property
    def ok(self) -> bool:
        return self.state == "aktuell"

    def problem(self) -> str:
        """Verständliche Begründung, warum der Start verweigert wird (leer, wenn alles passt)."""
        cmd = "python -m aicc migrate"
        if self.state == "leer":
            return (
                f"Datenbank {self.database} ist nicht initialisiert (keine Tabellen). "
                f"Neuinstallation ausdrücklich anlegen: {cmd} --fresh-only --target head"
            )
        if self.state == "unbekannt":
            return (
                f"Datenbank {self.database} steht auf Revision {self.current}, die dieser "
                f"Programmstand nicht kennt (neueste bekannte: {self.head}) – vermutlich von einem "
                "anderen Branch oder neueren Stand. Kein automatisches Downgrade: passenden "
                "Programmstand verwenden oder Sicherung einspielen."
            )
        if self.state == "veraltet":
            return (
                f"Datenbank {self.database} steht auf Revision {self.current}, erwartet wird {self.head}. "
                f"Ausstehend: {', '.join(self.pending)}. Nach Prüfung ausdrücklich migrieren: "
                f"{cmd} --target {self.head}"
            )
        return ""


def _script_dir() -> ScriptDirectory:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    return ScriptDirectory.from_config(cfg)


def known_revisions() -> list[str]:
    """Alle Revisionen dieses Programmstands, älteste zuerst (lineare Historie)."""
    script = _script_dir()
    if len(script.get_heads()) != 1:
        raise SchemaError(f"Migrationen haben mehrere Köpfe: {script.get_heads()}")
    return [r.revision for r in reversed(list(script.walk_revisions()))]


def sqlite_path(url: str) -> Path | None:
    """Pfad der SQLite-Datei, sonst None (andere Datenbank oder :memory:)."""
    parsed = make_url(url)
    if parsed.get_backend_name() != "sqlite" or not parsed.database or parsed.database == ":memory:":
        return None
    return Path(parsed.database)


def _ro_connect(path: Path) -> sqlite3.Connection:
    """Nur lesend; legt keine Datei an und setzt keine PRAGMAs (anders als make_engine)."""
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def _tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
    return sorted(r[0] for r in rows)


def _revision(conn: sqlite3.Connection, tables: list[str]) -> str | None:
    if "alembic_version" not in tables:
        return None
    row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    return str(row[0]) if row else None


def _row_counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        # Tabellennamen stammen aus sqlite_master und werden gequotet.
        t: int(conn.execute(f'SELECT COUNT(*) FROM "{t.replace(chr(34), chr(34) * 2)}"').fetchone()[0])  # noqa: S608
        for t in _tables(conn)
    }


def _health_errors(conn: sqlite3.Connection) -> list[str]:
    """Ergebnis von integrity_check und foreign_key_check; leer = in Ordnung."""
    try:
        integrity = [str(r[0]) for r in conn.execute("PRAGMA integrity_check")]
        fks = conn.execute("PRAGMA foreign_key_check").fetchall()
    except sqlite3.DatabaseError as exc:
        return [f"Datenbank nicht lesbar: {exc}"]
    errors = [] if integrity == ["ok"] else [f"integrity_check: {'; '.join(integrity[:5])}"]
    if fks:
        errors.append(f"foreign_key_check: {len(fks)} Verletzung(en), z. B. {fks[0]}")
    return errors


def schema_status(url: str) -> SchemaStatus:
    """Aktuelle Revision, Head und ausstehende Migrationen – rein lesend, legt nichts an."""
    revisions = known_revisions()
    path = sqlite_path(url)
    if path is not None:
        exists = path.is_file()
        tables: list[str] = []
        current = None
        if exists:
            try:
                with contextlib.closing(_ro_connect(path)) as conn:
                    tables = _tables(conn)
                    current = _revision(conn, tables)
            except sqlite3.Error as exc:
                raise SchemaError(f"Datenbank {path} ist nicht lesbar: {exc}") from exc
        database = str(path.resolve())  # absolut: ein relativer Pfad hängt vom Arbeitsordner ab
    else:  # andere Datenbanken: über SQLAlchemy, ebenfalls nur lesend
        engine = create_engine(url)
        try:
            with engine.connect() as conn:
                tables = [t for t in inspect(conn).get_table_names() if not t.startswith("sqlite_")]
                current = MigrationContext.configure(conn).get_current_revision()
        finally:
            engine.dispose()
        exists, database = True, make_url(url).render_as_string(hide_password=True)
    known = current is None or current in revisions
    start = revisions.index(current) + 1 if current in revisions else 0
    return SchemaStatus(
        database=database,
        exists=exists,
        tables=len(tables),
        current=current,
        head=revisions[-1],
        pending=revisions[start:] if known else [],
        known=known,
    )


def ensure_schema_current(url: str) -> SchemaStatus:
    """Startschutz: SchemaError, wenn das Schema fehlt, veraltet oder unbekannt ist. Repariert nichts."""
    status = schema_status(url)
    if not status.ok:
        raise SchemaError(status.problem())
    return status


def lock_path(db: Path) -> Path:
    return db.with_name(db.name + ".lock")


class SchemaLock:
    """Exklusive Sperre auf Betriebssystemebene (msvcrt bzw. flock).

    Backend und Migration nehmen dieselbe Sperre; das Betriebssystem gibt sie auch frei, wenn der
    Prozess abstürzt. Die Sperrdatei selbst bleibt liegen, sie enthält nichts.
    """

    def __init__(self, file: IO[bytes]) -> None:
        self._file: IO[bytes] | None = file

    @classmethod
    def try_acquire(cls, path: Path) -> SchemaLock | None:
        path.parent.mkdir(parents=True, exist_ok=True)
        file = path.open("a+b")
        try:
            if sys.platform == "win32":
                import msvcrt

                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            file.close()
            return None
        return cls(file)

    def release(self) -> None:
        if self._file is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                self._file.seek(0)
                msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
        finally:
            self._file.close()
            self._file = None


def port_in_use(host: str, port: int) -> bool:
    """Prüft per bind, ob ein Server (z. B. das laufende Backend) den Port hält – sendet nichts dorthin."""
    try:
        socket.create_server((host, port)).close()
    except OSError:
        return True
    return False


@dataclass(frozen=True)
class MigrationResult:
    previous: str | None
    target: str
    backup: Path | None
    changed: bool


def _backup(path: Path, target: str) -> Path:
    """Sicherung mit sqlite3 Connection.backup() nach <db-ordner>/backups/."""
    folder = path.parent / "backups"
    folder.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = folder / f"{path.stem}-vor-{target}-{stamp}.db"
    n = 1
    while dest.exists():
        n += 1
        dest = folder / f"{path.stem}-vor-{target}-{stamp}-{n}.db"
    with contextlib.closing(_ro_connect(path)) as src, contextlib.closing(sqlite3.connect(dest)) as dst:
        src.backup(dst)
    return dest


def _verify_backup(backup: Path, source: Path, revision: str | None) -> dict[str, int]:
    """Spielt die Sicherung in eine temporäre Datenbank zurück und vergleicht sie mit der Quelle."""
    with contextlib.closing(_ro_connect(source)) as conn:
        expected = _row_counts(conn)
    with tempfile.TemporaryDirectory(prefix="aicc-restore-") as tmp:
        restored = Path(tmp) / "restore.db"
        with (
            contextlib.closing(_ro_connect(backup)) as src,
            contextlib.closing(sqlite3.connect(restored)) as dst,
        ):
            src.backup(dst)
        with contextlib.closing(sqlite3.connect(restored)) as conn:
            errors = _health_errors(conn)
            rev = _revision(conn, _tables(conn))
            counts = _row_counts(conn)
    if errors:
        raise MigrationRefused(f"Sicherung {backup} fehlerhaft: {'; '.join(errors)}")
    if rev != revision or counts != expected:
        raise MigrationRefused(
            f"Sicherung {backup} weicht ab (Revision {rev} statt {revision} oder andere Zeilenzahlen)"
        )
    return expected


def migrate_to(
    url: str, target: str, *, fresh_only: bool = False, host: str = "127.0.0.1", port: int | None = None
) -> MigrationResult:
    """Kontrollierte Migration auf genau `target` (eine Revision oder ausdrücklich „head“).

    Ablauf: Ziel prüfen → Port frei → Sperre → Zustand prüfen → integrity/foreign_key_check →
    Sicherung → Sicherung durch Wiederherstellung prüfen → upgrade → Revision, Integrität,
    Fremdschlüssel und Zeilenzahlen nachprüfen. Kein Downgrade, keine automatische Wiederherstellung.
    """
    path = sqlite_path(url)
    if path is None:
        raise MigrationRefused("Kontrollierte Migration ist nur für SQLite-Dateien umgesetzt.")
    revisions = known_revisions()
    goal = revisions[-1] if target == "head" else target
    if goal not in revisions:
        raise MigrationRefused(f"Unbekanntes Ziel „{target}“. Bekannt: {', '.join(revisions)} oder head.")
    if port is not None and port_in_use(host, port):
        raise MigrationRefused(
            f"Port {host}:{port} ist belegt – läuft das Backend? Erst beenden, dann migrieren."
        )
    lock = SchemaLock.try_acquire(lock_path(path))
    if lock is None:
        raise MigrationRefused(f"Sperre {lock_path(path)} ist belegt – Backend oder Migration läuft bereits.")
    try:
        return _migrate_locked(url, path, goal, revisions, fresh_only)
    finally:
        lock.release()


def _migrate_locked(
    url: str, path: Path, goal: str, revisions: list[str], fresh_only: bool
) -> MigrationResult:
    status = schema_status(url)
    if not status.known:
        raise MigrationRefused(status.problem())
    empty = status.state == "leer"
    if fresh_only and not empty:
        raise MigrationRefused(
            f"--fresh-only ist nur für eine leere Datenbank erlaubt; {path} hat {status.tables} Tabelle(n)."
        )
    if not fresh_only and empty:
        raise MigrationRefused(status.problem())
    current_idx = revisions.index(status.current) if status.current else -1
    goal_idx = revisions.index(goal)
    if goal_idx < current_idx:
        raise MigrationRefused(
            f"Ziel {goal} liegt vor der aktuellen Revision {status.current}; kein Downgrade."
        )
    if goal_idx == current_idx:
        return MigrationResult(status.current, goal, None, changed=False)

    backup: Path | None = None
    before: dict[str, int] = {}
    if not fresh_only:
        with contextlib.closing(_ro_connect(path)) as conn:
            errors = _health_errors(conn)
        if errors:
            raise MigrationRefused(f"Vorprüfung fehlgeschlagen: {'; '.join(errors)}")
        try:
            backup = _backup(path, goal)
        except (OSError, sqlite3.Error) as exc:
            raise MigrationRefused(f"Sicherung fehlgeschlagen: {exc}") from exc
        try:
            before = _verify_backup(backup, path, status.current)
        except sqlite3.Error as exc:
            raise MigrationRefused(f"Sicherung {backup} nicht lesbar: {exc}") from exc

    engine = make_engine(url)
    try:
        command.upgrade(alembic_config(engine), goal)
    except Exception as exc:
        raise MigrationFailed(f"Migration auf {goal} fehlgeschlagen: {exc}", backup) from exc
    finally:
        engine.dispose()

    with contextlib.closing(_ro_connect(path)) as conn:
        problems = _health_errors(conn)
        rev = _revision(conn, _tables(conn))
        after = _row_counts(conn)
    if rev != goal:
        problems.append(f"Revision {rev} statt {goal}")
    lost = [f"{t} ({n} → {after.get(t)})" for t, n in before.items() if after.get(t) != n]
    if lost:
        problems.append(f"Zeilenzahlen geändert: {', '.join(lost)}")
    if problems:
        raise MigrationFailed(
            f"Nachprüfung nach Migration auf {goal} fehlgeschlagen: {'; '.join(problems)}", backup
        )
    return MigrationResult(status.current, goal, backup, changed=True)
