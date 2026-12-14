"""Claude-Code-Adapter: Aufruf, Rechte → Werkzeuge, Ereignisstrom, Verbrauch, Fehlerfälle.

Ausgeführt wird ein echter Prozess (tests/fake_claude.py). Er bildet NUR FÜR TESTS die dokumentierte
Ausgabe der Claude-Code-CLI nach und erzeugt keine KI-Antworten.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from aicc.adapters.base import AdapterConfigError, RunRequest
from aicc.adapters.claude_code import ClaudeCodeAdapter, StreamJsonParser, tools_for
from aicc.domain.enums import ObservedStatus
from aicc.models import ClaudeProfile, Event, ObservedSession, Run, Task, utcnow
from aicc.runner.process import ProcessOutcome
from aicc.services import attempts
from tests.test_runner import _project, _task, _wait_run

FAKE = str(Path(__file__).with_name("fake_claude.py"))
COMMAND = [sys.executable, FAKE]


def _request(perms: tuple[str, ...] = ("fs.read",)) -> RunRequest:
    return RunRequest(
        task_id="t1",
        title="Logs prüfen",
        description="Bitte Ursache finden",
        category="log_analysis",
        working_directory="projekt",
        permissions=perms,
    )


def _agent(client: TestClient, perms: list[str], **config: Any) -> dict:
    r = client.post(
        "/api/agents",
        json={
            "name": "Claude Code Agent",
            "provider": "Anthropic",
            "adapter_type": "claude_code",
            "kind": "external",
            "permissions": perms,
            "config": {"command": COMMAND, **config},
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


# ------------------------------------------------------------------ Konfiguration und Aufruf
@pytest.mark.parametrize(
    ("config", "fragment"),
    [
        ({"permission_mode": "bypassPermissions"}, "bewusst nicht erlaubt"),
        ({"permission_mode": "auto"}, "bewusst nicht erlaubt"),
        ({"model": "a b"}, "config.model"),
        ({"config_dir": "relativ"}, "absoluter Pfad"),
        ({"max_turns": 0}, "max_turns"),
        ({"max_budget_usd": 0}, "max_budget_usd"),
        ({"command": []}, "config.command"),
        ({"timeout_seconds": 5}, "timeout_seconds"),
        ({"evil": 1}, "Unbekannte"),
        ({"follow_account": "ja"}, "follow_account"),
    ],
)
def test_invalid_config_rejected(config: dict[str, Any], fragment: str) -> None:
    with pytest.raises(AdapterConfigError, match=fragment):
        ClaudeCodeAdapter.validate_config(config)


def test_tools_follow_permissions() -> None:
    assert tools_for(()) == []
    assert tools_for(("fs.read",)) == ["Read", "Glob", "Grep"]
    assert tools_for(("fs.read", "fs.write", "fs.create", "exec.shell", "net.access")) == [
        "Read",
        "Glob",
        "Grep",
        "Edit",
        "Write",
        "NotebookEdit",
        "Bash",
        "WebFetch",
        "WebSearch",
    ]
    # Rechte ohne Werkzeug (z. B. Git) geben nichts frei
    assert tools_for(("git.push", "git.destructive")) == []


def test_plan_uses_documented_flags(tmp_path: Path) -> None:
    adapter = ClaudeCodeAdapter(
        {"command": ["claude"], "model": "sonnet", "max_turns": 20, "config_dir": str(tmp_path)}
    )
    plan = adapter.plan(_request(("fs.read", "exec.shell")))
    a = plan.argv
    assert a[:2] == ["claude", "-p"]
    assert a[a.index("--output-format") + 1] == "stream-json" and "--verbose" in a
    assert a[a.index("--permission-mode") + 1] == "dontAsk"
    assert a[a.index("--tools") + 1] == "Read,Glob,Grep,Bash"
    assert a[a.index("--allowedTools") + 1] == "Read,Glob,Grep,Bash"
    assert a[a.index("--disallowedTools") + 1] == "mcp__*"  # keine MCP-Werkzeuge, keine Rück-Delegation
    assert a[a.index("--model") + 1] == "sonnet" and a[a.index("--max-turns") + 1] == "20"
    assert plan.stdin is not None and "# Aufgabe: Logs prüfen" in plan.stdin
    assert plan.env == {"CLAUDE_CONFIG_DIR": str(tmp_path)}


def test_plan_without_permissions_disables_all_tools() -> None:
    plan = ClaudeCodeAdapter({"command": ["claude"]}).plan(_request(()))
    assert plan.argv[plan.argv.index("--tools") + 1] == ""
    assert "--allowedTools" not in plan.argv
    assert plan.env is None  # Standardkonto


# ------------------------------------------------------------------ Ereignisstrom
def _outcome() -> ProcessOutcome:
    return ProcessOutcome(0, False, False, 1000, 0, "roh", pid=1)


def test_parser_renders_events_and_reports_usage() -> None:
    parser = StreamJsonParser()
    lines: list[str] = []
    events = [
        {
            "type": "system",
            "subtype": "init",
            "model": "m1",
            "claude_code_version": "2.1.999",
            "tools": ["Read"],
        },
        {
            "type": "assistant",
            "parent_tool_use_id": None,
            "message": {
                "content": [
                    {"type": "text", "text": "Zeile 1\nZeile 2"},
                    {"type": "tool_use", "name": "Read", "input": {"file_path": "a.py"}},
                ]
            },
        },
        {"type": "system", "subtype": "api_retry", "attempt": 1, "max_retries": 5, "error": "overloaded"},
        {"type": "stream_event", "event": {}},
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": "Fertig: A",
            "num_turns": 2,
            "total_cost_usd": 0.5,
            "usage": {"input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 100},
            "permission_denials": [],
        },
    ]
    for e in events:
        lines += parser.feed(json.dumps(e))
    lines += parser.feed("kein json")
    assert lines[0].startswith("▶ Claude Code 2.1.999 · Modell m1")
    assert lines[1:4] == ["Zeile 1", "Zeile 2", "→ Read a.py"]
    assert lines[4] == "… API-Wiederholung 1/5 (overloaded)"
    assert lines[5].startswith("■ Fertig (success): 2 Schritte, 110 Input-/20 Output-Tokens, ca. 0.5000 USD")
    assert lines[6] == "kein json"
    out = _outcome()
    parser.finish(out)
    assert out.tail == "Fertig: A" and out.error is None and out.line_count == 7
    assert out.usage.model == "m1"
    assert (out.usage.input_tokens.value, out.usage.input_tokens.quality.value) == (110, "calculated")
    assert out.usage.output_tokens.quality.value == "calculated"
    assert (out.usage.cost.value, out.usage.cost.quality.value, out.usage.currency) == (
        0.5,
        "estimated",
        "USD",
    )


def test_parser_without_result_is_an_error_and_keeps_text() -> None:
    parser = StreamJsonParser()
    parser.feed(
        json.dumps(
            {
                "type": "assistant",
                "parent_tool_use_id": None,
                "message": {"content": [{"type": "text", "text": "halb"}]},
            }
        )
    )
    out = _outcome()
    parser.finish(out)
    assert out.error is not None and "kein Ergebnis" in out.error
    assert out.tail == "halb" and out.usage is None


def test_parser_error_result() -> None:
    parser = StreamJsonParser()
    parser.feed(
        json.dumps(
            {
                "type": "result",
                "subtype": "error_max_budget_usd",
                "is_error": True,
                "errors": ["Budget erreicht"],
                "usage": {"input_tokens": 1, "output_tokens": 2},
                "total_cost_usd": 2.0,
            }
        )
    )
    out = _outcome()
    parser.finish(out)
    assert out.error is not None and "Budget erreicht" in out.error
    assert out.usage is not None and out.usage.cost.value == 2.0  # Verbrauch zählt auch bei Fehlern


# ------------------------------------------------------------------ Ende zu Ende
def test_run_end_to_end(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log = tmp_path / "fake.json"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    proj = tmp_path / "proj"
    proj.mkdir()
    cfg = tmp_path / "konto2"
    cfg.mkdir()
    agent = _agent(client, ["fs.read"], config_dir=str(cfg), model="sonnet")
    task = _task(client, _project(client, proj), agent)
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 202, r.text
    assert r.json()["command"][:2] == [sys.executable, FAKE]
    run = _wait_run(client, r.json()["id"])
    assert run["status"] == "succeeded", run

    seen = json.loads(log.read_text(encoding="utf-8"))
    assert seen["config_dir"] == str(cfg) and Path(seen["cwd"]) == proj
    assert "Bitte Fehler finden" in seen["stdin"]
    assert seen["args"][seen["args"].index("--tools") + 1] == "Read,Glob,Grep"

    detail = client.get(f"/api/tasks/{task['id']}").json()
    assert detail["status"] == "in_review"  # das Gate entscheidet
    assert detail["result"] == "Ursache: Timeout der Datenbankverbindung."

    lines = client.get(f"/api/runs/{run['id']}/log").json()["lines"]
    assert lines[0].startswith("▶ Claude Code 2.1.999")
    assert "→ Read logs/app.log" in lines
    assert "  ↳ → Bash rm -rf x" in lines  # Subagent eingerückt
    assert any("Werkzeug abgelehnt" in x for x in lines)
    assert any("Verweigert (fehlende Berechtigung): Bash" in x for x in lines)
    assert "Hinweis auf stderr, kein JSON" in lines
    joined = "\n".join(lines)
    assert "GEHEIM-INHALT" not in joined  # Werkzeugausgaben werden nicht gespeichert
    assert '"type"' not in joined  # keine rohen JSON-Ereignisse

    usage = client.get("/api/usage/summary").json()[0]
    assert usage["input_tokens"] == {"value": 5812, "quality": "calculated", "missing_records": 0}
    assert usage["output_tokens"]["value"] == 340
    assert usage["cost"] == {"value": 0.0421, "quality": "estimated", "missing_records": 0}
    assert usage["currency"] == "USD"


def test_run_error_result_blocks_task(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "error")
    agent = _agent(client, ["fs.read"])
    task = _task(client, _project(client, tmp_path), agent)
    run = _wait_run(client, client.post(f"/api/tasks/{task['id']}/runs").json()["id"])
    assert run["status"] == "failed"
    assert "Maximale Schrittzahl erreicht" in run["error"]
    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "blocked"


def test_run_without_result_fails(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "noresult")
    agent = _agent(client, [])
    task = _task(client, _project(client, tmp_path), agent)
    run = _wait_run(client, client.post(f"/api/tasks/{task['id']}/runs").json()["id"])
    assert run["status"] == "failed" and "kein Ergebnis" in run["error"]


def test_run_can_be_cancelled(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "slow")
    agent = _agent(client, ["fs.read"])
    task = _task(client, _project(client, tmp_path), agent)
    run_id = client.post(f"/api/tasks/{task['id']}/runs").json()["id"]
    import time

    deadline = time.monotonic() + 10
    while client.get(f"/api/runs/{run_id}/log").json()["total_lines"] < 3 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 202
    assert _wait_run(client, run_id)["status"] == "cancelled"


def test_cli_api_retries_stay_within_one_run(
    client: TestClient, session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CLI-interne API-Wiederholungen sind Teil eines Laufs, kein neuer Runner-Versuch (ADR 0026/0028)."""
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "api_retry")
    agent = _agent(client, ["fs.read"])
    task = _task(client, _project(client, tmp_path), agent)
    run = _wait_run(client, client.post(f"/api/tasks/{task['id']}/runs").json()["id"])
    assert run["status"] == "succeeded", run
    lines = client.get(f"/api/runs/{run['id']}/log").json()["lines"]
    assert [x for x in lines if x.startswith("… API-Wiederholung")] == [
        "… API-Wiederholung 1/10 (overloaded)",
        "… API-Wiederholung 2/10 (overloaded)",
    ]
    session.expire_all()
    assert session.scalar(select(func.count(Run.id)).where(Run.task_id == task["id"])) == 1
    task_row = session.get(Task, task["id"])
    assert task_row is not None and task_row.attempts == 1
    assert attempts.round_attempts(session, task["id"]) == 1
    retries = select(func.count(Event.id)).where(Event.task_id == task["id"], Event.type == "run.retry")
    assert session.scalar(retries) == 0


