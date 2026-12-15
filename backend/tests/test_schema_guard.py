"""ADR 0032: Der Start migriert nie; Migrationen nur ausdrücklich, mit Ziel, Sicherung und Sperre.

Alle Datenbanken liegen in tmp_path. conftest.isolate_database verhindert zusätzlich jeden Zugriff auf
backend/data/.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import socket
import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from aicc import db, desktop
from aicc.__main__ import main
from aicc.config import Settings, get_settings
from aicc.db import (
    MigrationFailed,
    MigrationRefused,
    SchemaError,
    SchemaLock,
    alembic_config,
    known_revisions,
    lock_path,
    make_engine,
    migrate_to,
    schema_status,
)
from aicc.main import create_app
from tests.conftest import BASE_URL, CLIENT_HEADERS
from tests.test_migrations import _insert_run, _insert_task

HEAD = known_revisions()[-1]


def _db_at(path: Path, revision: str) -> str:
    url = f"sqlite:///{path}"
    engine = make_engine(url)
    try:
        command.upgrade(alembic_config(engine), revision)
    finally:
        engine.dispose()
    return url


def _settings(tmp_path: Path, url: str, **extra: Any) -> Settings:
    return Settings(
        database_url=url,
        runs_dir=str(tmp_path / "runs"),
        worktrees_dir=str(tmp_path / "wt"),
        frontend_dist=str(tmp_path / "keine-oberflaeche"),
        hook_token_file=str(tmp_path / "hook_token"),
        log_json=False,
        agent_health_interval_s=0,
        observe_watch_interval_s=0,
        **extra,
    )


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _revision(path: Path) -> str | None:
    return schema_status(f"sqlite:///{path}").current


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def cli_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """CLI auf eine Temp-Datenbank und einen freien Port (nie 8765, dort läuft evtl. das echte Backend)."""
    path = tmp_path / "cli.db"
    monkeypatch.setenv("AICC_DATABASE_URL", f"sqlite:///{path}")
    monkeypatch.setenv("AICC_PORT", str(_free_port()))
    monkeypatch.setenv("AICC_HOOK_TOKEN_FILE", str(tmp_path / "token"))
    get_settings.cache_clear()
    yield path
    get_settings.cache_clear()


@pytest.fixture
def upgrades(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Zeichnet jeden Aufruf von alembic.command.upgrade auf (und führt ihn weiter aus)."""
    calls: list[str] = []
    real = command.upgrade

    def recording(config: Any, revision: str, *args: Any, **kwargs: Any) -> None:
        calls.append(revision)
        real(config, revision, *args, **kwargs)

    monkeypatch.setattr(command, "upgrade", recording)
    return calls


# ------------------------------------------------------------------ Startschutz
def test_normal_start_runs_no_migration(settings: Settings, upgrades: list[str]) -> None:
    with TestClient(create_app(settings), base_url=BASE_URL, headers=CLIENT_HEADERS) as client:
        assert client.get("/api/health").status_code == 200
    assert upgrades == []


def test_older_revision_blocks_start_and_stays_unchanged(tmp_path: Path, upgrades: list[str]) -> None:
    path = tmp_path / "alt.db"
    url = _db_at(path, "0012")
    upgrades.clear()
    before = _sha(path)
    with pytest.raises(SchemaError, match=f"0012.*{HEAD}.*--target {HEAD}"):
        create_app(_settings(tmp_path, url))
    assert upgrades == []
    assert _sha(path) == before
    assert _revision(path) == "0012"


def test_missing_or_empty_database_needs_explicit_init(tmp_path: Path) -> None:
    missing = tmp_path / "neu" / "fehlt.db"
    with pytest.raises(SchemaError, match=r"nicht initialisiert.*--fresh-only --target head"):
        create_app(_settings(tmp_path, f"sqlite:///{missing}"))
    assert not missing.exists()
    assert not missing.parent.exists()  # auch kein Ordner angelegt

    empty = tmp_path / "leer.db"
    empty.touch()
    with pytest.raises(SchemaError, match="nicht initialisiert"):
        create_app(_settings(tmp_path, f"sqlite:///{empty}"))
    assert empty.stat().st_size == 0


def _stamp_unknown(path: Path, revision: str = "0014") -> None:
    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.execute("UPDATE alembic_version SET version_num = ?", (revision,))
        conn.commit()


