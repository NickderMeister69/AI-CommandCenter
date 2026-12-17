"""Ende-zu-Ende-Tests der Ausführungsschicht mit echten Prozessen (keine Attrappen)."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aicc.config import Settings
from aicc.main import create_app
from aicc.models import Run, Task
from tests.conftest import BASE_URL, CLIENT_HEADERS, grant

PY = sys.executable


def _project(client: TestClient, path: Path, checks: list[dict] | None = None, name: str = "Demo") -> dict:
    r = client.post("/api/projects", json={"name": name, "path": str(path), "check_commands": checks or []})
    assert r.status_code == 201, r.text
    return r.json()


def _cli_agent(
    client: TestClient,
    code: str,
    *,
    name: str = "Skript-Agent",
    perms: list[str] | None = None,
    timeout: int = 60,
    mode: str = "stdin",
) -> dict:
    r = client.post(
        "/api/agents",
        json={
            "name": name,
            "provider": "lokal",
            "adapter_type": "cli",
            "kind": "local",
            "permissions": perms if perms is not None else ["fs.read", "exec.shell"],
            "config": {"argv": [PY, "-c", code], "prompt_mode": mode, "timeout_seconds": timeout},
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def _task(client: TestClient, project: dict | None, agent: dict, **extra: object) -> dict:
    payload = {
        "title": "Logs analysieren",
        "description": "Bitte Fehler finden",
        "category": "log_analysis",
        "risk_level": "medium",
        "project_id": project["id"] if project else None,
        **extra,
    }
    t = client.post("/api/tasks", json=payload).json()
    grant(client, agent, t["category"])
    r = client.post(f"/api/tasks/{t['id']}/assignments", json={"agent_id": agent["id"], "reason": "Test"})
    assert r.status_code == 201, r.text
    return r.json()


def _wait_run(client: TestClient, run_id: str, timeout: float = 30) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] not in {"queued", "running"}:
            client.app.state.runner.wait_idle(10)  # type: ignore[attr-defined]
            return client.get(f"/api/runs/{run_id}").json()
        time.sleep(0.05)
    raise AssertionError("Lauf wurde nicht rechtzeitig beendet")


def _wait_gone(pid: int, timeout: float = 5.0) -> bool:
    """True, wenn der Prozess beendet ist (verschwunden oder Zombie, der nur noch aufgeräumt wird)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with open(f"/proc/{pid}/status", encoding="utf-8") as fh:
                state = next((ln for ln in fh if ln.startswith("State:")), "")
            if "Z" in state.split()[1:2]:
                return True
        except FileNotFoundError:
            return True
        time.sleep(0.05)
    return False


ECHO = (
    "import sys\n"
    "prompt = sys.stdin.read()\n"
    "print('Erhalten:', prompt.splitlines()[0])\n"
    "print('Nachrichten:', 'Bitte zuerst' in prompt)\n"
    "print('Ursache: Timeout in Modul X')\n"
)


def test_successful_run_end_to_end(client: TestClient, tmp_path: Path) -> None:
    project = _project(client, tmp_path)
    agent = _cli_agent(client, ECHO)
    task = _task(client, project, agent)
    client.post(
        f"/api/tasks/{task['id']}/messages",
        json={"recipient_kind": "agent", "recipient_agent_id": agent["id"], "content": "Bitte zuerst Logs"},
    )

    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 202, r.text
    run = _wait_run(client, r.json()["id"])

    assert run["status"] == "succeeded"
    assert run["exit_code"] == 0
    assert run["output_lines"] == 3
    detail = client.get(f"/api/tasks/{task['id']}").json()
    # Ein Lauf schließt nie selbst ab – das Qualitätsgate entscheidet.
    assert detail["status"] == "in_review"
    assert "Erhalten: # Aufgabe: Logs analysieren" in detail["result"]
    assert "Nachrichten: True" in detail["result"]  # Kontext wurde übergeben

    msgs = client.get(f"/api/tasks/{task['id']}/messages").json()
    result_msg = [m for m in msgs if m["sender_kind"] == "agent"]
    assert len(result_msg) == 1
    assert result_msg[0]["sender_agent_id"] == agent["id"]
    assert result_msg[0]["message_type"] == "result"

    usage = client.get("/api/usage/summary").json()[0]
    assert usage["input_tokens"]["quality"] == "unavailable"
    assert usage["cost"]["quality"] == "unavailable"
    assert usage["duration_ms"]["quality"] == "measured"
    assert usage["duration_ms"]["value"] > 0

    log = client.get(f"/api/runs/{run['id']}/log").json()
    assert log["lines"][-1] == "Ursache: Timeout in Modul X"

    types = [e["type"] for e in client.get("/api/events", params={"task_id": task["id"]}).json()]
    for t in ["run.queued", "run.started", "run.output", "run.finished"]:
        assert t in types
    agent_after = client.get(f"/api/agents/{agent['id']}").json()
    assert agent_after["status"] == "ready"


