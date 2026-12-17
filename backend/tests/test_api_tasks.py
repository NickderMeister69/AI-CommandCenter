from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.conftest import grant, make_agent, make_task, transition


def _assign(client: TestClient, task: dict, agent: dict, role: str = "responsible") -> dict:
    grant(client, agent, task["category"])
    r = client.post(
        f"/api/tasks/{task['id']}/assignments",
        json={"agent_id": agent["id"], "role": role, "reason": "Benchmark-Ergebnis log_analysis"},
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_full_lifecycle_with_quality_gate(client: TestClient) -> None:
    agent = make_agent(client)
    task = make_task(client, risk_level="medium")
    task = _assign(client, task, agent)
    assert task["status"] == "assigned"
    assert task["responsible_agent_id"] == agent["id"]
    assert task["assignments"][0]["reason"] == "Benchmark-Ergebnis log_analysis"

    task = transition(client, task, "in_progress")
    assert task["started_at"] is not None
    assert client.get(f"/api/agents/{agent['id']}").json()["current_task_id"] == task["id"]

    r = client.post(
        f"/api/tasks/{task['id']}/result",
        json={"result": "Ursache: Timeout", "expected_version": task["version"]},
    )
    task = r.json()
    task = transition(client, task, "in_review")

    # Ohne Prüfung: mittleres Risiko verlangt eine bestandene Pflichtprüfung.
    gate = client.get(f"/api/tasks/{task['id']}/gate").json()
    assert gate["passed"] is False

    check = client.post(f"/api/tasks/{task['id']}/checks", json={"name": "pytest", "kind": "test"}).json()
    r = client.post(
        f"/api/tasks/{task['id']}/transition", json={"to": "succeeded", "expected_version": task["version"]}
    )
    assert r.status_code == 409
    assert any("pytest" in reason for reason in r.json()["reasons"])

    client.post(f"/api/checks/{check['id']}/report", json={"status": "failed", "details": "2 Tests rot"})
    assert client.get(f"/api/tasks/{task['id']}/gate").json()["passed"] is False

    rep = client.post(f"/api/checks/{check['id']}/report", json={"status": "passed"}).json()
    assert rep["reported_by_kind"] == "user"
    task = client.get(f"/api/tasks/{task['id']}").json()
    task = transition(client, task, "succeeded")
    assert task["status"] == "succeeded"
    assert task["completed_at"] is not None

    types = [e["type"] for e in client.get("/api/events", params={"task_id": task["id"]}).json()]
    assert "task.gate_rejected" in types
    assert types.count("task.status_changed") == 4  # assigned, in_progress, in_review, succeeded


def test_cannot_skip_to_succeeded(client: TestClient) -> None:
    task = make_task(client)
    r = client.post(f"/api/tasks/{task['id']}/transition", json={"to": "succeeded", "expected_version": 1})
    assert r.status_code == 409


def test_assigned_requires_agent(client: TestClient) -> None:
    task = make_task(client)
    r = client.post(f"/api/tasks/{task['id']}/transition", json={"to": "assigned", "expected_version": 1})
    assert r.status_code == 409


def test_assignment_requires_reason(client: TestClient) -> None:
    agent = make_agent(client)
    task = make_task(client)
    r = client.post(f"/api/tasks/{task['id']}/assignments", json={"agent_id": agent["id"]})
    assert r.status_code == 422


def test_disabled_agent_cannot_be_assigned(client: TestClient) -> None:
    agent = make_agent(client)
    client.post(f"/api/agents/{agent['id']}/disable")
    task = make_task(client)
    r = client.post(f"/api/tasks/{task['id']}/assignments", json={"agent_id": agent["id"], "reason": "test"})
    assert r.status_code == 409


def test_version_conflict(client: TestClient) -> None:
    task = make_task(client)
    client.patch(f"/api/tasks/{task['id']}", json={"priority": "high", "expected_version": 1})
    r = client.patch(f"/api/tasks/{task['id']}", json={"priority": "low", "expected_version": 1})
    assert r.status_code == 409


def test_failure_requires_reason(client: TestClient) -> None:
    agent = make_agent(client)
    task = _assign(client, make_task(client), agent)
    task = transition(client, task, "in_progress")
    r = client.post(
        f"/api/tasks/{task['id']}/transition", json={"to": "failed", "expected_version": task["version"]}
    )
    assert r.status_code == 422
    task = transition(client, task, "failed", reason="Agent lieferte kein verwertbares Ergebnis")
    assert task["completed_at"] is not None
    task = transition(client, task, "planned", reason="Neuer Versuch")
    assert task["completed_at"] is None


def test_dependency_blocks_start(client: TestClient) -> None:
    agent = make_agent(client)
    first = make_task(client, title="Vorarbeit")
    second = make_task(client, title="Folgearbeit", depends_on=[first["id"]])
    assert second["depends_on"] == [first["id"]]
    second = _assign(client, second, agent)
    r = client.post(
        f"/api/tasks/{second['id']}/transition",
        json={"to": "in_progress", "expected_version": second["version"]},
    )
    assert r.status_code == 409
    assert "Abhängigkeit" in r.json()["detail"]


def test_unknown_dependency_rejected(client: TestClient) -> None:
    r = client.post("/api/tasks", json={"title": "x", "category": "other", "depends_on": ["nope"]})
    assert r.status_code == 404


def test_responsible_reassignment_blocked_while_in_progress(client: TestClient) -> None:
    a1 = make_agent(client, "A1")
    a2 = make_agent(client, "A2")
    task = transition(client, _assign(client, make_task(client), a1), "in_progress")
    r = client.post(f"/api/tasks/{task['id']}/assignments", json={"agent_id": a2["id"], "reason": "Wechsel"})
    assert r.status_code == 409
    # Mitwirkende dürfen jederzeit hinzukommen
    task = _assign(client, task, a2, role="contributor")
    assert task["responsible_agent_id"] == a1["id"]


def test_reassignment_ends_previous_responsible(client: TestClient) -> None:
    a1 = make_agent(client, "A1")
    a2 = make_agent(client, "A2")
    task = _assign(client, make_task(client), a1)
    task = _assign(client, task, a2)
    assert task["responsible_agent_id"] == a2["id"]
    ended = [a for a in task["assignments"] if a["agent_id"] == a1["id"]]
    assert ended[0]["ended_at"] is not None


def test_secret_in_description_rejected(client: TestClient) -> None:
    r = client.post("/api/tasks", json={"title": "x", "category": "other", "description": "ghp_" + "z" * 30})
    assert r.status_code == 422


def test_progress_unknown_by_default(client: TestClient) -> None:
    assert make_task(client)["progress"] is None


def _failed_task(client: TestClient) -> dict:
    task = _assign(client, make_task(client), make_agent(client))
    task = transition(client, task, "in_progress")
    return transition(client, task, "failed", reason="Agent lieferte kein verwertbares Ergebnis")


@pytest.mark.parametrize("reason", [None, "", "ab", "  a  ", "   "])
def test_cancel_failed_task_rejects_short_reason(client: TestClient, reason: str | None) -> None:
    task = _failed_task(client)
    r = client.post(
        f"/api/tasks/{task['id']}/transition",
        json={"to": "cancelled", "reason": reason, "expected_version": task["version"]},
    )
    assert r.status_code == 422, r.text
    assert "mindestens 3 Zeichen" in r.json()["detail"]
    after = client.get(f"/api/tasks/{task['id']}").json()
    assert (after["status"], after["version"]) == ("failed", task["version"])
    events = client.get("/api/events", params={"task_id": task["id"]}).json()
    assert not [e for e in events if e["type"] == "task.status_changed" and e["data"]["to"] == "cancelled"]


def test_cancel_failed_task_with_reason_records_actor_and_keeps_failure_time(client: TestClient) -> None:
    task = _failed_task(client)
    failed_at = task["completed_at"]
    task = transition(client, task, "cancelled", reason="abc")  # genau die Mindestlänge
    assert task["status"] == "cancelled"
    assert task["completed_at"] == failed_at  # Reihenfolge der Herabstufung bleibt (ADR 0027)
    changes = [
        e
        for e in client.get("/api/events", params={"task_id": task["id"]}).json()
        if e["type"] == "task.status_changed"
    ]
    last = max(changes, key=lambda e: e["id"])
    assert last["actor_kind"] == "user"
    assert last["data"] == {"from": "failed", "to": "cancelled", "reason": "abc"}
    # Der frühere Fehlschlag bleibt in der Historie erhalten.
    assert any(e["data"]["to"] == "failed" for e in changes)
    # Abgebrochen ist endgültig.
    r = client.post(
        f"/api/tasks/{task['id']}/transition",
        json={"to": "planned", "reason": "nochmal", "expected_version": task["version"]},
    )
    assert r.status_code == 409


def test_failed_task_can_still_be_replanned_without_cancel_rules(client: TestClient) -> None:
    task = _failed_task(client)
    task = transition(client, task, "planned", reason="Neuer Versuch")
    assert (task["status"], task["completed_at"]) == ("planned", None)
    # Abbruch aus anderen Status braucht weiterhin keine Mindestlänge über die bisherige Regel hinaus.
    task = transition(client, task, "cancelled", reason="x")
    assert task["status"] == "cancelled"
