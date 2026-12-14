from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import grant, make_agent, make_task


def test_register_agent_is_offline_with_honest_reason(client: TestClient) -> None:
    a = make_agent(client)
    assert a["status"] == "offline"
    assert a["adapter_implemented"] is False
    assert "nicht implementiert" in a["status_reason"]
    assert a["current_task_id"] is None


def test_duplicate_name_conflict(client: TestClient) -> None:
    make_agent(client)
    r = client.post(
        "/api/agents",
        json={"name": "Claude Code", "provider": "x", "adapter_type": "claude_code", "kind": "external"},
    )
    assert r.status_code == 409


def test_unknown_adapter_rejected(client: TestClient) -> None:
    r = client.post(
        "/api/agents", json={"name": "X", "provider": "x", "adapter_type": "magic", "kind": "local"}
    )
    assert r.status_code == 422
    assert "Unbekannter Adaptertyp" in r.json()["detail"]


def test_unknown_permission_rejected(client: TestClient) -> None:
    r = client.post(
        "/api/agents",
        json={
            "name": "X",
            "provider": "x",
            "adapter_type": "ollama",
            "kind": "local",
            "permissions": ["root"],
        },
    )
    assert r.status_code == 422


def test_secret_in_config_rejected_and_not_stored(client: TestClient) -> None:
    r = client.post(
        "/api/agents",
        json={
            "name": "X",
            "provider": "x",
            "adapter_type": "ollama",
            "kind": "local",
            "config": {"api_key": "irrelevant"},
        },
    )
    assert r.status_code == 422
    assert client.get("/api/agents").json() == []


def test_disable_enable(client: TestClient) -> None:
    a = make_agent(client)
    r = client.post(f"/api/agents/{a['id']}/disable")
    assert r.json()["status"] == "stopped"
    assert r.json()["enabled"] is False
    r = client.post(f"/api/agents/{a['id']}/enable")
    assert r.json()["status"] == "offline"


def test_permission_change_is_audited(client: TestClient) -> None:
    a = make_agent(client)
    client.patch(f"/api/agents/{a['id']}", json={"permissions": ["fs.read", "git.commit"]})
    ev = [
        e
        for e in client.get("/api/events", params={"agent_id": a["id"]}).json()
        if e["type"] == "agent.updated"
    ]
    assert ev[-1]["data"]["permissions_before"] == ["fs.read"]
    assert ev[-1]["data"]["permissions_after"] == ["fs.read", "git.commit"]


def test_adapter_catalog_marks_cli_claude_code_and_ollama_implemented(client: TestClient) -> None:
    cat = {c["type_name"]: c for c in client.get("/api/adapters").json()}
    assert set(cat) >= {"cli", "claude_code", "codex", "opencode", "kiro_cli", "ollama", "agentbus"}
    assert sorted(name for name, c in cat.items() if c["implemented"]) == ["claude_code", "cli", "ollama"]
    # Ollama meldet Tokens laut API-Antwort
    assert cat["ollama"]["capabilities"]["reports_tokens"] is True
    # Der CLI-Adapter liefert keine Tokens/Kosten – das muss der Katalog ehrlich ausweisen.
    assert cat["cli"]["capabilities"]["reports_tokens"] is False
    assert cat["cli"]["capabilities"]["reports_cost"] is False
    # Ausführen: CLI braucht exec.shell und einen Arbeitsordner, ein lokales Modell beides nicht
    assert cat["cli"]["required_permission"] == "exec.shell"
    assert cat["ollama"]["required_permission"] is None
    assert cat["ollama"]["capabilities"]["supports_working_directory"] is False
    # Claude Code: Werkzeuge begrenzt Claude Code selbst, braucht aber einen Arbeitsordner
    assert cat["claude_code"]["required_permission"] is None
    assert cat["claude_code"]["capabilities"]["supports_working_directory"] is True
    assert cat["claude_code"]["capabilities"]["reports_cost"] is True


def test_health(client: TestClient) -> None:
    h = client.get("/api/health").json()
    assert h["status"] == "ok"
    assert h["schema_revision"] == "0014"


def test_delete_agent_without_history(client: TestClient) -> None:
    a = make_agent(client)
    r = client.delete(f"/api/agents/{a['id']}")
    assert r.status_code == 200, r.text
    assert client.get(f"/api/agents/{a['id']}").status_code == 404
    deleted = [e for e in client.get("/api/events").json() if e["type"] == "agent.deleted"]
    assert deleted and deleted[0]["data"]["name"] == a["name"]
    # Name ist danach wieder frei
    make_agent(client, name=a["name"])


def test_agent_with_history_cannot_be_deleted(client: TestClient) -> None:
    a = make_agent(client)
    task = make_task(client)
    grant(client, a, task["category"])
    r = client.post(f"/api/tasks/{task['id']}/assignments", json={"agent_id": a["id"], "reason": "Test"})
    assert r.status_code == 201, r.text
    r = client.delete(f"/api/agents/{a['id']}")
    assert r.status_code == 409
    assert "deaktivieren" in r.json()["detail"]
    assert any("Zuweisung" in reason for reason in r.json()["reasons"])
    assert client.get(f"/api/agents/{a['id']}").status_code == 200