def test_nonzero_exit_blocks_task(client: TestClient, tmp_path: Path) -> None:
    agent = _cli_agent(client, "import sys; print('kaputt'); sys.exit(3)")
    task = _task(client, _project(client, tmp_path), agent)
    run = _wait_run(client, client.post(f"/api/tasks/{task['id']}/runs").json()["id"])
    assert run["status"] == "failed"
    assert run["exit_code"] == 3
    detail = client.get(f"/api/tasks/{task['id']}").json()
    assert detail["status"] == "blocked"
    assert "Exitcode 3" in detail["status_reason"]


def test_timeout_kills_process(client: TestClient, tmp_path: Path) -> None:
    marker = tmp_path / "nach_timeout.txt"
    code = f"import time; print('start', flush=True); time.sleep(30); open(r'{marker}', 'w').write('x')"
    agent = _cli_agent(client, code, timeout=10)
    task = _task(client, _project(client, tmp_path), agent)
    # Timeout der Konfiguration ist min. 10 s – für den Test direkt kürzer setzen.
    run_id = client.post(f"/api/tasks/{task['id']}/runs").json()["id"]
    run = _wait_run(client, run_id, timeout=25)
    assert run["status"] == "timed_out"
    assert "Zeitlimit" in run["error"]
    assert not marker.exists()
    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "blocked"


def test_cancel_kills_process_tree(client: TestClient, tmp_path: Path) -> None:
    pidfile = tmp_path / "enkel.pid"
    code = (
        "import subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open(r'{pidfile}', 'w').write(str(p.pid))\n"
        "print('läuft', flush=True)\n"
        "time.sleep(60)\n"
    )
    agent = _cli_agent(client, code)
    task = _task(client, _project(client, tmp_path), agent)
    run_id = client.post(f"/api/tasks/{task['id']}/runs").json()["id"]
    deadline = time.monotonic() + 15
    while not pidfile.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert pidfile.exists()
    grandchild = int(pidfile.read_text())

    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 202
    run = _wait_run(client, run_id)
    assert run["status"] == "cancelled"
    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "waiting"
    if os.name == "posix":
        assert _wait_gone(grandchild), "Enkelprozess läuft nach dem Abbruch weiter"


def test_secrets_in_output_are_redacted(client: TestClient, tmp_path: Path) -> None:
    fake = "ghp_" + "s" * 30
    # Token erst zur Laufzeit zusammensetzen – wörtlich in der Konfiguration würde der Secret-Guard ablehnen.
    agent = _cli_agent(client, "print('token ' + 'ghp_' + 's' * 30)")
    task = _task(client, _project(client, tmp_path), agent)
    run = _wait_run(client, client.post(f"/api/tasks/{task['id']}/runs").json()["id"])
    detail = client.get(f"/api/tasks/{task['id']}").json()
    assert fake not in detail["result"]
    assert "[ENTFERNT]" in detail["result"]
    assert fake not in "\n".join(client.get(f"/api/runs/{run['id']}/log").json()["lines"])
    assert fake not in str(client.get("/api/events").json())


@pytest.mark.parametrize(
    ("perms", "with_project", "expected"),
    [
        (["fs.read"], True, "exec.shell"),
        (["fs.read", "exec.shell"], False, "keinem Projekt"),
    ],
)
def test_start_preconditions(
    client: TestClient, tmp_path: Path, perms: list[str], with_project: bool, expected: str
) -> None:
    agent = _cli_agent(client, "print(1)", perms=perms)
    task = _task(client, _project(client, tmp_path) if with_project else None, agent)
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 409
    assert any(expected in reason for reason in r.json()["reasons"])