def test_status_shows_absolute_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # relativer Standardpfad: Status muss zeigen, welche Datei gemeint ist
    assert schema_status("sqlite:///./data/rel.db").database == str((tmp_path / "data" / "rel.db").resolve())


def test_unknown_revision_blocks_start_and_migration(tmp_path: Path) -> None:
    path = tmp_path / "zukunft.db"
    url = _db_at(path, HEAD)
    _stamp_unknown(path)
    with pytest.raises(SchemaError, match=r"0014.*nicht kennt.*Kein automatisches Downgrade"):
        create_app(_settings(tmp_path, url))
    with pytest.raises(MigrationRefused, match="0014"):
        migrate_to(url, "head")
    assert _revision(path) == "0014"
    assert not (tmp_path / "backups").exists()


def test_lock_held_blocks_backend_start(tmp_path: Path, settings: Settings) -> None:
    path = db.sqlite_path(settings.database_url)
    assert path is not None
    lock = SchemaLock.try_acquire(lock_path(path))
    assert lock is not None
    try:
        app = create_app(settings)
        with (
            pytest.raises(SchemaError, match="Sperre"),
            TestClient(app, base_url=BASE_URL, headers=CLIENT_HEADERS),
        ):
            pass
        assert "Sperre" in app.state.startup_error
    finally:
        lock.release()
    with TestClient(create_app(settings), base_url=BASE_URL, headers=CLIENT_HEADERS) as client:
        assert client.get("/api/health").status_code == 200


def test_running_backend_holds_lock_so_migration_is_refused(settings: Settings) -> None:
    path = db.sqlite_path(settings.database_url)
    assert path is not None
    with TestClient(create_app(settings), base_url=BASE_URL, headers=CLIENT_HEADERS):
        assert SchemaLock.try_acquire(lock_path(path)) is None
        with pytest.raises(MigrationRefused, match="Sperre"):
            migrate_to(settings.database_url, "head")
    lock = SchemaLock.try_acquire(lock_path(path))  # nach dem Beenden wieder frei
    assert lock is not None
    lock.release()


# ------------------------------------------------------------------ Kontrollierte Migration
def _with_data(path: Path, revision: str) -> str:
    url = _db_at(path, revision)
    engine = make_engine(url)
    with engine.begin() as conn:
        _insert_task(conn, "t1")
        _insert_run(conn, "r1", "t1", "succeeded")
    engine.dispose()
    return url


def test_migrate_to_fixed_target_not_head(tmp_path: Path, upgrades: list[str]) -> None:
    path = tmp_path / "m.db"
    url = _with_data(path, "0011")
    upgrades.clear()
    result = migrate_to(url, "0012")
    assert upgrades == ["0012"]
    assert result.changed and result.previous == "0011" and result.target == "0012"
    assert _revision(path) == "0012"  # nicht weiter als verlangt
    assert result.backup is not None and result.backup.parent == tmp_path / "backups"
    assert _revision(result.backup) == "0011"
    with contextlib.closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
    assert not lock_path(path).exists() or SchemaLock.try_acquire(lock_path(path)) is not None


def test_migrate_same_target_is_noop_and_downgrade_refused(tmp_path: Path) -> None:
    path = tmp_path / "m.db"
    url = _db_at(path, HEAD)
    result = migrate_to(url, HEAD)
    assert not result.changed and result.backup is None
    with pytest.raises(MigrationRefused, match="kein Downgrade"):
        migrate_to(url, "0012")
    assert _revision(path) == HEAD


@pytest.mark.parametrize("target", ["0099", "", "HEAD", "0013x"])
def test_unknown_target_rejected(tmp_path: Path, target: str) -> None:
    path = tmp_path / "m.db"
    url = _db_at(path, "0012")
    before = _sha(path)
    with pytest.raises(MigrationRefused, match="Unbekanntes Ziel"):
        migrate_to(url, target)
    assert _sha(path) == before


def test_backup_is_restorable_and_tampering_is_detected(tmp_path: Path) -> None:
    path = tmp_path / "m.db"
    url = _with_data(path, "0011")
    result = migrate_to(url, "0012")
    assert result.backup is not None
    # Wiederherstellung: Sicherung zurückkopieren ergibt wieder Stand 0011 mit allen Daten
    restored = tmp_path / "restored.db"
    shutil.copyfile(result.backup, restored)
    assert _revision(restored) == "0011"
    with contextlib.closing(sqlite3.connect(restored)) as conn:
        assert conn.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    # Die Prüfung erkennt eine abweichende Sicherung
    db._verify_backup(result.backup, result.backup, "0011")
    with contextlib.closing(sqlite3.connect(restored)) as conn:
        conn.execute("DELETE FROM runs")
        conn.commit()
    with pytest.raises(MigrationRefused, match="weicht ab"):
        db._verify_backup(restored, result.backup, "0011")