def test_project_is_required(client: TestClient) -> None:
    agent = _agent(client, ["fs.read"])
    task = _task(client, None, agent)
    r = client.post(f"/api/tasks/{task['id']}/runs")
    assert r.status_code == 409


# ------------------------------------------------------------------ Verbindung prüfen
def test_health_reports_version_and_login(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = _agent(client, ["fs.read"])
    r = client.post(f"/api/agents/{agent['id']}/health")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ready"
    assert "2.1.999" in r.json()["status_reason"] and "test@example.invalid" in r.json()["status_reason"]
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "logged_out")
    r = client.post(f"/api/agents/{agent['id']}/health")
    assert r.json()["status"] == "error"
    assert "nicht angemeldet" in r.json()["status_reason"]


def test_health_missing_program() -> None:
    adapter = ClaudeCodeAdapter({"command": ["gibt-es-nicht-claude"]})
    result = adapter.health()
    assert result.reachable is False and "nicht gefunden" in result.detail


# ------------------------------------------------------------------ Konto folgt dem Benutzer
FIXED_DIR = str(Path.cwd() / "fest")  # absolut unter Windows und Linux


def test_follow_account_uses_account_of_latest_session(client: TestClient, session: Session) -> None:
    from datetime import timedelta

    from aicc.services import agents as agent_service

    agent = _agent(client, ["fs.read"], follow_account=True, config_dir=FIXED_DIR)
    row = agent_service.get(session, agent["id"])
    # Ohne beobachtete Sitzung bleibt die gespeicherte Konfiguration
    assert agent_service.effective_config(session, row)["config_dir"] == FIXED_DIR

    session.add_all(
        [
            ClaudeProfile(label="Pro", config_dir="C:/Claude Privat"),
            ClaudeProfile(label="Standard", config_dir=None),
        ]
    )
    now = utcnow()
    status = next(iter(ObservedStatus))
    session.add(
        ObservedSession(id="s1", account_label="Pro", status=status, last_event_at=now - timedelta(hours=1))
    )
    session.commit()
    assert agent_service.effective_config(session, row)["config_dir"] == "C:/Claude Privat"

    # Neuere Sitzung im Standardordner: kein config_dir, Claude Code nutzt den Standardordner
    session.add(ObservedSession(id="s2", account_label="Standard", status=status, last_event_at=now))
    session.commit()
    assert "config_dir" not in agent_service.effective_config(session, row)
    assert agent_service.effective_config(session, row)["follow_account"] is True


def test_without_follow_account_config_is_unchanged(client: TestClient, session: Session) -> None:
    from aicc.services import agents as agent_service

    agent = _agent(client, ["fs.read"], config_dir=FIXED_DIR)
    session.add(ClaudeProfile(label="Pro", config_dir="C:/Claude Privat"))
    session.add(ObservedSession(id="s1", account_label="Pro", status=next(iter(ObservedStatus))))
    session.commit()
    row = agent_service.get(session, agent["id"])
    assert agent_service.effective_config(session, row)["config_dir"] == FIXED_DIR