def test_unimplemented_adapter_cannot_run(client: TestClient, tmp_path: Path) -> None:
    agent = client.post(
        "/api/agents",
        json={
            "name": "CX",
            "provider": "OpenAI",
            "adapter_type": "codex",
            "kind": "external",
            "permissions": ["exec.shell"],
        },
    ).json()
    task = _task(client, _project(client, tmp_path), agent)
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 409
    assert any("kein ausführbarer Adapter" in x for x in r.json()["reasons"])


def test_second_run_rejected_while_active(client: TestClient, tmp_path: Path) -> None:
    agent = _cli_agent(client, "import time; print('x', flush=True); time.sleep(20)")
    task = _task(client, _project(client, tmp_path), agent)
    run_id = client.post(f"/api/tasks/{task['id']}/runs").json()["id"]
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 409
    assert client.post(f"/api/agents/{agent['id']}/disable").status_code == 409  # erst abbrechen
    client.post(f"/api/runs/{run_id}/cancel")
    _wait_run(client, run_id)


def test_missing_program_reports_error(client: TestClient, tmp_path: Path) -> None:
    r = client.post(
        "/api/agents",
        json={
            "name": "X",
            "provider": "p",
            "adapter_type": "cli",
            "kind": "local",
            "permissions": ["exec.shell"],
            "config": {"argv": ["gibt-es-nicht-aicc-123"]},
        },
    )
    agent = r.json()
    health = client.post(f"/api/agents/{agent['id']}/health").json()
    assert health["status"] == "error"
    task = _task(client, _project(client, tmp_path), agent)
    run = _wait_run(client, client.post(f"/api/tasks/{task['id']}/runs").json()["id"])
    assert run["status"] == "failed"
    assert "nicht gefunden" in run["error"]
    assert run["pid"] is None
    usage = client.get("/api/usage/summary").json()[0]
    assert usage["duration_ms"]["quality"] == "unavailable"  # nichts gelaufen → nichts gemessen


def test_health_ok_for_existing_program(client: TestClient) -> None:
    agent = _cli_agent(client, "print(1)")
    h = client.post(f"/api/agents/{agent['id']}/health").json()
    assert h["status"] == "ready"
    assert "Programm gefunden" in h["status_reason"]


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"argv": []},
        {"argv": ["x"], "prompt_mode": "telepathie"},
        {"argv": ["x"], "timeout_seconds": 1},
        {"argv": ["x"], "unbekannt": 1},
    ],
)
def test_cli_config_validation(client: TestClient, config: dict) -> None:
    r = client.post(
        "/api/agents",
        json={"name": "X", "provider": "p", "adapter_type": "cli", "kind": "local", "config": config},
    )
    assert r.status_code == 422


def test_project_checks_run_by_system(client: TestClient, tmp_path: Path) -> None:
    checks = [
        {"name": "tests", "kind": "test", "command": [PY, "-c", "print('3 passed')"]},
        {"name": "lint", "kind": "lint", "command": [PY, "-c", "import sys; print('E501'); sys.exit(1)"]},
        {"name": "fehlt", "kind": "build", "command": ["gibt-es-nicht-aicc-456"], "required": False},
    ]
    project = _project(client, tmp_path, checks)
    agent = _cli_agent(client, "print('fertig')")
    task = _task(client, project, agent)
    _wait_run(client, client.post(f"/api/tasks/{task['id']}/runs").json()["id"])

    r = client.post(f"/api/tasks/{task['id']}/checks/run")
    assert r.status_code == 202
    assert {c["status"] for c in r.json()} == {"pending"}
    client.app.state.runner.wait_idle(30)  # type: ignore[attr-defined]
    detail = client.get(f"/api/tasks/{task['id']}").json()
    by_name = {c["name"]: c for c in detail["checks"]}
    assert by_name["tests"]["status"] == "passed"
    assert by_name["lint"]["status"] == "failed"
    assert by_name["fehlt"]["status"] == "error"
    assert all(c["reported_by_kind"] == "system" for c in detail["checks"])
    assert "E501" in by_name["lint"]["details"]

    gate = client.get(f"/api/tasks/{task['id']}/gate").json()
    assert gate["passed"] is False
    assert any("lint" in x for x in gate["reasons"])
    assert not any("fehlt" in x for x in gate["reasons"])  # optional