def test_backup_failure_prevents_migration(tmp_path: Path) -> None:
    path = tmp_path / "m.db"
    url = _db_at(path, "0012")
    (tmp_path / "backups").write_text("kein Ordner", encoding="utf-8")  # mkdir schlägt fehl
    before = _sha(path)
    with pytest.raises(MigrationRefused, match="Sicherung fehlgeschlagen"):
        migrate_to(url, "head")
    assert _sha(path) == before
    assert _revision(path) == "0012"


def test_backup_verification_failure_prevents_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, upgrades: list[str]
) -> None:
    path = tmp_path / "m.db"
    url = _db_at(path, "0012")
    upgrades.clear()

    def broken_backup(source: Path, target: str) -> Path:
        dest = tmp_path / "kaputt.db"
        dest.write_bytes(b"keine Datenbank")
        return dest

    monkeypatch.setattr(db, "_backup", broken_backup)
    with pytest.raises(MigrationRefused):
        migrate_to(url, "head")
    assert upgrades == []
    assert _revision(path) == "0012"


def test_foreign_key_violation_prevents_migration(tmp_path: Path, upgrades: list[str]) -> None:
    path = tmp_path / "fk.db"
    url = _db_at(path, "0012")
    upgrades.clear()
    plain = create_engine(url)  # ohne PRAGMA foreign_keys=ON
    with plain.begin() as conn:
        _insert_task(conn, "t1")
        _insert_run(conn, "r1", "gibt-es-nicht", "succeeded")
    plain.dispose()
    before = _sha(path)
    with pytest.raises(MigrationRefused, match="foreign_key_check"):
        migrate_to(url, "head")
    assert upgrades == []
    assert _sha(path) == before
    assert not (tmp_path / "backups").exists()


def test_integrity_failure_prevents_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, upgrades: list[str]
) -> None:
    # Gekennzeichnete Simulation: eine echte beschädigte Datei lässt sich nicht verlässlich erzeugen.
    path = tmp_path / "m.db"
    url = _db_at(path, "0012")
    upgrades.clear()
    monkeypatch.setattr(db, "_health_errors", lambda conn: ["integrity_check: Seite 7 defekt (Test)"])
    with pytest.raises(MigrationRefused, match="integrity_check"):
        migrate_to(url, "head")
    assert upgrades == []
    assert _revision(path) == "0012"


def test_corrupt_file_prevents_migration(tmp_path: Path) -> None:
    path = tmp_path / "kaputt.db"
    path.write_bytes(b"SQLite format 3\x00" + b"\xff" * 2000)
    with pytest.raises((MigrationRefused, SchemaError)):
        migrate_to(f"sqlite:///{path}", "head")


def test_failing_migration_keeps_db_and_reports_verified_backup(tmp_path: Path) -> None:
    path = tmp_path / "m.db"
    url = _db_at(path, "0009")
    engine = make_engine(url)
    with engine.begin() as conn:  # zwei aktive Runs: Migration 0010 bricht bewusst ab
        _insert_task(conn, "t1")
        _insert_run(conn, "r1", "t1", "running")
        _insert_run(conn, "r2", "t1", "queued")
    engine.dispose()
    with pytest.raises(MigrationFailed, match="0010") as info:
        migrate_to(url, "0010")
    assert _revision(path) == "0009"
    backup = info.value.backup
    assert backup is not None and backup.is_file()
    db._verify_backup(backup, path, "0009")  # Sicherung entspricht dem unveränderten Stand
    lock = SchemaLock.try_acquire(lock_path(path))  # Sperre trotz Fehler freigegeben
    assert lock is not None
    lock.release()


def test_busy_port_prevents_migration(tmp_path: Path) -> None:
    path = tmp_path / "m.db"
    url = _db_at(path, "0012")
    with socket.create_server(("127.0.0.1", 0)) as server:  # simuliert ein laufendes Backend
        port = server.getsockname()[1]
        with pytest.raises(MigrationRefused, match="belegt"):
            migrate_to(url, "head", port=port)
    assert _revision(path) == "0012"


