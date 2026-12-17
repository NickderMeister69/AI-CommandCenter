from __future__ import annotations

import re
import sqlite3
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from aicc.config import Settings, get_settings
from aicc.db import make_engine, run_migrations
from aicc.main import create_app

LIVE_DATA_DIR = (Path(__file__).resolve().parents[1] / "data").resolve()

BASE_URL = "http://127.0.0.1"
CLIENT_HEADERS = {"X-AICC-Client": "test"}


class FakeClaudeCli:
    """Ersetzt in ALLEN Tests den Aufruf von `claude mcp …`.

    Kein Test darf die echte Claude-Code-Konfiguration des Rechners ändern.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], Path | None]] = []
        self.fail_add = False

    def __call__(self, args: list[str], config_dir: Path | None) -> subprocess.CompletedProcess[str]:
        self.calls.append((list(args), config_dir))
        failed = self.fail_add and args[:2] == ["mcp", "add"]
        return subprocess.CompletedProcess(args, 1 if failed else 0, "", "Fehler (Test)" if failed else "")


@pytest.fixture(autouse=True)
def claude_cli(monkeypatch: pytest.MonkeyPatch) -> FakeClaudeCli:
    from aicc import hooks_install

    fake = FakeClaudeCli()
    monkeypatch.setattr(hooks_install, "_claude", fake)
    command = ["uv", "run", "python", "-m", "aicc", "mcp"]
    monkeypatch.setattr(hooks_install, "mcp_command", lambda backend_dir=None: command)
    # setx würde den echten AICC_HOOK_TOKEN des Benutzers mit dem Test-Token überschreiben (Hooks dann 401)
    monkeypatch.setattr(hooks_install, "set_token_env", lambda token: "Token gesetzt (Test).")
    return fake


@pytest.fixture(autouse=True)
def isolate_git(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Ein Repository oberhalb des Temp-Ordners (z. B. im Benutzerordner) darf Tests nicht beeinflussen.
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))


def migrate_db(url: str) -> None:
    """Testdatenbank ausdrücklich auf head bringen – der Start migriert nicht mehr (ADR 0032)."""
    engine = make_engine(url)
    try:
        run_migrations(engine)
    finally:
        engine.dispose()


def _is_live(database: str) -> bool:
    """True, wenn ein sqlite3-Ziel (Pfad oder file:-URI) unter backend/data/ liegt."""
    if database.startswith("file:"):
        database = unquote(database[5:].split("?", 1)[0])
        if database.startswith("///"):
            database = database[2:]
        if re.match(r"^/[A-Za-z]:", database):  # /C:/… aus Path.as_uri() unter Windows
            database = database[1:]
    if not database or database == ":memory:":
        return False
    resolved = Path(database).resolve()
    return resolved == LIVE_DATA_DIR or LIVE_DATA_DIR in resolved.parents


@pytest.fixture(autouse=True)
def isolate_database(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Kein Test darf die echte Datenbank unter backend/data/ öffnen.

    Settings() ohne database_url zeigt auf eine leere Temp-Datei, und jeder sqlite3.connect
    (auch über SQLAlchemy) auf eine Datei unter backend/data/ schlägt fehl.
    """
    monkeypatch.setenv("AICC_DATABASE_URL", f"sqlite:///{tmp_path / 'default.db'}")
    get_settings.cache_clear()
    real_connect = sqlite3.connect

    def guarded(database: Any, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        if _is_live(str(database)):
            raise AssertionError(f"Test wollte die Live-Datenbank öffnen: {database}")
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", guarded)
    yield
    get_settings.cache_clear()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    migrate_db(f"sqlite:///{tmp_path / 'test.db'}")
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        runs_dir=str(tmp_path / "runs"),
        worktrees_dir=str(tmp_path / "worktrees"),
        frontend_dist=str(tmp_path / "keine-oberflaeche"),
        hook_token_file=str(tmp_path / "hook_token"),
        log_json=False,
        agent_health_interval_s=0,
        observe_watch_interval_s=0,  # keine echten Ollama-/Claude-Prüfungen im Hintergrund
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings), base_url=BASE_URL, headers=CLIENT_HEADERS) as c:
        yield c


@pytest.fixture
def session(client: TestClient) -> Iterator[Session]:
    s: Session = client.app.state.session_factory()  # type: ignore[attr-defined]
    try:
        yield s
    finally:
        s.close()


def make_agent(client: TestClient, name: str = "Claude Code", **overrides: object) -> dict:
    payload = {
        "name": name,
        "provider": "OpenAI",
        "model": None,
        "adapter_type": "codex",  # bewusst ein (noch) nicht implementierter Adapter
        "kind": "external",
        "capabilities": ["programming"],
        "permissions": ["fs.read"],
    }
    payload.update(overrides)
    r = client.post("/api/agents", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def make_task(client: TestClient, **overrides: object) -> dict:
    payload = {"title": "Logs analysieren", "category": "log_analysis", "risk_level": "low"}
    payload.update(overrides)
    r = client.post("/api/tasks", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def grant(client: TestClient, agent: dict, category: str = "log_analysis", level: str = "review") -> None:
    """Explizite Freigabe: ohne gespeicherte Komplexität verlangen Zuweisung und Lauf „review“ (ADR 0031)."""
    url = f"/api/agents/{agent['id']}/levels/{category}"
    r = client.put(url, json={"level": level, "reason": "Testfreigabe"})
    assert r.status_code == 200, r.text


def transition(client: TestClient, task: dict, to: str, reason: str | None = None) -> dict:
    r = client.post(
        f"/api/tasks/{task['id']}/transition",
        json={"to": to, "reason": reason, "expected_version": task["version"]},
    )
    assert r.status_code == 200, r.text
    return r.json()