@pytest.mark.parametrize(
    ("path", "fragment"),
    [("relativ/pfad", "absolut"), ("/gibt/es/nicht/aicc", "existiert nicht")],
)
def test_project_path_validation(client: TestClient, path: str, fragment: str) -> None:
    r = client.post("/api/projects", json={"name": "X", "path": path})
    assert r.status_code == 422
    assert fragment in r.json()["detail"]


def test_project_rejects_secret_in_check_command(client: TestClient, tmp_path: Path) -> None:
    r = client.post(
        "/api/projects",
        json={
            "name": "X",
            "path": str(tmp_path),
            "check_commands": [
                {"name": "t", "kind": "test", "command": ["curl", "-H", "Authorization: Bearer " + "x" * 30]}
            ],
        },
    )
    assert r.status_code == 422


def test_restart_marks_running_run_interrupted(settings: Settings, tmp_path: Path) -> None:
    with TestClient(create_app(settings), base_url=BASE_URL, headers=CLIENT_HEADERS) as client:
        agent = _cli_agent(client, "print(1)")
        task = _task(client, _project(client, tmp_path), agent)
        factory = client.app.state.session_factory  # type: ignore[attr-defined]
        with factory() as s:
            t = s.get(Task, task["id"])
            assert t is not None
            t.status = t.status.__class__("in_progress")
            s.add(
                Run(
                    task_id=task["id"],
                    agent_id=agent["id"],
                    status="running",
                    started_by_kind="user",
                    working_directory=str(tmp_path),
                    command=["x"],
                    pid=999999,
                )
            )
            s.commit()
    with TestClient(create_app(settings), base_url=BASE_URL, headers=CLIENT_HEADERS) as client:
        runs = client.get(f"/api/tasks/{task['id']}/runs").json()
        assert runs[0]["status"] == "interrupted"
        assert "PID 999999" in runs[0]["error"]
        detail = client.get(f"/api/tasks/{task['id']}").json()
        assert detail["status"] == "blocked"  # nie automatisch erfolgreich
        with client.app.state.session_factory() as s:  # type: ignore[attr-defined]
            run = s.get(Run, runs[0]["id"])
            assert run is not None and run.failure_kind == "interrupted"  # weder Abbruch noch Agentenfehler


# --- R6 / ADR 0026: Ausführungsversuche ---


def _wait_status(client: TestClient, run_id: str, status: str, timeout: float = 15) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if client.get(f"/api/runs/{run_id}").json()["status"] == status:
            return
        time.sleep(0.05)
    raise AssertionError(f"Lauf erreichte nicht den Status {status}")


def _attempts(client: TestClient, task_id: str) -> int:
    factory = client.app.state.session_factory  # type: ignore[attr-defined]
    with factory() as s:
        task = s.get(Task, task_id)
        assert task is not None
        return task.attempts


def test_count_attempt_keeps_version_and_identity_map(client: TestClient, tmp_path: Path) -> None:
    # E2 (ADR 0026): Zählen erhöht Task.version nicht, die eigene Sitzung sieht den neuen Wert ohne refresh,
    # und eine gleichzeitig offene Sitzung mit älterem Stand kann danach ohne Versionskonflikt schreiben.
    from aicc.runner.manager import _count_attempt

    agent = _cli_agent(client, ECHO)
    task = _task(client, _project(client, tmp_path), agent)
    factory = client.app.state.session_factory  # type: ignore[attr-defined]
    with factory() as a, factory() as b:
        t_a = a.get(Task, task["id"])
        t_b = b.get(Task, task["id"])
        assert t_a is not None and t_b is not None
        version = t_a.version
        _count_attempt(a, task["id"])
        assert t_a.attempts == 1  # Identity Map mitgeführt
        a.commit()
        t_b.title = "geändert nach dem Zählen"
        b.commit()  # kein StaleDataError
    with factory() as s:
        t = s.get(Task, task["id"])
        assert t is not None
        assert t.attempts == 1
        assert t.version == version + 1  # nur die Titeländerung zählt als neue Version


