"""Git-Worktree je schreibender Aufgabe und Freigaben (echtes Git, echte Prozesse)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import grant
from tests.test_runner import _project, _wait_run

GIT = shutil.which("git")
pytestmark = pytest.mark.skipif(GIT is None, reason="Git nicht installiert")

PY = sys.executable
# Agent, der eine vorhandene Datei ändert und eine neue anlegt (im aktuellen Arbeitsordner)
WRITER = (
    "import pathlib; p=pathlib.Path('app.txt'); p.write_text(p.read_text()+'vom Agenten\\n'); "
    "pathlib.Path('neu.txt').write_text('neu\\n'); print('fertig')"
)


def git(repo: Path, *args: str) -> str:
    assert GIT is not None
    return subprocess.run(  # noqa: S603 - feste Testbefehle
        [GIT, "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    git(r, "config", "user.name", "Test Benutzer")
    git(r, "config", "user.email", "test@example.invalid")
    (r / "app.txt").write_text("Zeile 1\n", encoding="utf-8")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "Start")
    return r


def _writer(client: TestClient, code: str = WRITER, perms: list[str] | None = None) -> dict:
    r = client.post(
        "/api/agents",
        json={
            "name": f"Schreiber {len(client.get('/api/agents').json())}",
            "provider": "lokal",
            "adapter_type": "cli",
            "kind": "local",
            "permissions": perms or ["fs.read", "fs.write", "exec.shell"],
            "config": {"argv": [PY, "-c", code], "prompt_mode": "none", "timeout_seconds": 60},
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def _task(client: TestClient, project: dict, agent: dict, title: str = "Datei ergänzen") -> dict:
    t = client.post(
        "/api/tasks",
        json={"title": title, "category": "programming", "risk_level": "low", "project_id": project["id"]},
    ).json()
    # programming ist standardmäßig gesperrt; ohne gespeicherte Komplexität ist „review“ nötig (ADR 0031)
    grant(client, agent, "programming")
    r = client.post(f"/api/tasks/{t['id']}/assignments", json={"agent_id": agent["id"], "reason": "Test"})
    assert r.status_code == 201, r.text
    return r.json()


def _run(client: TestClient, task: dict) -> dict:
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 202, r.text
    return _wait_run(client, r.json()["id"])


def _succeed(client: TestClient, task_id: str) -> None:
    t = client.get(f"/api/tasks/{task_id}").json()
    r = client.post(
        f"/api/tasks/{task_id}/transition", json={"to": "succeeded", "expected_version": t["version"]}
    )
    assert r.status_code == 200, r.text


def _approve(client: TestClient, task_id: str, action: str, approve: bool = True) -> dict:
    r = client.post(f"/api/tasks/{task_id}/approvals", json={"action": action, "reason": "Test-Begründung"})
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "pending"
    r = client.post(f"/api/approvals/{r.json()['id']}/decide", json={"approve": approve, "note": "ok"})
    assert r.status_code == 200, r.text
    return r.json()


def test_writing_agent_works_in_own_worktree_and_merge_needs_approval(client: TestClient, repo: Path) -> None:
    project = _project(client, repo)
    task = _task(client, project, _writer(client))
    run = _run(client, task)
    assert run["status"] == "succeeded", run
    # Der Projektstand bleibt unberührt
    assert (repo / "app.txt").read_text(encoding="utf-8") == "Zeile 1\n"
    assert not (repo / "neu.txt").exists()

    wt = client.get(f"/api/tasks/{task['id']}/worktree").json()
    assert wt["status"] == "active" and wt["branch"].startswith("aicc/datei-ergaenzen-")
    assert run["working_directory"] == wt["workdir"]
    assert {c["path"]: c["state"] for c in wt["uncommitted"]} == {"app.txt": "geändert", "neu.txt": "neu"}
    assert wt["target_branch"] == "main"
    diff = client.get(f"/api/tasks/{task['id']}/worktree/diff").json()["text"]
    assert "+vom Agenten" in diff and "neu.txt" in diff

    # Übernehmen erst nach erfolgreichem Abschluss
    r = client.post(
        f"/api/tasks/{task['id']}/approvals", json={"action": "worktree.merge", "reason": "fertig"}
    )
    assert r.status_code == 409
    _succeed(client, task["id"])

    # Claude Code (Orchestrator) darf anfragen, aber nicht entscheiden
    token = {"X-AICC-Orchestrator-Token": client.app.state.hook_token}  # type: ignore[attr-defined]
    r = client.post(
        f"/api/orchestrator/tasks/{task['id']}/approvals",
        json={"action": "worktree.merge", "reason": "Ergebnis geprüft"},
        headers=token,
    )
    assert r.status_code == 201 and r.json()["requested_by_kind"] == "orchestrator"
    approval_id = r.json()["id"]
    assert client.post(
        f"/api/orchestrator/approvals/{approval_id}/decide", json={"approve": True}, headers=token
    ).status_code in {404, 405}
    # Gleiche Anfrage nochmal → dieselbe offene Freigabe
    again = client.post(
        f"/api/tasks/{task['id']}/approvals", json={"action": "worktree.merge", "reason": "nochmal"}
    )
    assert again.json()["id"] == approval_id
    pending = client.get("/api/approvals", params={"pending_only": True}).json()
    assert [a["id"] for a in pending] == [approval_id]

    decided = client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True}).json()
    assert decided["status"] == "approved", decided
    assert "in main übernommen" in decided["result"]
    assert (repo / "neu.txt").read_text(encoding="utf-8") == "neu\n"
    assert "vom Agenten" in (repo / "app.txt").read_text(encoding="utf-8")
    # Zeitstempel gleich → Reihenfolge der Eltern nicht fest; deshalb als Menge prüfen
    assert git(repo, "log", "-1", "--format=%s|%an") == "aicc: Datei ergänzen übernehmen|Test Benutzer"
    log = set(git(repo, "log", "--format=%s|%an", "-3").splitlines())
    assert "aicc: Datei ergänzen|Test Benutzer" in log  # Autor = Benutzer, kein Co-Autor
    assert "Co-Authored" not in git(repo, "log", "-3", "--format=%B")
    assert not Path(client.get(f"/api/tasks/{task['id']}/worktree").json()["path"]).exists()
    assert client.get(f"/api/tasks/{task['id']}/worktree").json()["status"] == "merged"
    assert wt["branch"] not in git(repo, "branch", "--list")

    types = [e["type"] for e in client.get("/api/events", params={"task_id": task["id"]}).json()]
    for t in ["worktree.created", "approval.requested", "approval.decided", "worktree.merged"]:
        assert t in types


def test_second_run_reuses_worktree_and_checks_run_there(client: TestClient, repo: Path) -> None:
    checks = [
        {
            "name": "Datei vorhanden",
            "kind": "test",
            "command": [
                PY,
                "-c",
                "import pathlib,sys; sys.exit(0 if pathlib.Path('neu.txt').exists() else 1)",
            ],
        }
    ]
    project = _project(client, repo, checks)
    task = _task(client, project, _writer(client))
    first = _run(client, task)
    t = client.get(f"/api/tasks/{task['id']}").json()
    client.post(
        f"/api/tasks/{task['id']}/transition",
        json={"to": "in_progress", "expected_version": t["version"], "reason": "Nacharbeit"},
    )
    second = _run(client, task)
    assert first["working_directory"] == second["working_directory"]
    r = client.post(f"/api/tasks/{task['id']}/checks/run")
    assert r.status_code == 202, r.text
    client.app.state.runner.wait_idle(20)  # type: ignore[attr-defined]
    checks_after = client.get(f"/api/tasks/{task['id']}").json()["checks"]
    assert checks_after[0]["status"] == "passed"  # im Worktree gibt es neu.txt, im Projekt nicht


def test_reject_and_discard(client: TestClient, repo: Path) -> None:
    project = _project(client, repo)
    task = _task(client, project, _writer(client))
    _run(client, task)
    rejected = _approve(client, task["id"], "worktree.discard", approve=False)
    assert rejected["status"] == "rejected"
    wt = client.get(f"/api/tasks/{task['id']}/worktree").json()
    assert wt["status"] == "active" and Path(wt["path"]).exists()
    done = _approve(client, task["id"], "worktree.discard")
    assert done["status"] == "approved"
    assert not Path(wt["path"]).exists()
    assert wt["branch"] not in git(repo, "branch", "--list")
    assert (repo / "app.txt").read_text(encoding="utf-8") == "Zeile 1\n"
    # Nach dem Verwerfen kein neuer Lauf in derselben Aufgabe mit altem Stand
    t = client.get(f"/api/tasks/{task['id']}").json()
    client.post(
        f"/api/tasks/{task['id']}/transition",
        json={"to": "in_progress", "expected_version": t["version"], "reason": "x"},
    )
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 409 and "verworfen" in r.json()["detail"]


def test_merge_conflict_changes_nothing(client: TestClient, repo: Path) -> None:
    project = _project(client, repo)
    task = _task(client, project, _writer(client))
    _run(client, task)
    (repo / "app.txt").write_text("Zeile 1\nanders im Projekt\n", encoding="utf-8")
    git(repo, "commit", "-qam", "Parallel geändert")
    head = git(repo, "rev-parse", "HEAD")
    _succeed(client, task["id"])
    result = _approve(client, task["id"], "worktree.merge")
    assert result["status"] == "failed"
    assert "Konflikte" in result["result"] and "app.txt" in result["result"]
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "status", "--porcelain") == ""
    assert client.get(f"/api/tasks/{task['id']}/worktree").json()["status"] == "active"


def test_dirty_project_blocks_merge(client: TestClient, repo: Path) -> None:
    project = _project(client, repo)
    task = _task(client, project, _writer(client))
    _run(client, task)
    (repo / "app.txt").write_text("ungespeicherte Arbeit\n", encoding="utf-8")
    _succeed(client, task["id"])
    result = _approve(client, task["id"], "worktree.merge")
    assert result["status"] == "failed" and "nicht übernommene Änderungen" in result["result"]
    assert (repo / "app.txt").read_text(encoding="utf-8") == "ungespeicherte Arbeit\n"


def test_no_worktree_for_read_only_agent_non_git_or_disabled(
    client: TestClient, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Nur-Lese-Agent (Claude Code mit fs.read) arbeitet direkt im Projektordner
    log = tmp_path / "fake.json"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    reader = client.post(
        "/api/agents",
        json={
            "name": "Leser",
            "provider": "Anthropic",
            "adapter_type": "claude_code",
            "kind": "external",
            "permissions": ["fs.read"],
            "config": {"command": [PY, str(Path(__file__).with_name("fake_claude.py"))]},
        },
    ).json()
    project = _project(client, repo)
    task = _task(client, project, reader, "Nur lesen")
    _run(client, task)
    assert Path(json.loads(log.read_text(encoding="utf-8"))["cwd"]) == repo
    assert client.get(f"/api/tasks/{task['id']}/worktree").json() is None

    # Kein Git-Repository → direkt im Ordner
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "app.txt").write_text("x\n", encoding="utf-8")
    p2 = _project(client, plain, name="Ohne Git")
    t2 = _task(client, p2, _writer(client))
    assert _run(client, t2)["working_directory"] == str(plain)
    assert (plain / "neu.txt").exists()

    # Worktrees im Projekt abgeschaltet (ein Ordner gehört nur zu einem Projekt – ADR 0029)
    r = client.patch(f"/api/projects/{project['id']}", json={"use_worktrees": False})
    assert r.status_code == 200 and r.json()["use_worktrees"] is False
    t3 = _task(client, r.json(), _writer(client))
    assert _run(client, t3)["working_directory"] == str(repo)


def test_repo_without_commit_is_explained(client: TestClient, tmp_path: Path) -> None:
    empty = tmp_path / "leer"
    empty.mkdir()
    git(empty, "init", "-q")
    project = _project(client, empty)
    task = _task(client, project, _writer(client))
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 409 and "keinen Commit" in r.json()["detail"]


def test_approval_requires_active_worktree_and_reason(client: TestClient, repo: Path) -> None:
    project = _project(client, repo)
    task = _task(client, project, _writer(client))
    r = client.post(
        f"/api/tasks/{task['id']}/approvals", json={"action": "worktree.discard", "reason": "weg"}
    )
    assert r.status_code == 409
    _run(client, task)
    r = client.post(f"/api/tasks/{task['id']}/approvals", json={"action": "worktree.discard", "reason": "  "})
    assert r.status_code == 422
    first = _approve(client, task["id"], "worktree.discard", approve=False)
    r = client.post(f"/api/approvals/{first['id']}/decide", json={"approve": True})
    assert r.status_code == 409  # schon entschieden


def test_subdirectory_project_uses_matching_subdir(client: TestClient, repo: Path) -> None:
    sub = repo / "pkg"
    sub.mkdir()
    (sub / "app.txt").write_text("unten\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Unterordner")
    project = _project(client, sub, name="Unterprojekt")
    task = _task(client, project, _writer(client))
    run = _run(client, task)
    wt: dict[str, Any] = client.get(f"/api/tasks/{task['id']}/worktree").json()
    assert run["working_directory"] == str(Path(wt["path"]) / "pkg")
    assert (Path(wt["path"]) / "pkg" / "neu.txt").exists()


def test_failed_start_removes_only_its_new_worktree(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P2-1: scheitert der Start nach Anlage des Worktrees, verschwinden Ordner, Branch und Datensätze."""
    from sqlalchemy import select

    from aicc.models import Run, TaskWorktree
    from aicc.services import events

    project = _project(client, repo)
    task = _task(client, project, _writer(client))
    git(repo, "branch", "fremd")  # vorhandener Branch bleibt unberührt
    original = events.record

    def failing(session: Any, type_: str, *args: Any, **kw: Any) -> Any:
        if type_ == "run.queued":
            raise RuntimeError("Testfehler nach dem Anlegen des Worktrees")
        return original(session, type_, *args, **kw)

    monkeypatch.setattr(events, "record", failing)
    with pytest.raises(RuntimeError, match="Testfehler"):
        client.post(f"/api/tasks/{task['id']}/runs")
    monkeypatch.setattr(events, "record", original)

    assert git(repo, "branch", "--list", "aicc/*") == ""
    assert "fremd" in git(repo, "branch", "--list")
    assert git(repo, "worktree", "list").count("\n") == 0  # nur noch das Hauptverzeichnis
    with client.app.state.session_factory() as s:  # type: ignore[attr-defined]
        assert s.scalars(select(Run).where(Run.task_id == task["id"])).all() == []
        assert s.get(TaskWorktree, task["id"]) is None
    # Ein neuer Start legt den Worktree sauber wieder an
    run = _run(client, task)
    assert run["status"] == "succeeded", run
    assert client.get(f"/api/tasks/{task['id']}/worktree").json()["status"] == "active"


