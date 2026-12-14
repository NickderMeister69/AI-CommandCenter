"""R9 / ADR 0029: mehrere Projektordner, Archivierung, Zuordnung beobachteter Sitzungen.

Alle Ordner sind temporär (tmp_path) – keine echten Projektpfade.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from aicc.db import alembic_config, current_revision, make_engine, run_migrations
from aicc.domain.enums import ActorKind, ObservedStatus, TaskCategory, WorktreeStatus
from aicc.domain.paths import is_inside, path_key
from aicc.models import (
    BenchmarkRun,
    ObservedAgent,
    ObservedSession,
    Project,
    ProjectPath,
    TaskWorktree,
)
from aicc.services import claude_accounts, observe
from aicc.services.errors import ConflictError
from tests.conftest import grant
from tests.test_ollama import FakeOllama, _agent

MIGRATION = (
    Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0011_projektpfade_und_status.py"
)


def _migration_module() -> Any:
    spec = importlib.util.spec_from_file_location("m0011", MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def fake() -> Any:
    f = FakeOllama()
    yield f
    f.close()


def _dir(tmp_path: Path, name: str) -> Path:
    d = tmp_path / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def _project(client: TestClient, path: Path, name: str = "P", **extra: object) -> dict:
    r = client.post("/api/projects", json={"name": name, "path": str(path), **extra})
    assert r.status_code == 201, r.text
    return r.json()


# ------------------------------------------------------------------ Normalisierung
PATH_CASES = [
    ("C:\\Projekte\\Demo", "c:\\projekte\\demo"),
    ("c:/projekte/demo", "c:\\projekte\\demo"),
    ("C:\\Projekte\\Demo\\", "c:\\projekte\\demo"),
    ("C:\\Projekte\\x\\..\\Demo", "c:\\projekte\\demo"),
    ("C:\\Projekte\\.\\Demo", "c:\\projekte\\demo"),
    ("\\\\?\\C:\\Projekte\\Demo", "c:\\projekte\\demo"),
    ("\\\\?\\UNC\\server\\freigabe\\Demo", "\\\\server\\freigabe\\demo"),
    ("\\\\Server\\Freigabe\\Demo", "\\\\server\\freigabe\\demo"),
    ("  C:\\Projekte\\Demo  ", "c:\\projekte\\demo"),
    ("C:\\", "c:\\"),
]


@pytest.mark.parametrize(("raw", "expected"), PATH_CASES)
def test_path_key_normalizes_windows_paths(raw: str, expected: str) -> None:
    assert path_key(raw) == expected


@pytest.mark.parametrize(("raw", "_expected"), PATH_CASES)
def test_migration_copy_of_path_key_matches_app(raw: str, _expected: str) -> None:
    assert _migration_module()._path_key(raw) == path_key(raw)


def test_is_inside_respects_folder_boundaries() -> None:
    root = path_key("C:\\Projekte\\Demo")
    assert is_inside(path_key("c:/projekte/demo/src"), root)
    assert is_inside(root, root)
    assert not is_inside(path_key("C:\\Projekte\\Demo2"), root)  # nur ganze Ordnernamen
    assert is_inside(path_key("C:\\x"), path_key("C:\\"))


# ------------------------------------------------------------------ Migration 0011
_NOW = "2026-12-14 08:00:00+00:00"


def _engine_at_0010(tmp_path: Path) -> Any:
    engine = make_engine(f"sqlite:///{tmp_path / 'm11.db'}")
    command.upgrade(alembic_config(engine), "0010")
    return engine


def _insert_project(conn: Any, pid: str, name: str, path: str) -> None:
    conn.execute(
        text(
            "INSERT INTO projects "
            "(id,name,path,description,check_commands,use_worktrees,created_at,updated_at) "
            "VALUES (:id,:name,:path,'','[]',1,:n,:n)"
        ),
        {"id": pid, "name": name, "path": path, "n": _NOW},
    )


def test_0011_creates_primary_paths_for_existing_projects(tmp_path: Path) -> None:
    engine = _engine_at_0010(tmp_path)
    with engine.begin() as conn:
        _insert_project(conn, "p1", "A", "C:\\Kunde\\A")
        _insert_project(conn, "p2", "B", "C:\\Kunde\\A\\B")  # verschachtelt: erlaubt
    run_migrations(engine)
    assert current_revision(engine) == "0014"
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT project_id, path, path_key, is_primary FROM project_paths ORDER BY project_id")
        ).all()
        assert [tuple(r) for r in rows] == [
            ("p1", "C:\\Kunde\\A", "c:\\kunde\\a", 1),
            ("p2", "C:\\Kunde\\A\\B", "c:\\kunde\\a\\b", 1),
        ]
        assert conn.execute(text("SELECT DISTINCT status FROM projects")).scalars().all() == ["active"]
        assert conn.execute(text("SELECT count(*) FROM projects WHERE repo_url IS NULL")).scalar() == 2


def test_0011_aborts_on_duplicate_paths_and_leaves_db_untouched(tmp_path: Path) -> None:
    engine = _engine_at_0010(tmp_path)
    with engine.begin() as conn:
        _insert_project(conn, "p1", "A", "C:\\Kunde\\Demo")
        _insert_project(conn, "p2", "B", "c:/kunde/demo/")  # gleicher Ordner, anders geschrieben
    with pytest.raises(RuntimeError, match="denselben Ordner"):
        run_migrations(engine)
    assert current_revision(engine) == "0010"
    with engine.connect() as conn:
        cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(projects)")}
        assert "status" not in cols and "repo_url" not in cols
        assert (
            conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE name='project_paths'").first() is None
        )
        assert conn.execute(text("SELECT id, path FROM projects ORDER BY id")).all() == [
            ("p1", "C:\\Kunde\\Demo"),
            ("p2", "c:/kunde/demo/"),
        ]


def test_0011_downgrade_and_upgrade_again(tmp_path: Path) -> None:
    engine = _engine_at_0010(tmp_path)
    with engine.begin() as conn:
        _insert_project(conn, "p1", "A", "C:\\Kunde\\A")
    run_migrations(engine)
    command.downgrade(alembic_config(engine), "0010")
    assert current_revision(engine) == "0010"
    with engine.connect() as conn:
        cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(projects)")}
        assert "status" not in cols and "repo_url" not in cols
        assert conn.execute(text("SELECT name, path FROM projects")).one() == ("A", "C:\\Kunde\\A")
    run_migrations(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM project_paths WHERE is_primary = 1")).scalar() == 1


def test_db_enforces_unique_path_key_and_one_primary(session: Session, tmp_path: Path) -> None:
    a = Project(name="A", path=str(_dir(tmp_path, "a")), description="", check_commands=[])
    session.add(a)
    session.commit()
    key = path_key(str(tmp_path / "x"))
    session.add_all([ProjectPath(project_id=a.id, path="x", path_key=key)])
    session.commit()
    session.add(ProjectPath(project_id=a.id, path="y", path_key=key))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    session.add(ProjectPath(project_id=a.id, path="z", path_key="z-key", is_primary=True))
    with pytest.raises(IntegrityError):
        session.commit()  # zweiter primärer Eintrag
    session.rollback()


# ------------------------------------------------------- Synchronität projects.path ↔ primärer Pfad
def test_orm_project_gets_primary_path_and_stays_in_sync(session: Session, tmp_path: Path) -> None:
    first, second = _dir(tmp_path, "eins"), _dir(tmp_path, "zwei")
    project = Project(name="Direkt", path=str(first), description="", check_commands=[])
    session.add(project)
    session.commit()
    assert [(p.path, p.is_primary) for p in project.paths] == [(str(first), True)]
    project.path = str(second)
    session.commit()
    rows = session.scalars(select(ProjectPath).where(ProjectPath.project_id == project.id)).all()
    assert [(p.path, p.path_key, p.is_primary) for p in rows] == [(str(second), path_key(str(second)), True)]


# ------------------------------------------------------------------ API: Ordner
def test_create_keeps_path_backward_compatible(client: TestClient, tmp_path: Path) -> None:
    d = _dir(tmp_path, "demo")
    p = _project(client, d)
    assert p["path"] == str(d) and p["status"] == "active" and p["repo_url"] is None
    assert [(x["path"], x["is_primary"]) for x in p["paths"]] == [(str(d), True)]


def test_same_folder_cannot_belong_to_two_projects(client: TestClient, tmp_path: Path) -> None:
    d = _dir(tmp_path, "demo")
    a = _project(client, d, "A")
    r = client.post("/api/projects", json={"name": "B", "path": str(d).upper() + "\\"})
    assert r.status_code == 409 and "„A“" in r.json()["detail"]
    client.post(f"/api/projects/{a['id']}/archive")
    r = client.post("/api/projects", json={"name": "B", "path": str(d)})
    assert r.status_code == 409  # auch ein archiviertes Projekt behält seinen Ordner


def test_nested_projects_are_allowed(client: TestClient, tmp_path: Path) -> None:
    outer = _dir(tmp_path, "aussen")
    inner = _dir(outer, "innen")
    _project(client, outer, "Außen")
    _project(client, inner, "Innen")


def test_additional_paths(client: TestClient, tmp_path: Path) -> None:
    main, extra = _dir(tmp_path, "main"), _dir(tmp_path, "extra")
    p = _project(client, main)
    r = client.post(f"/api/projects/{p['id']}/paths", json={"path": str(extra)})
    assert r.status_code == 201, r.text
    paths = r.json()["paths"]
    assert [(x["path"], x["is_primary"]) for x in paths] == [(str(main), True), (str(extra), False)]
    assert client.post(f"/api/projects/{p['id']}/paths", json={"path": str(extra)}).status_code == 409
    other = _project(client, _dir(tmp_path, "other"), "Q")
    assert client.post(f"/api/projects/{other['id']}/paths", json={"path": str(extra)}).status_code == 409
    for bad in ("relativ\\ordner", str(tmp_path / "gibtsnicht")):
        assert client.post(f"/api/projects/{p['id']}/paths", json={"path": bad}).status_code == 422
    primary = paths[0]["id"]
    assert client.delete(f"/api/projects/{p['id']}/paths/{primary}").status_code == 409
    assert client.delete(f"/api/projects/{p['id']}/paths/99999").status_code == 404
    r = client.delete(f"/api/projects/{p['id']}/paths/{paths[1]['id']}")
    assert r.status_code == 200 and len(r.json()["paths"]) == 1
    events = [e["type"] for e in client.get("/api/events?limit=50").json()]
    assert "project.path_added" in events and "project.path_removed" in events


def test_extra_path_can_become_primary(client: TestClient, tmp_path: Path) -> None:
    main, extra = _dir(tmp_path, "main"), _dir(tmp_path, "extra")
    p = _project(client, main)
    client.post(f"/api/projects/{p['id']}/paths", json={"path": str(extra)})
    r = client.patch(f"/api/projects/{p['id']}", json={"path": str(extra)})
    assert r.status_code == 200, r.text
    assert r.json()["path"] == str(extra)
    assert [(x["path"], x["is_primary"]) for x in r.json()["paths"]] == [(str(extra), True)]


def test_repo_url_rejects_credentials_and_secrets(client: TestClient, tmp_path: Path) -> None:
    p = _project(client, _dir(tmp_path, "r"), repo_url="https://example.invalid/team/repo.git")
    assert p["repo_url"] == "https://example.invalid/team/repo.git"
    for bad in (
        "https://nutzer:geheim@example.invalid/repo.git",
        "https://" + "ghp_" + "x" * 30 + "@example.invalid/repo.git",
        "ftp://example.invalid/repo",
    ):
        assert client.patch(f"/api/projects/{p['id']}", json={"repo_url": bad}).status_code == 422, bad
    ok = client.patch(f"/api/projects/{p['id']}", json={"repo_url": "git@example.invalid:team/repo.git"})
    assert ok.json()["repo_url"] == "git@example.invalid:team/repo.git"
    assert client.patch(f"/api/projects/{p['id']}", json={"repo_url": ""}).json()["repo_url"] is None


# ------------------------------------------------------------------ Archivierung
def test_archive_blocks_new_tasks_and_reactivate_allows_them(client: TestClient, tmp_path: Path) -> None:
    p = _project(client, _dir(tmp_path, "a"))
    old = client.post("/api/tasks", json={"title": "Alt", "category": "documentation", "project_id": p["id"]})
    assert old.status_code == 201
    r = client.post(f"/api/projects/{p['id']}/archive")
    assert r.status_code == 200 and r.json()["status"] == "archived"
    assert client.post(f"/api/projects/{p['id']}/archive").status_code == 200  # idempotent
    new = {"title": "Neu", "category": "documentation", "project_id": p["id"]}
    r = client.post("/api/tasks", json=new)
    assert r.status_code == 409 and "archiviert" in r.json()["detail"]
    # bestehende Aufgaben bleiben bearbeitbar
    t = old.json()
    r = client.patch(f"/api/tasks/{t['id']}", json={"title": "Alt 2", "expected_version": t["version"]})
    assert r.status_code == 200, r.text
    # in ein archiviertes Projekt verschieben ist gesperrt
    free = client.post("/api/tasks", json={"title": "Frei", "category": "documentation"}).json()
    r = client.patch(
        f"/api/tasks/{free['id']}", json={"project_id": p["id"], "expected_version": free["version"]}
    )
    assert r.status_code == 409
    assert [x["id"] for x in client.get("/api/projects?status=archived").json()] == [p["id"]]
    assert client.get("/api/projects?status=active").json() == []
    assert len(client.get("/api/projects").json()) == 1  # ohne Filter weiterhin alle
    r = client.post(f"/api/projects/{p['id']}/reactivate")
    assert r.json()["status"] == "active"
    assert client.post("/api/tasks", json=new).status_code == 201
    events = [e["type"] for e in client.get("/api/events?limit=50").json()]
    assert "project.archived" in events and "project.reactivated" in events


_RISK = {"risk_level": "low", "complexity": "normal"}  # Pflichtangaben seit ADR 0031


def test_orchestrator_cannot_delegate_into_archived_project(client: TestClient, tmp_path: Path) -> None:
    p = _project(client, _dir(tmp_path, "a"), "Archiv")
    client.post(f"/api/projects/{p['id']}/archive")
    headers = {"X-AICC-Orchestrator-Token": client.app.state.hook_token}  # type: ignore[attr-defined]
    r = client.post(
        "/api/orchestrator/tasks",
        json={"agent": "egal", "title": "t", "project": "Archiv", "start": False, **_RISK},
        headers=headers,
    )
    assert r.status_code in {404, 409}  # unbekannter Agent wird vorher erkannt: Agent anlegen
    egal = client.post(
        "/api/agents",
        json={
            "name": "egal",
            "provider": "x",
            "adapter_type": "codex",
            "kind": "external",
            "permissions": [],
        },
    ).json()
    grant(client, egal, "research")  # sonst greift die Freigabeprüfung vor der Archivprüfung
    r = client.post(
        "/api/orchestrator/tasks",
        json={"agent": "egal", "title": "t", "project": "Archiv", "start": False, **_RISK},
        headers=headers,
    )
    assert r.status_code == 409 and "archiviert" in r.json()["detail"], r.text


def _assigned_task(client: TestClient, fake: FakeOllama, project: dict) -> dict:
    agent = _agent(client, fake)
    t = client.post(
        "/api/tasks", json={"title": "T", "category": "documentation", "project_id": project["id"]}
    ).json()
    grant(client, agent, "documentation")
    r = client.post(f"/api/tasks/{t['id']}/assignments", json={"agent_id": agent["id"], "reason": "Test"})
    assert r.status_code == 201, r.text
    return r.json()


def test_runner_refuses_archived_project(client: TestClient, fake: FakeOllama, tmp_path: Path) -> None:
    p = _project(client, _dir(tmp_path, "a"))
    task = _assigned_task(client, fake, p)
    client.post(f"/api/projects/{p['id']}/archive")
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 409
    assert any("archiviert" in reason for reason in r.json()["reasons"])


def test_benchmark_exception_only_for_benchmark_tasks(
    client: TestClient, session: Session, fake: FakeOllama, tmp_path: Path
) -> None:
    p = _project(client, _dir(tmp_path, "a"))
    task = _assigned_task(client, fake, p)
    client.post(f"/api/projects/{p['id']}/archive")
    session.add(
        BenchmarkRun(
            benchmark_id="documentation/test",
            category=TaskCategory.DOCUMENTATION,
            agent_id=task["responsible_agent_id"],
            task_id=task["id"],
            fingerprint="0" * 64,
        )
    )
    session.commit()
    runner = client.app.state.runner  # type: ignore[attr-defined]
    # Benutzer- und Orchestrator-API bleiben gesperrt, auch für Benchmark-Aufgaben
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 409 and any("archiviert" in x for x in r.json()["reasons"])
    headers = {"X-AICC-Orchestrator-Token": client.app.state.hook_token}  # type: ignore[attr-defined]
    r = client.post(f"/api/orchestrator/tasks/{task['id']}/runs", headers=headers)
    assert r.status_code == 409, r.text
    # Nur der Benchmark-Dienst (benchmark=True) darf starten
    run = runner.start_run(session, task["id"], benchmark=True)
    assert run.task_id == task["id"]
    runner.wait_idle(10)


def test_benchmark_flag_without_benchmark_run_is_refused(
    client: TestClient, session: Session, fake: FakeOllama, tmp_path: Path
) -> None:
    from aicc.services.errors import ConflictError

    p = _project(client, _dir(tmp_path, "a"))
    task = _assigned_task(client, fake, p)
    client.post(f"/api/projects/{p['id']}/archive")
    runner = client.app.state.runner  # type: ignore[attr-defined]
    with pytest.raises(ConflictError):
        runner.start_run(session, task["id"], benchmark=True)


def test_archive_refused_while_runs_are_active(client: TestClient, session: Session, tmp_path: Path) -> None:
    from aicc.models import Run
    from aicc.services import projects

    p = _project(client, _dir(tmp_path, "a"))
    t = client.post(
        "/api/tasks", json={"title": "T", "category": "documentation", "project_id": p["id"]}
    ).json()
    agent = client.post(
        "/api/agents",
        json={"name": "A", "provider": "x", "adapter_type": "codex", "kind": "external", "permissions": []},
    ).json()
    session.add(
        Run(
            task_id=t["id"],
            agent_id=agent["id"],
            status="running",
            started_by_kind=ActorKind.USER,
            working_directory=".",
            command=[],
        )
    )
    session.commit()
    with pytest.raises(projects.ConflictError):
        projects.archive(session, p["id"])


# ------------------------------------------------------------------ Beobachtete Sitzungen
def test_match_project_prefers_worktree_then_deepest_root() -> None:
    roots = [(path_key("C:\\P"), "p"), (path_key("C:\\P\\Sub"), "sub"), (path_key("C:\\Alt"), None)]
    worktrees = [(path_key("C:\\wt\\task1"), "p"), (path_key("C:\\P\\Sub\\wt"), "p")]
    assert observe.match_project("c:/wt/task1/src", worktrees, roots) == "p"
    assert observe.match_project("C:\\P\\Sub\\wt", worktrees, roots) == "p"  # Worktree vor tieferem Ordner
    assert observe.match_project("C:\\P\\Sub\\x", worktrees, roots) == "sub"
    assert observe.match_project("C:\\P\\x", worktrees, roots) == "p"
    assert observe.match_project("C:\\Alt\\x", worktrees, roots) is None  # archiviert
    assert observe.match_project("D:\\anders", worktrees, roots) is None
    assert observe.match_project(None, worktrees, roots) is None


def test_observed_sessions_are_assigned_only_to_active_projects(
    client: TestClient, session: Session, tmp_path: Path
) -> None:
    active = _project(client, _dir(tmp_path, "aktiv"), "Aktiv")
    archived = _project(client, _dir(tmp_path, "archiv"), "Archiv")
    extra = _dir(tmp_path, "zusatz")
    client.post(f"/api/projects/{active['id']}/paths", json={"path": str(extra)})
    client.post(f"/api/projects/{archived['id']}/archive")
    t = client.post(
        "/api/tasks", json={"title": "T", "category": "documentation", "project_id": active["id"]}
    ).json()
    wt = tmp_path / "worktrees" / "t1"
    session.add(
        TaskWorktree(
            task_id=t["id"],
            project_id=active["id"],
            repo_root=str(tmp_path / "aktiv"),
            path=str(wt),
            branch="aicc/t1",
            base_commit="0" * 40,
            status=WorktreeStatus.MERGED,  # auch abgeschlossene Worktrees bleiben zuordenbar
        )
    )
    cases = {
        "s-root": (str(tmp_path / "aktiv" / "src"), "Aktiv"),
        "s-extra": (str(extra), "Aktiv"),
        "s-wt": (str(wt / "src"), "Aktiv"),
        "s-arch": (str(tmp_path / "archiv"), None),
        "s-none": (str(tmp_path / "fremd"), None),
    }
    for sid, (cwd, _) in cases.items():
        session.add(ObservedSession(id=sid, cwd=cwd, status=ObservedStatus.ACTIVE))
    session.commit()
    agents_before = len(client.get("/api/agents").json())
    listed = {s["id"]: s for s in client.get("/api/observe/sessions").json()}
    for sid, (_, name) in cases.items():
        assert listed[sid]["project"] == name, sid
        assert listed[sid]["project_id"] == (active["id"] if name else None), sid
    assert client.get("/api/observe/sessions/s-wt").json()["project"] == "Aktiv"
    # observe-only: die Zuordnung legt keine Agenten oder Aufgaben an
    assert len(client.get("/api/agents").json()) == agents_before
    assert session.scalar(select(ObservedAgent).limit(1)) is None


# ------------------------------------------------------------------ Bisherige Leser von Project.path
def test_launch_dirs_cover_all_paths_of_active_projects(
    client: TestClient, session: Session, tmp_path: Path
) -> None:
    a = _project(client, _dir(tmp_path, "a"), "A")
    extra = _dir(tmp_path, "a2")
    client.post(f"/api/projects/{a['id']}/paths", json={"path": str(extra)})
    b = _project(client, _dir(tmp_path, "b"), "B")
    client.post(f"/api/projects/{b['id']}/archive")
    dirs = claude_accounts.allowed_launch_dirs(session)
    assert str(tmp_path / "a") in dirs and str(extra) in dirs
    assert str(tmp_path / "b") not in dirs


def _work_project(session: Session, work_root: Path, bench_id: str = "documentation/test") -> Project:
    from types import SimpleNamespace

    from aicc.services.benchmark import _work_project as make

    return make(session, work_root, SimpleNamespace(id=bench_id))  # type: ignore[arg-type]


def test_benchmark_work_project_is_marked_at_creation_and_cannot_be_reactivated(
    client: TestClient, session: Session, tmp_path: Path
) -> None:
    """P3-7: die Kennzeichnung entsteht im selben Commit wie das Projekt – kein Zeitfenster."""
    project = _work_project(session, tmp_path / "bench")
    session.rollback()  # nur Gespeichertes bleibt
    row = session.execute(text("SELECT status, benchmark FROM projects WHERE id=:id"), {"id": project.id})
    assert tuple(row.one()) == ("archived", 1)
    r = client.post(f"/api/projects/{project.id}/reactivate")
    assert r.status_code == 409 and "Benchmark" in r.json()["detail"], r.text
    got = client.get(f"/api/projects/{project.id}").json()
    assert got["status"] == "archived" and got["benchmark"] is True
    assert _work_project(session, tmp_path / "bench").id == project.id  # wiederverwendet

    normal = _project(client, _dir(tmp_path, "b"), "Normal")
    assert client.post(f"/api/projects/{normal['id']}/archive").json()["status"] == "archived"
    r = client.post(f"/api/projects/{normal['id']}/reactivate").json()
    assert r["status"] == "active" and r["benchmark"] is False


def test_benchmark_marking_cannot_be_set_or_removed_via_api(
    client: TestClient, session: Session, tmp_path: Path
) -> None:
    created = _project(client, _dir(tmp_path, "a"), "A", benchmark=True)
    assert created["benchmark"] is False
    project = _work_project(session, tmp_path / "bench")
    r = client.patch(f"/api/projects/{project.id}", json={"benchmark": False, "description": "x"})
    assert r.status_code == 200 and r.json()["benchmark"] is True
    r = client.patch(f"/api/projects/{created['id']}", json={"benchmark": True})
    assert r.status_code == 200 and r.json()["benchmark"] is False


def test_user_project_with_benchmark_name_is_not_taken_over(
    client: TestClient, session: Session, fake: FakeOllama, tmp_path: Path
) -> None:
    """Der Name entscheidet nicht: ein Benutzerprojekt „Benchmark …“ bleibt normal und reaktivierbar."""
    user = _project(client, _dir(tmp_path, "mine"), "Benchmark documentation/test")
    with pytest.raises(ConflictError, match="belegt"):
        _work_project(session, tmp_path / "bench")
    session.rollback()
    got = client.get(f"/api/projects/{user['id']}").json()
    assert got["status"] == "active" and got["benchmark"] is False
    # Auch eine Benchmark-Aufgabe in einem normalen Projekt macht es nicht zum Arbeitsprojekt.
    task = _assigned_task(client, fake, user)
    session.add(
        BenchmarkRun(
            benchmark_id="documentation/test",
            category=TaskCategory.DOCUMENTATION,
            agent_id=task["responsible_agent_id"],
            task_id=task["id"],
            fingerprint="0" * 64,
        )
    )
    session.commit()
    client.post(f"/api/projects/{user['id']}/archive")
    assert client.post(f"/api/projects/{user['id']}/reactivate").json()["status"] == "active"


def test_orphan_project_in_the_work_folder_is_adopted(session: Session, tmp_path: Path) -> None:
    """Ein Projekt mit Benchmark-Namen genau im Arbeitsordner (z. B. Abbruch vor 0012) wird übernommen."""
    folder = _dir(tmp_path / "bench", "documentation__test")
    orphan = Project(name="Benchmark documentation/test", path=str(folder), check_commands=[])
    session.add(orphan)
    session.commit()
    assert orphan.benchmark is False
    project = _work_project(session, tmp_path / "bench")
    assert project.id == orphan.id and project.benchmark is True
    assert project.status.value == "archived"


def test_0012_marks_existing_benchmark_projects(tmp_path: Path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'm12.db'}")
    command.upgrade(alembic_config(engine), "0011")
    with engine.begin() as conn:
        _insert_project(conn, "p1", "Benchmark documentation/x", str(tmp_path / "w"))
        _insert_project(conn, "p2", "Normal", str(tmp_path / "n"))
        _insert_project(conn, "p3", "Benchmark ohne Durchgang", str(tmp_path / "o"))  # Name zählt nicht
        for pid, folder in (("p1", "w"), ("p2", "n"), ("p3", "o")):
            conn.execute(
                text(
                    "INSERT INTO project_paths (project_id, path, path_key, is_primary, created_at) "
                    "VALUES (:p, :path, :key, 1, :n)"
                ),
                {"p": pid, "path": str(tmp_path / folder), "key": folder, "n": _NOW},
            )
        conn.execute(
            text(
                "INSERT INTO agents (id,name,provider,adapter_type,kind,enabled,status,capabilities,"
                "permissions,config,created_at,updated_at) "
                "VALUES ('a1','A','p','cli','local',1,'offline','[]','[]','{}',:n,:n)"
            ),
            {"n": _NOW},
        )
        for tid, pid in (("t1", "p1"), ("t2", "p2")):
            conn.execute(
                text(
                    "INSERT INTO tasks (id,title,description,category,risk_level,priority,status,"
                    "created_by_kind,responsible_agent_id,project_id,created_at,updated_at,version,attempts) "
                    "VALUES (:id,'T','','other','low','normal','assigned','user','a1',:p,:n,:n,1,0)"
                ),
                {"id": tid, "p": pid, "n": _NOW},
            )
        conn.execute(
            text(
                "INSERT INTO benchmark_runs (id,benchmark_id,category,agent_id,task_id,fingerprint,status,"
                "details,created_at) VALUES "
                "('b1','documentation/x','documentation','a1','t1',:f,'pending','{}',:n)"
            ),
            {"f": "0" * 64, "n": _NOW},
        )

    queries = {
        "projects": "SELECT count(*) FROM projects",
        "project_paths": "SELECT count(*) FROM project_paths",
        "tasks": "SELECT count(*) FROM tasks",
        "benchmark_runs": "SELECT count(*) FROM benchmark_runs",
    }

    def counts() -> dict[str, int]:
        """Abhängige Zeilen dürfen weder beim Upgrade noch beim Downgrade verschwinden."""
        with engine.connect() as conn:
            return {t: int(conn.execute(text(q)).scalar_one()) for t, q in queries.items()}

    before = counts()
    run_migrations(engine)
    assert current_revision(engine) == "0014"
    assert counts() == before
    with engine.connect() as conn:
        marks = dict(conn.execute(text("SELECT id, benchmark FROM projects")).all())
        task_projects = dict(conn.execute(text("SELECT id, project_id FROM tasks")).all())
    assert marks == {"p1": 1, "p2": 0, "p3": 0}
    assert task_projects == {"t1": "p1", "t2": "p2"}
    command.downgrade(alembic_config(engine), "0011")
    assert counts() == before
    with engine.connect() as conn:
        cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(projects)")}
    assert "benchmark" not in cols


def test_0012_archives_only_pure_benchmark_projects(tmp_path: Path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'm12a.db'}")
    command.upgrade(alembic_config(engine), "0011")
    with engine.begin() as conn:
        for pid in ("bench", "mixed", "normal", "empty"):
            _insert_project(conn, pid, pid, str(tmp_path / pid))
        conn.execute(
            text(
                "INSERT INTO agents (id,name,provider,adapter_type,kind,enabled,status,capabilities,"
                "permissions,config,created_at,updated_at) "
                "VALUES ('a1','A','p','cli','local',1,'offline','[]','[]','{}',:n,:n)"
            ),
            {"n": _NOW},
        )
        tasks = (("tb1", "bench", True), ("tb2", "bench", True), ("tm1", "mixed", True))
        tasks += (("tm2", "mixed", False), ("tn", "normal", False))
        for tid, pid, is_bench in tasks:
            conn.execute(
                text(
                    "INSERT INTO tasks (id,title,description,category,risk_level,priority,status,"
                    "created_by_kind,responsible_agent_id,project_id,created_at,updated_at,version,attempts) "
                    "VALUES (:id,'T','','other','low','normal','assigned','user','a1',:p,:n,:n,1,0)"
                ),
                {"id": tid, "p": pid, "n": _NOW},
            )
            if is_bench:
                conn.execute(
                    text(
                        "INSERT INTO benchmark_runs (id,benchmark_id,category,agent_id,task_id,"
                        "fingerprint,status,details,created_at) "
                        "VALUES (:b,'documentation/x','documentation','a1',:t,:f,'pending','{}',:n)"
                    ),
                    {"b": "b" + tid, "t": tid, "f": "0" * 64, "n": _NOW},
                )

    def state() -> dict[str, tuple[str, int | None]]:
        with engine.connect() as conn:
            cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(projects)")}
            sql = (
                "SELECT id, status, benchmark FROM projects"
                if "benchmark" in cols
                else "SELECT id, status, NULL FROM projects"
            )
            return {r[0]: (r[1], r[2]) for r in conn.execute(text(sql))}

    run_migrations(engine)
    expected = {
        "bench": ("archived", 1),
        "mixed": ("active", 0),
        "normal": ("active", 0),
        "empty": ("active", 0),
    }
    assert state() == expected
    command.downgrade(alembic_config(engine), "0011")
    assert state()["bench"] == ("archived", None)  # Status gehört zu 0011 und bleibt
    run_migrations(engine)
    assert state() == expected