def test_attempts_count_started_runs(client: TestClient, tmp_path: Path) -> None:
    agent = _cli_agent(client, ECHO)
    task = _task(client, _project(client, tmp_path), agent)
    assert _attempts(client, task["id"]) == 0
    first = _wait_run(client, client.post(f"/api/tasks/{task['id']}/runs").json()["id"])
    assert first["status"] == "succeeded"
    assert _attempts(client, task["id"]) == 1
    factory = client.app.state.session_factory  # type: ignore[attr-defined]
    with factory() as s:  # zweiten Lauf ermöglichen (wie nach einer Nachbesserung)
        t = s.get(Task, task["id"])
        assert t is not None
        t.status = t.status.__class__("in_progress")
        s.commit()
    second = _wait_run(client, client.post(f"/api/tasks/{task['id']}/runs").json()["id"])
    assert second["status"] == "succeeded"
    assert _attempts(client, task["id"]) == 2


def test_attempts_count_spawn_failure(client: TestClient, tmp_path: Path) -> None:
    agent = client.post(
        "/api/agents",
        json={
            "name": "X",
            "provider": "p",
            "adapter_type": "cli",
            "kind": "local",
            "permissions": ["exec.shell"],
            "config": {"argv": ["gibt-es-nicht-aicc-123"]},
        },
    ).json()
    task = _task(client, _project(client, tmp_path), agent)
    run = _wait_run(client, client.post(f"/api/tasks/{task['id']}/runs").json()["id"])
    assert run["status"] == "failed"
    assert _attempts(client, task["id"]) == 1  # der Runner hatte den Auftrag übernommen (E1)


def test_run_cancelled_while_queued_is_not_an_attempt(settings: Settings, tmp_path: Path) -> None:
    settings = settings.model_copy(update={"max_parallel_runs": 1})
    with TestClient(create_app(settings), base_url=BASE_URL, headers=CLIENT_HEADERS) as client:
        project = _project(client, tmp_path)
        busy_agent = _cli_agent(client, "import time; print('x', flush=True); time.sleep(20)", name="Belegt")
        busy = _task(client, project, busy_agent)
        busy_run = client.post(f"/api/tasks/{busy['id']}/runs").json()["id"]
        _wait_status(client, busy_run, "running")

        agent = _cli_agent(client, ECHO, name="Wartet")
        task = _task(client, project, agent)
        queued = client.post(f"/api/tasks/{task['id']}/runs").json()["id"]
        assert client.get(f"/api/runs/{queued}").json()["status"] == "queued"  # kein freier Platz
        client.post(f"/api/runs/{queued}/cancel")
        client.post(f"/api/runs/{busy_run}/cancel")
        assert _wait_run(client, queued)["status"] == "cancelled"
        _wait_run(client, busy_run)
        assert _attempts(client, task["id"]) == 0
        assert _attempts(client, busy["id"]) == 1


def test_unique_index_turns_race_into_conflict(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Überholt ein zweiter Start die Vorprüfung, verhindert der Index den zweiten aktiven Lauf (409)."""
    agent = _cli_agent(client, ECHO)
    task = _task(client, _project(client, tmp_path), agent)
    factory = client.app.state.session_factory  # type: ignore[attr-defined]
    with factory() as s:
        s.add(
            Run(
                task_id=task["id"],
                agent_id=agent["id"],
                status="running",
                started_by_kind="user",
                working_directory=str(tmp_path),
                command=["x"],
            )
        )
        s.commit()
    monkeypatch.setattr("aicc.runner.manager.ACTIVE_RUN_STATES", ())  # Vorprüfung „verpasst“ den Lauf
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 409, r.text
    assert "läuft bereits ein Lauf" in r.text
    with factory() as s:
        assert len(s.query(Run).filter(Run.task_id == task["id"]).all()) == 1
        task_row = s.get(Task, task["id"])
        assert task_row is not None and task_row.attempts == 0