def test_failed_start_keeps_existing_worktree(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P2-1: ein bereits vorhandener Worktree wird bei einem gescheiterten Folgestart nie entfernt."""
    from aicc.services import events

    project = _project(client, repo)
    task = _task(client, project, _writer(client))
    assert _run(client, task)["status"] == "succeeded"
    wt = client.get(f"/api/tasks/{task['id']}/worktree").json()
    t = client.get(f"/api/tasks/{task['id']}").json()  # aus der Prüfung zurück in Bearbeitung
    r = client.post(
        f"/api/tasks/{task['id']}/transition", json={"to": "in_progress", "expected_version": t["version"]}
    )
    assert r.status_code == 200, r.text
    original = events.record

    def failing(session: Any, type_: str, *args: Any, **kw: Any) -> Any:
        if type_ == "run.queued":
            raise RuntimeError("Testfehler")
        return original(session, type_, *args, **kw)

    monkeypatch.setattr(events, "record", failing)
    with pytest.raises(RuntimeError):
        client.post(f"/api/tasks/{task['id']}/runs")
    monkeypatch.setattr(events, "record", original)
    assert git(repo, "branch", "--list", wt["branch"]) != ""
    assert Path(wt["path"]).is_dir()
    assert client.get(f"/api/tasks/{task['id']}/worktree").json()["status"] == "active"


def test_failure_inside_ensure_removes_only_the_new_worktree(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P2-1: scheitert `ensure` nach `git worktree add` (Flush/Ereignis), bleibt nichts verwaist zurück."""
    from aicc.models import TaskWorktree
    from aicc.services import events

    project = _project(client, repo)
    task = _task(client, project, _writer(client))
    original = events.record

    def failing(session: Any, type_: str, *args: Any, **kw: Any) -> Any:
        if type_ == "worktree.created":
            raise RuntimeError("Testfehler in ensure")
        return original(session, type_, *args, **kw)

    monkeypatch.setattr(events, "record", failing)
    with pytest.raises(RuntimeError, match="Testfehler in ensure"):
        client.post(f"/api/tasks/{task['id']}/runs")
    monkeypatch.setattr(events, "record", original)
    assert git(repo, "branch", "--list", "aicc/*") == ""
    assert git(repo, "worktree", "list").count("\n") == 0
    assert not (repo.parent / "worktrees" / task["id"]).exists()
    with client.app.state.session_factory() as s:  # type: ignore[attr-defined]
        assert s.get(TaskWorktree, task["id"]) is None


def test_existing_branch_with_same_name_is_never_removed(client: TestClient, repo: Path) -> None:
    """P2-1: belegt schon ein Branch den Namen, scheitert `-b` – der Branch bleibt unverändert."""
    project = _project(client, repo)
    task = _task(client, project, _writer(client))
    branch = f"aicc/datei-ergaenzen-{task['id'][:8]}"
    git(repo, "branch", branch)
    before = git(repo, "rev-parse", branch)
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 409 and "Worktree" in r.json()["detail"], r.text
    assert git(repo, "rev-parse", branch) == before
    assert git(repo, "worktree", "list").count("\n") == 0
    assert client.get(f"/api/tasks/{task['id']}/worktree").json() is None


def test_existing_folder_at_target_is_never_removed(client: TestClient, repo: Path) -> None:
    """P2-1: liegt am Zielort schon ein fremder Ordner, bleibt er samt Inhalt erhalten."""
    project = _project(client, repo)
    task = _task(client, project, _writer(client))
    target = repo.parent / "worktrees" / task["id"]
    target.mkdir(parents=True)
    (target / "fremd.txt").write_text("bleibt\n", encoding="utf-8")
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 409, r.text
    assert (target / "fremd.txt").read_text(encoding="utf-8") == "bleibt\n"
    assert git(repo, "worktree", "list").count("\n") == 0