def test_lock_prevents_parallel_migration(tmp_path: Path) -> None:
    path = tmp_path / "m.db"
    url = _db_at(path, "0012")
    lock = SchemaLock.try_acquire(lock_path(path))
    assert lock is not None
    try:
        assert SchemaLock.try_acquire(lock_path(path)) is None
        with pytest.raises(MigrationRefused, match="Sperre"):
            migrate_to(url, "head")
    finally:
        lock.release()
    assert _revision(path) == "0012"
    assert migrate_to(url, "head").changed


def test_fresh_only_only_for_empty_database(tmp_path: Path) -> None:
    path = tmp_path / "neu.db"
    url = f"sqlite:///{path}"
    result = migrate_to(url, "head", fresh_only=True)
    assert result.changed and result.backup is None
    assert schema_status(url).ok
    with pytest.raises(MigrationRefused, match="--fresh-only ist nur für eine leere"):
        migrate_to(url, "head", fresh_only=True)
    other = tmp_path / "leer2.db"
    with pytest.raises(MigrationRefused, match="nicht initialisiert"):
        migrate_to(f"sqlite:///{other}", "head")  # leere DB nur mit --fresh-only
    assert not other.exists()


# ------------------------------------------------------------------ Kommandozeile
def test_cli_status_changes_nothing(cli_env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["migrate"]) == 3  # fehlt: nur Status
    assert not cli_env.exists()
    _db_at(cli_env, "0012")
    before = _sha(cli_env)
    for args in (["migrate"], ["migrate", "--status"]):
        assert main(args) == 3
    out = capsys.readouterr().out
    assert "veraltet" in out and f"Ausstehend:     {HEAD}" in out
    assert _sha(cli_env) == before
    assert not lock_path(cli_env).exists()
    assert not (cli_env.parent / "backups").exists()


