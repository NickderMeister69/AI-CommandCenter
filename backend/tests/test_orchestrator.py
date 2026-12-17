"""Claude Code als Orchestrator: Zugang /api/orchestrator, MCP-Werkzeuge und Delegationslinien.

Lokale Modelle werden über den Ollama-Test-Server aus test_ollama.py angesprochen (nur für Tests,
erzeugt keine echten Modellantworten). Die MCP-Werkzeuge laufen gegen die echte App über den
TestClient – derselbe Weg wie im Betrieb, nur ohne Netzwerk.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aicc.mcp_server import Backend, BackendError, build_server, error_message
from tests.conftest import grant
from tests.test_ollama import FakeOllama, _agent

ORCH = "/api/orchestrator"


@pytest.fixture
def fake() -> Iterator[FakeOllama]:
    f = FakeOllama()
    yield f
    f.close()


def _h(client: TestClient) -> dict[str, str]:
    return {"X-AICC-Orchestrator-Token": client.app.state.hook_token}  # type: ignore[attr-defined]


def _settle(client: TestClient, task_id: str, timeout: float = 20) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = client.get(f"{ORCH}/tasks/{task_id}", headers=_h(client)).json()
        run = data.get("last_run") or {}
        if run and run["status"] not in {"queued", "running"}:
            client.app.state.runner.wait_idle(10)  # type: ignore[attr-defined]
            return client.get(f"{ORCH}/tasks/{task_id}", headers=_h(client)).json()
        time.sleep(0.05)
    raise AssertionError("Lauf wurde nicht rechtzeitig beendet")


def _delegate(client: TestClient, agent: str, **extra: Any) -> dict[str, Any]:
    body = {
        "agent": agent,
        "title": "Log zusammenfassen",
        "description": "Kontext: Timeout um 08:00",
        "risk_level": "low",  # Pflichtangaben seit ADR 0031
        "complexity": "normal",
    }
    body.update(extra)
    r = client.post(f"{ORCH}/tasks", json=body, headers=_h(client))
    assert r.status_code == 201, r.text
    return r.json()


# ------------------------------------------------------------------ Zugang
@pytest.mark.parametrize("token", [None, "falsch"])
def test_orchestrator_requires_local_token(client: TestClient, token: str | None) -> None:
    headers = {} if token is None else {"X-AICC-Orchestrator-Token": token}
    r = client.post(f"{ORCH}/tasks", json={"agent": "x", "title": "t"}, headers=headers)
    assert r.status_code == 401
    assert client.get(f"{ORCH}/tasks/egal", headers=headers).status_code == 401


# ------------------------------------------------------------------ Agenten anlegen
def test_orchestrator_creates_only_local_model_agents(client: TestClient) -> None:
    r = client.post(
        f"{ORCH}/agents",
        json={"name": "Lokal Doku", "model": "qwen2.5:7b", "capabilities": ["documentation"]},
        headers=_h(client),
    )
    assert r.status_code == 201, r.text
    agent = r.json()
    assert agent["adapter_type"] == "ollama"
    assert agent["permissions"] == []  # keine Shell, keine Dateirechte
    assert agent["kind"] == "local"
    # Das Schema kennt keinen Adaptertyp – CLI-Agenten mit Shell-Recht kann Claude Code nicht anlegen
    r = client.post(
        f"{ORCH}/agents",
        json={"name": "Shell", "model": "x", "adapter_type": "cli", "permissions": ["exec.shell"]},
        headers=_h(client),
    )
    assert r.status_code == 201
    assert r.json()["adapter_type"] == "ollama" and r.json()["permissions"] == []
    events = client.get("/api/events", params={"limit": 50}).json()
    created = [e for e in events if e["type"] == "agent.registered"]
    assert created and all(e["actor_kind"] == "orchestrator" for e in created)


# ------------------------------------------------------------------ Delegieren, Nachricht, Review
def test_delegate_to_local_model_runs_and_lands_in_review(client: TestClient, fake: FakeOllama) -> None:
    grant(client, _agent(client, fake, name="Lokal Qwen"), "research")
    data = _delegate(client, "lokal qwen")  # Name ohne Groß-/Kleinschreibung
    assert data["run_id"] and data["agent"] == "Lokal Qwen"
    done = _settle(client, data["task_id"])
    assert done["last_run"]["status"] == "succeeded"
    assert done["status"] == "in_review"  # ein Lauf schließt nie selbst ab
    assert "Timeout in der" in (done["result"] or "")
    assert "Kontext: Timeout um 08:00" in json.dumps(fake.requests[-1])
    task = client.get(f"/api/tasks/{data['task_id']}").json()
    assert task["created_by_kind"] == "orchestrator"


def test_unknown_agent_is_reported(client: TestClient) -> None:
    r = client.post(
        f"{ORCH}/tasks",
        json={"agent": "gibtsnicht", "title": "t", "risk_level": "low", "complexity": "normal"},
        headers=_h(client),
    )
    assert r.status_code == 404
    assert "gibtsnicht" in r.json()["detail"]


def test_message_is_stored_as_orchestrator(client: TestClient, fake: FakeOllama) -> None:
    grant(client, _agent(client, fake), "research")
    data = _delegate(client, "Lokal Qwen", start=False)
    r = client.post(
        f"{ORCH}/tasks/{data['task_id']}/messages",
        json={"content": "Bitte nur die drei wichtigsten Punkte.", "to_agent": "Lokal Qwen"},
        headers=_h(client),
    )
    assert r.status_code == 201, r.text
    assert r.json()["sender_kind"] == "orchestrator"
    summary = client.get(f"{ORCH}/tasks/{data['task_id']}", headers=_h(client)).json()
    assert summary["messages"][-1]["content"] == "Bitte nur die drei wichtigsten Punkte."


def test_review_rejected_sends_back_accepted_closes(client: TestClient, fake: FakeOllama) -> None:
    grant(client, _agent(client, fake), "research")
    task_id = _delegate(client, "Lokal Qwen")["task_id"]
    _settle(client, task_id)
    r = client.post(
        f"{ORCH}/tasks/{task_id}/review",
        json={"accepted": False, "notes": "Ursache fehlt noch."},
        headers=_h(client),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "in_progress"
    # Nacharbeit: neuer Lauf, wieder in Prüfung, dann angenommen
    r = client.post(f"{ORCH}/tasks/{task_id}/runs", headers=_h(client))
    assert r.status_code == 202, r.text
    assert _settle(client, task_id)["status"] == "in_review"
    r = client.post(
        f"{ORCH}/tasks/{task_id}/review",
        json={"accepted": True, "notes": "Plausibel und vollständig."},
        headers=_h(client),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "succeeded", r.json()
    checks = client.get(f"/api/tasks/{task_id}").json()["checks"]
    review = [c for c in checks if c["name"] == "Review (Claude Code)"]
    assert len(review) == 1 and review[0]["status"] == "passed"


def test_review_outside_in_review_is_refused(client: TestClient, fake: FakeOllama) -> None:
    grant(client, _agent(client, fake), "research")
    task_id = _delegate(client, "Lokal Qwen", start=False)["task_id"]
    r = client.post(
        f"{ORCH}/tasks/{task_id}/review", json={"accepted": True, "notes": "passt"}, headers=_h(client)
    )
    assert r.status_code == 409


def test_review_with_failed_required_check_reports_gate_reasons(client: TestClient, fake: FakeOllama) -> None:
    """Das Qualitätsgate gilt auch für Claude Code: offene Pflichtprüfungen verhindern den Abschluss."""
    grant(client, _agent(client, fake), "research")
    task_id = _delegate(client, "Lokal Qwen")["task_id"]
    _settle(client, task_id)
    r = client.post(f"/api/tasks/{task_id}/checks", json={"name": "Tests", "kind": "test", "required": True})
    assert r.status_code == 201, r.text
    r = client.post(
        f"{ORCH}/tasks/{task_id}/review",
        json={"accepted": True, "notes": "sieht gut aus"},
        headers=_h(client),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "in_review"
    assert r.json()["gate_reasons"]


# ------------------------------------------------------------------ MCP-Werkzeuge
class ClientBackend(Backend):
    """Leitet die Aufrufe des MCP-Servers an die Test-App weiter (gleiche Header wie im Betrieb)."""

    def __init__(self, client: TestClient, token: str | None = None) -> None:
        self.client = client
        self.token = token if token is not None else client.app.state.hook_token  # type: ignore[attr-defined]

    def call(self, method: str, path: str, body: dict[str, Any] | None = None, *, timeout: float = 30) -> Any:
        r = self.client.request(
            method,
            path,
            json=body,
            headers={"X-AICC-Client": "mcp", "X-AICC-Orchestrator-Token": self.token},
        )
        if r.status_code >= 400:
            raise BackendError(error_message(r.status_code, r.content))
        return r.json() if r.content else None


def _tool(server: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
    result = asyncio.run(server.call_tool(name, args))
    assert not result.is_error, result
    return json.loads(result.content[0].text)  # type: ignore[no-any-return]


def test_mcp_tools_are_listed(client: TestClient) -> None:
    server = build_server(ClientBackend(client))
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert names == {
        "status",
        "list_local_models",
        "create_local_agent",
        "delegate_task",
        "get_task",
        "send_message",
        "start_run",
        "review_task",
        "request_approval",
        "route_task",
        "create_team_task",
    }


def test_mcp_full_flow_with_local_model(client: TestClient, fake: FakeOllama) -> None:
    grant(client, _agent(client, fake, name="Lokal Qwen"), "research")
    server = build_server(ClientBackend(client))
    status = _tool(server, "status", {})
    assert [a["name"] for a in status["agents"]] == ["Lokal Qwen"]
    assert status["agents"][0]["can_run"] is True

    result = _tool(
        server,
        "delegate_task",
        {
            "agent": "Lokal Qwen",
            "title": "Zusammenfassen",
            "risk_level": "low",
            "complexity": "simple",
            "description": "Text: A, B, C",
            "wait_seconds": 20,
        },
    )
    assert result["status"] == "in_review" and result["last_run"]["status"] == "succeeded"
    task_id = result["task_id"]
    sent = _tool(server, "send_message", {"task_id": task_id, "content": "Kürzer bitte."})
    assert sent["status"] == "stored"
    reviewed = _tool(server, "review_task", {"task_id": task_id, "accepted": True, "notes": "passt so"})
    assert reviewed["status"] == "succeeded"


def test_mcp_reports_backend_errors_readably(client: TestClient) -> None:
    server = build_server(ClientBackend(client, token="falsch"))
    with pytest.raises(Exception, match="Orchestrator") as info:
        asyncio.run(server.call_tool("get_task", {"task_id": "x"}))
    assert "Traceback" not in str(info.value)


def test_backend_without_token_file_explains_next_step(tmp_path: Any) -> None:
    from aicc.config import Settings

    backend = Backend(Settings(hook_token_file=str(tmp_path / "fehlt"), port=1))
    with pytest.raises(BackendError, match="Command Center einmal starten"):
        backend.call("GET", "/api/health")


def test_backend_unreachable_is_explained(tmp_path: Any) -> None:
    from aicc.config import Settings

    token = tmp_path / "token"
    token.write_text("t" * 40, encoding="utf-8")
    backend = Backend(Settings(hook_token_file=str(token), port=1))
    with pytest.raises(BackendError, match="nicht erreichbar"):
        backend.call("GET", "/api/health", timeout=2)


@pytest.mark.parametrize(
    ("code", "body", "text"),
    [
        (404, b'{"detail": "Agent fehlt", "reasons": []}', "Agent fehlt"),
        (409, b'{"detail": "Gate", "reasons": ["Tests offen"]}', "Gate (Tests offen)"),
        (500, b"kaputt", "HTTP 500"),
        (500, b"[1]", "HTTP 500"),
    ],
)
def test_error_message(code: int, body: bytes, text: str) -> None:
    assert error_message(code, body) == text


# ------------------------------------------------------------------ Delegationslinien im Agentennetz
def _hook(client: TestClient, payload: dict[str, Any]) -> None:
    r = client.post(
        "/api/observe/claude-code",
        json={"session_id": "s-orch", "transcript_path": "/x.jsonl", "cwd": "/p", **payload},
        headers={
            "X-AICC-Hook-Token": client.app.state.hook_token,  # type: ignore[attr-defined]
            "X-AICC-Account": "privat",
            "X-AICC-Capture": "metadata",
        },
    )
    assert r.status_code in {200, 204}, r.text


def test_mcp_tool_calls_become_delegation_lines(client: TestClient, fake: FakeOllama) -> None:
    grant(client, _agent(client, fake), "research")
    task_id = _delegate(client, "Lokal Qwen", start=False)["task_id"]
    _hook(client, {"hook_event_name": "SessionStart", "source": "startup"})
    # delegate_task: Aufgaben-ID nur in der Antwort (als JSON-Text, wie MCP ihn liefert)
    _hook(
        client,
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "mcp__aicc__delegate_task",
            "tool_use_id": "tu1",
            "tool_input": {"agent": "Lokal Qwen", "title": "x"},
            "tool_response": [{"type": "text", "text": json.dumps({"task_id": task_id, "status": "x"})}],
        },
    )
    # get_task derselben Aufgabe: keine doppelte Linie
    _hook(
        client,
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "mcp__aicc__get_task",
            "tool_use_id": "tu2",
            "tool_input": {"task_id": task_id},
            "tool_response": {},
        },
    )
    # fremder MCP-Server mit gleichem Feldnamen und unbekannte Aufgabe: ignoriert
    _hook(
        client,
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "mcp__anderer__get_task",
            "tool_use_id": "tu3",
            "tool_input": {"task_id": task_id},
            "tool_response": {},
        },
    )
    _hook(
        client,
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "mcp__aicc__get_task",
            "tool_use_id": "tu4",
            "tool_input": {"task_id": "00000000-0000-0000-0000-000000000000"},
            "tool_response": {},
        },
    )
    sessions = client.get("/api/observe/sessions").json()
    delegations = sessions[0]["delegations"]
    assert [(d["agent_id"], d["task_id"]) for d in delegations] == [("main", task_id)]
    detail = client.get("/api/observe/sessions/s-orch").json()
    assert detail["delegations"][0]["task_id"] == task_id
    # Die Werkzeugantwort selbst wird nicht gespeichert
    assert task_id not in json.dumps(detail["tool_calls"])
