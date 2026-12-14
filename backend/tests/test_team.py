"""Agent-zu-Agent-Kommunikation (ADR 0019): Marker in der Antwort → Nachrichten, Rückfragen starten Läufe.

Die Antworten kommen vom Ollama-Test-Server (künstlich, je Modell und Aufgabentext festgelegt).
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aicc.domain.enums import MessageType
from aicc.services import team
from tests.conftest import grant
from tests.test_ollama import FakeOllama, _agent


@pytest.fixture
def fake() -> Iterator[FakeOllama]:
    f = FakeOllama()
    yield f
    f.close()


def _orch(client: TestClient) -> dict[str, str]:
    return {"X-AICC-Orchestrator-Token": client.app.state.hook_token}  # type: ignore[attr-defined]


def _prompt(body: dict[str, Any]) -> str:
    return json.dumps(body.get("messages", []), ensure_ascii=False)


def _team(client: TestClient, fake: FakeOllama) -> tuple[str, str, str]:
    grant(client, _agent(client, fake, name="Log-Agent", model="qwen2.5:7b"), "research")
    grant(client, _agent(client, fake, name="Konfig-Agent", model="llama3.2:latest"), "research")
    r = client.post(
        "/api/orchestrator/team-tasks",
        json={"title": "Langsamer Shop", "complexity": "normal"},
        headers=_orch(client),
    )
    assert r.status_code == 201, r.text
    parent = r.json()["task_id"]
    ids = []
    for agent, title in [("Log-Agent", "Logs prüfen"), ("Konfig-Agent", "Konfiguration prüfen")]:
        r = client.post(
            "/api/orchestrator/tasks",
            json={
                "agent": agent,
                "title": title,
                "description": "Bitte prüfen.",
                "parent": parent,
                "risk_level": "low",  # Pflichtangaben seit ADR 0031
                "complexity": "normal",
            },
            headers=_orch(client),
        )
        assert r.status_code == 201, r.text
        ids.append(r.json()["task_id"])
    return parent, ids[0], ids[1]


def _settle(client: TestClient, done: Any, timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        client.app.state.runner.wait_idle(10)  # type: ignore[attr-defined]
        if done():
            return
        time.sleep(0.1)
    raise AssertionError("Team ist nicht rechtzeitig fertig geworden")


def test_parse_markers() -> None:
    text = (
        "<think>FRAGE an X: intern</think>Bericht.\n"
        "- **FRAGE an Konfig-Agent:** Wie hoch ist das Timeout?\n"
        "Gemeint ist der Datenbank-Pool.\n\n"
        "Weiterer Text gehört nicht dazu.\n"
        "ERKENNTNIS: Fehler ab 12:00\n"
        "antwort an „Log-Agent“: 30 Sekunden"
    )
    assert team.parse(text) == [
        team.Marker(
            MessageType.QUESTION, "Konfig-Agent", "Wie hoch ist das Timeout?\nGemeint ist der Datenbank-Pool."
        ),
        team.Marker(MessageType.FINDING, None, "Fehler ab 12:00"),
        team.Marker(MessageType.ANSWER, "Log-Agent", "30 Sekunden"),
    ]


def test_question_answer_round_trip_between_agents(client: TestClient, fake: FakeOllama) -> None:
    prompts: dict[str, list[str]] = {"qwen2.5:7b": [], "llama3.2:latest": []}

    def reply(body: dict[str, Any]) -> list[str]:
        text = _prompt(body)
        prompts[body["model"]].append(text)
        if body["model"] == "qwen2.5:7b":  # Log-Agent
            if "30 Sekunden" in text:
                return ["Ursache: Timeout von 30 s ist zu knapp."]
            return [
                "Viele Timeouts.\nFRAGE an Konfig-Agent: Wie hoch ist das Timeout?\n\n"
                "ERKENNTNIS: Fehler ab 12:00"
            ]
        if "Wie hoch ist das Timeout?" in text:  # Konfig-Agent, nachdem die Frage zugestellt wurde
            return ["ANTWORT an Log-Agent: 30 Sekunden"]
        return ["Konfiguration unauffällig."]

    fake.reply = reply
    parent, log_task, cfg_task = _team(client, fake)

    def task(tid: str) -> dict[str, Any]:
        return client.get(f"/api/orchestrator/tasks/{tid}", headers=_orch(client)).json()

    _settle(client, lambda: "30 s" in (task(log_task)["result"] or ""))

    assert "Log-Agent: Logs prüfen" in prompts["llama3.2:latest"][0]  # Team-Briefing im Aufgabentext
    assert "FRAGE an <Name>" in prompts["llama3.2:latest"][0]
    assert any("[Log-Agent/question] Wie hoch ist das Timeout?" in p for p in prompts["llama3.2:latest"])
    assert any("[Konfig-Agent/answer] 30 Sekunden" in p for p in prompts["qwen2.5:7b"])
    assert any("[Team · Log-Agent/finding] Fehler ab 12:00" in p for p in prompts["llama3.2:latest"][1:])

    overview = task(parent)
    assert [s["agent"] for s in overview["subtasks"]] == ["Log-Agent", "Konfig-Agent"]
    assert {"from": "Log-Agent", "to": "team", "type": "finding"}.items() <= overview["messages"][0].items()
    q = next(m for m in task(cfg_task)["messages"] if m["type"] == "question")
    assert (q["from"], q["to"]) == ("Log-Agent", "Konfig-Agent")
    runs = [e for e in client.get("/api/events?limit=500").json() if e["type"] == "team.auto_run"]
    assert len(runs) == 2  # eine Rückfrage, eine Antwort – sonst nichts automatisch


def test_auto_runs_are_capped(client: TestClient, fake: FakeOllama) -> None:
    def reply(body: dict[str, Any]) -> list[str]:
        other = "Konfig-Agent" if body["model"] == "qwen2.5:7b" else "Log-Agent"
        return [f"FRAGE an {other}: Und du? ({len(fake.requests)})"]  # fragen sich endlos gegenseitig

    fake.reply = reply
    _team(client, fake)

    def count() -> int:
        return sum(1 for e in client.get("/api/events?limit=1000").json() if e["type"] == "team.auto_run")

    _settle(client, lambda: count() >= team.MAX_AUTO_RUNS)
    client.app.state.runner.wait_idle(10)  # type: ignore[attr-defined]
    time.sleep(0.5)
    client.app.state.runner.wait_idle(10)  # type: ignore[attr-defined]
    assert count() == team.MAX_AUTO_RUNS
    assert len(fake.requests) == 2 + team.MAX_AUTO_RUNS


def test_unknown_recipient_goes_to_orchestrator(client: TestClient, fake: FakeOllama) -> None:
    fake.reply = lambda body: ["FRAGE an Niemand: Hallo?"] if body["model"] == "qwen2.5:7b" else ["ok"]
    _, log_task, _ = _team(client, fake)
    _settle(client, lambda: client.get(f"/api/tasks/{log_task}").json()["status"] == "in_review")
    msgs = client.get(f"/api/orchestrator/tasks/{log_task}", headers=_orch(client)).json()["messages"]
    note = next(m for m in msgs if m["type"] == "note")
    assert note["to"] == "orchestrator" and "Niemand" in note["content"]