def test_cli_migrates_to_head_only_when_explicit(cli_env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _db_at(cli_env, "0011")
    assert main(["migrate", "--target", "0012"]) == 0
    assert _revision(cli_env) == "0012"
    assert main(["migrate", "--target", "head"]) == 0
    assert _revision(cli_env) == HEAD
    out = capsys.readouterr().out
    assert "Geprüfte Sicherung" in out
    assert main(["migrate", "--status"]) == 0


def test_cli_rejects_invalid_requests(cli_env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _db_at(cli_env, "0012")
    before = _sha(cli_env)
    assert main(["migrate", "--target", "0099"]) == 4
    assert main(["migrate", "--fresh-only", "--target", "head"]) == 4
    with pytest.raises(SystemExit):
        main(["migrate", "--fresh-only"])
    with pytest.raises(SystemExit):
        main(["migrate", "--status", "--target", "head"])
    assert _sha(cli_env) == before
    assert "Abgelehnt, nichts verändert" in capsys.readouterr().err


def test_cli_fresh_install(cli_env: Path) -> None:
    assert main(["migrate", "--target", "head"]) == 4  # leer: nicht ohne --fresh-only
    assert not cli_env.exists()
    assert main(["migrate", "--fresh-only", "--target", "head"]) == 0
    assert main(["migrate", "--status"]) == 0


def test_cli_migration_failure_exit_code_and_backup(
    cli_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _db_at(cli_env, "0009")
    engine = make_engine(f"sqlite:///{cli_env}")
    with engine.begin() as conn:
        _insert_task(conn, "t1")
        _insert_run(conn, "r1", "t1", "running")
        _insert_run(conn, "r2", "t1", "queued")
    engine.dispose()
    assert main(["migrate", "--target", "0010"]) == 5
    err = capsys.readouterr().err
    assert "Migration fehlgeschlagen" in err and "Geprüfte Sicherung:" in err
    assert _revision(cli_env) == "0009"


def test_cli_serve_refuses_old_schema(cli_env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _db_at(cli_env, "0012")
    assert main(["serve"]) == 3
    assert "Start verweigert" in capsys.readouterr().err
    assert _revision(cli_env) == "0012"


def test_cli_hooks_with_account_refuses_old_schema_before_changes(
    cli_env: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _db_at(cli_env, "0012")
    cfg = tmp_path / "cfg"
    assert main(["hooks", "install", "--config-dir", str(cfg), "--account", "privat"]) == 3
    assert not cfg.exists()  # nichts an Claude Code geändert
    assert _revision(cli_env) == "0012"


# ------------------------------------------------------------------ Desktop
def _desktop_settings(tmp_path: Path, url: str) -> Settings:
    dist = tmp_path / "dist"
    dist.mkdir(exist_ok=True)
    (dist / "index.html").write_text("<title>AI Command Center</title>", encoding="utf-8")
    return Settings(
        port=_free_port(),
        database_url=url,
        runs_dir=str(tmp_path / "runs"),
        hook_token_file=str(tmp_path / "t"),
        worktrees_dir=str(tmp_path / "wt"),
        frontend_dist=str(dist),
        log_json=False,
        agent_health_interval_s=0,
        observe_watch_interval_s=0,
    )


def test_desktop_old_schema_exits_with_schema_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(desktop, "backend_running", lambda settings, timeout=1.5: False)
    url = _db_at(tmp_path / "alt.db", "0012")
    assert desktop.run(_desktop_settings(tmp_path, url), show_window=False) == desktop.EXIT_SCHEMA
    assert "Datenbankschema" in caplog.text and "Port" not in caplog.text


def test_desktop_lock_held_is_own_exit_code_not_schema_or_port(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "d.db"
    url = _db_at(path, HEAD)
    lock = SchemaLock.try_acquire(lock_path(path))
    assert lock is not None
    try:
        code = desktop.run(_desktop_settings(tmp_path, url), show_window=False)  # echter uvicorn
    finally:
        lock.release()
    assert code == desktop.EXIT_LOCKED == 4
    assert "Sperre belegt" in caplog.text and "Port" not in caplog.text
    assert "Datenbankschema" not in caplog.text


def test_desktop_timeout_logs_error_not_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Antwortet der eigene Server nicht rechtzeitig: Fehler im Log, kein „läuft ohne Fenster“, Exitcode 1."""
    monkeypatch.setattr(desktop, "backend_running", lambda settings, timeout=1.5: False)
    monkeypatch.setattr(desktop, "READY_TIMEOUT", 0)
    url = _db_at(tmp_path / "t.db", HEAD)
    settings = _desktop_settings(tmp_path, url)
    started = threading.Event()

    def fake_run(self: object) -> None:  # Server „hängt“ kurz und endet dann
        started.set()
        time.sleep(0.2)

    monkeypatch.setattr("uvicorn.Server.run", fake_run)
    assert desktop.run(settings, show_window=False) == 1
    assert started.is_set()
    assert "antwortet nach 0 s nicht" in caplog.text and "ohne Fenster" not in caplog.text


def test_cli_serve_lock_held_exits_4(cli_env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _db_at(cli_env, HEAD)
    lock = SchemaLock.try_acquire(lock_path(cli_env))
    assert lock is not None
    try:
        assert main(["serve"]) == 4  # echter uvicorn, Lifespan verweigert
    finally:
        lock.release()
    assert "Sperre" in capsys.readouterr().err


def test_cli_serve_busy_port_exits_1_not_schema(cli_env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _db_at(cli_env, HEAD)
    port = int(os.environ["AICC_PORT"])
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
        busy.bind(("127.0.0.1", port))
        busy.listen()
        assert main(["serve"]) == 1
    assert "Start verweigert" not in capsys.readouterr().err


# ------------------------------------------------------------------ Testschutz selbst
def test_guard_blocks_live_database_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Ersatzordner statt backend/data: versagt der Schutz, wird nie die echte Datenbank geöffnet.
    import tests.conftest as conftest

    fake_live = tmp_path / "live"
    fake_live.mkdir()
    monkeypatch.setattr(conftest, "LIVE_DATA_DIR", fake_live.resolve())
    target = fake_live / "aicc.db"
    for database in (str(target), f"{target.as_uri()}?mode=ro"):
        with pytest.raises(AssertionError, match="Live-Datenbank"):
            sqlite3.connect(database, uri=database.startswith("file:"))


def test_corrupt_file_reported_clearly_by_start_and_cli(cli_env: Path, tmp_path: Path) -> None:
    cli_env.write_bytes(b"SQLite format 3\x00" + b"\xff" * 2000)
    before = _sha(cli_env)
    with pytest.raises(SchemaError, match="nicht lesbar"):
        create_app(_settings(tmp_path, f"sqlite:///{cli_env}"))
    assert main(["migrate", "--status"]) == 3
    assert main(["migrate", "--target", "head"]) == 4
    assert _sha(cli_env) == before
