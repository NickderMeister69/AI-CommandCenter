"""Orchestrator-Policy (ADR 0018): Empfehlung selbst, delegieren, zerlegen oder Rückfrage aus Messdaten."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aicc.domain.enums import ActorKind, BenchmarkStatus, RiskLevel, TaskCategory, TaskStatus
from aicc.mcp_server import build_server
from aicc.models import BenchmarkRun, Task
from aicc.services import benchmark, policy
from tests.test_ollama import FakeOllama, _agent
from tests.test_orchestrator import ClientBackend, _hook


@pytest.fixture
def fake() -> Iterator[FakeOllama]:
    f = FakeOllama()
    yield f
    f.close()


def _bench(session: Any, agent_id: str, category: TaskCategory, passed: int, failed: int = 0) -> None:
    for i in range(passed + failed):
        task = Task(title="b", category=category, created_by_kind="system", status=TaskStatus.SUCCEEDED)
        session.add(task)
        session.flush()
        session.add(
            BenchmarkRun(
                benchmark_id="x/y",
                category=category,
                agent_id=agent_id,
                task_id=task.id,
                fingerprint="f",
                status=BenchmarkStatus.PASSED if i < passed else BenchmarkStatus.FAILED,
            )
        )
    session.commit()
    benchmark.refresh_level(session, agent_id, category)


def test_without_proven_agent_the_orchestrator_does_it_itself(
    client: TestClient, fake: FakeOllama, session: Any
) -> None:
    _agent(client, fake)
    r = policy.recommend(session, category=TaskCategory.PROGRAMMING)
    assert r["decision"] == "self"
    assert "nötig mindestens assisted" in r["candidates"][0]["blockers"][0]


def test_delegates_to_best_proven_agent_and_requires_review(
    client: TestClient, fake: FakeOllama, session: Any
) -> None:
    weak = _agent(client, fake, name="Schwach")
    strong = _agent(client, fake, name="Stark")
    _bench(session, weak["id"], TaskCategory.RESEARCH, 10, 6)
    _bench(session, strong["id"], TaskCategory.RESEARCH, 16)
    r = policy.recommend(session, category=TaskCategory.RESEARCH)
    assert (r["decision"], r["agent"], r["review_required"]) == ("delegate", "Stark", True)
    # hohes Risiko verlangt Stufe review – nur „Stark“ erfüllt sie
    high = policy.recommend(session, category=TaskCategory.RESEARCH, risk=RiskLevel.HIGH)
    assert high["agent"] == "Stark" and high["required_level"] == "review"
    assert [c["eligible"] for c in high["candidates"]] == [True, False]


def test_critical_risk_and_open_questions_are_never_delegated(
    client: TestClient, fake: FakeOllama, session: Any
) -> None:
    _agent(client, fake)
    assert (
        policy.recommend(session, category=TaskCategory.RESEARCH, risk=RiskLevel.CRITICAL)["decision"]
        == "self"
    )
    asked = policy.recommend(session, category=TaskCategory.RESEARCH, open_questions=["Welche Version?"])
    assert asked["decision"] == "ask" and asked["questions"] == ["Welche Version?"]


def test_local_models_share_one_parallel_slot(client: TestClient, fake: FakeOllama, session: Any) -> None:
    _agent(client, fake, name="A")
    _agent(client, fake, name="B")
    r = policy.recommend(session, category=TaskCategory.LOG_ANALYSIS, parts=3)
    assert r["decision"] == "decompose" and r["parallel"] == 1  # eine GPU


def _finished_tasks(session: Any, agent_id: str, total: int, rejected: int) -> None:
    """Echte, abgeschlossene Aufgaben; die ersten `rejected` hatten ein abgelehntes Review."""
    from aicc.domain.enums import CheckKind
    from aicc.models import Event, QualityCheck

    for i in range(total):
        task = Task(
            title="echt",
            category=TaskCategory.RESEARCH,
            created_by_kind="orchestrator",
            status=TaskStatus.SUCCEEDED,
            responsible_agent_id=agent_id,
        )
        session.add(task)
        session.flush()
        if i < rejected:
            check = QualityCheck(task_id=task.id, name="Review", kind=CheckKind.REVIEW, required=True)
            session.add(check)
            session.flush()
            session.add(
                Event(
                    type="check.reported",
                    actor_kind=ActorKind.ORCHESTRATOR,
                    task_id=task.id,
                    data={"check_id": check.id, "to": "failed"},
                )
            )
    session.commit()


def test_high_correction_rate_blocks_delegation(client: TestClient, fake: FakeOllama, session: Any) -> None:
    agent = _agent(client, fake)
    _finished_tasks(session, agent["id"], total=5, rejected=2)  # 40 %
    r = policy.recommend(session, category=TaskCategory.RESEARCH)
    assert r["decision"] == "self" and "Korrekturquote 2/5" in r["candidates"][0]["blockers"][0]


def test_high_correction_rate_lowers_the_level(client: TestClient, fake: FakeOllama, session: Any) -> None:
    from aicc.domain.enums import LevelSource, ReleaseLevel

    agent = _agent(client, fake)
    _bench(session, agent["id"], TaskCategory.RESEARCH, 16)
    assert benchmark.level_of(session, agent["id"], TaskCategory.RESEARCH) is ReleaseLevel.REVIEW
    _finished_tasks(session, agent["id"], total=5, rejected=1)  # 20 % – noch in Ordnung
    assert benchmark.refresh_level(session, agent["id"], TaskCategory.RESEARCH) is ReleaseLevel.REVIEW
    _finished_tasks(session, agent["id"], total=5, rejected=4)  # zusammen 5/10 = 50 %
    assert benchmark.refresh_level(session, agent["id"], TaskCategory.RESEARCH) is ReleaseLevel.ASSISTED
    row = benchmark.level_row(session, agent["id"], TaskCategory.RESEARCH)
    assert row is not None and row.source is LevelSource.PERFORMANCE
    assert "Korrekturquote 5/10" in row.reason


def test_route_via_api_and_mcp(client: TestClient, fake: FakeOllama) -> None:
    _agent(client, fake)
    token = client.app.state.hook_token  # type: ignore[attr-defined]
    r = client.post(
        "/api/orchestrator/route",
        json={"category": "research", "complexity": "simple"},
        headers={"X-AICC-Orchestrator-Token": token},
    )
    assert r.status_code == 200 and r.json()["decision"] == "delegate"
    assert (r.json()["model_hint"], r.json()["escalation_reasons"]) == ("local", [])
    assert client.post("/api/orchestrator/route", json={"category": "research"}).status_code in {401, 403}
    server = build_server(ClientBackend(client))
    result = asyncio.run(server.call_tool("route_task", {"category": "programming"}))
    assert "self" in str(result)


def _usage(session: Any, agent_id: str, cost: float, currency: str, seconds: float, n: int = 3) -> None:
    from aicc.domain.enums import MeasurementQuality as Q
    from aicc.models import UsageRecord

    for _ in range(n):
        task = Task(title="echt", category=TaskCategory.RESEARCH, created_by_kind="orchestrator")
        session.add(task)
        session.flush()
        session.add(
            UsageRecord(
                task_id=task.id,
                agent_id=agent_id,
                tokens_quality=Q.UNAVAILABLE,
                cost=cost,
                currency=currency,
                cost_quality=Q.CALCULATED,
                duration_ms=int(seconds * 1000),
                duration_quality=Q.MEASURED,
                source="test",
            )
        )
    session.commit()


def test_cost_and_runtime_decide_only_between_equally_proven_agents(
    client: TestClient, fake: FakeOllama, session: Any
) -> None:
    slow = _agent(client, fake, name="Langsam")
    fast = _agent(client, fake, name="Schnell")
    for a in (slow, fast):
        _bench(session, a["id"], TaskCategory.RESEARCH, 16)
    _usage(session, slow["id"], 0.0, "EUR", 90)
    _usage(session, fast["id"], 0.0, "EUR", 20)
    r = policy.recommend(session, category=TaskCategory.RESEARCH)
    assert r["agent"] == "Schnell" and "typisch 20.0 s" in r["reason"]
    by_name = {c["agent"]: c for c in r["candidates"]}
    assert (by_name["Langsam"]["median_s"], by_name["Langsam"]["cost_per_task"]) == (90.0, 0.0)

    # Quality first: deutlich besser belegter Agent gewinnt trotz Kosten und Laufzeit.
    proven = _agent(client, fake, name="Bewährt")
    _bench(session, proven["id"], TaskCategory.RESEARCH, 60)
    _usage(session, proven["id"], 0.5, "USD", 300)
    assert policy.recommend(session, category=TaskCategory.RESEARCH)["agent"] == "Bewährt"


@pytest.mark.parametrize(
    ("category", "risk", "complexity", "hint", "reasons"),
    [
        (TaskCategory.PROGRAMMING, RiskLevel.LOW, "normal", "sonnet", 0),
        (TaskCategory.DEBUGGING, RiskLevel.LOW, "normal", "sonnet", 0),
        (TaskCategory.DEBUGGING, RiskLevel.LOW, "complex", "opus", 1),
        (TaskCategory.PROGRAMMING, RiskLevel.LOW, "complex", "sonnet", 0),
        (TaskCategory.ARCHITECTURE, RiskLevel.LOW, "normal", "opus", 1),
        (TaskCategory.PROGRAMMING, RiskLevel.HIGH, "normal", "opus", 1),
        (TaskCategory.ARCHITECTURE, RiskLevel.CRITICAL, "normal", "opus", 2),
    ],
)
def test_model_hint_without_delegation(
    session: Any, category: TaskCategory, risk: RiskLevel, complexity: Any, hint: str, reasons: int
) -> None:
    r = policy.recommend(session, category=category, risk=risk, complexity=complexity)
    assert r["decision"] == "self"
    assert (r["model_hint"], len(r["escalation_reasons"])) == (hint, reasons)


def test_model_hint_is_local_only_when_delegated_to_a_local_agent(
    client: TestClient, fake: FakeOllama, session: Any
) -> None:
    agent = _agent(client, fake)
    assert policy.recommend(session, category=TaskCategory.RESEARCH)["model_hint"] == "local"
    # zerlegen, Rückfrage oder selbst: kein lokaler Hinweis, auch wenn ein lokaler Agent geeignet ist
    assert policy.recommend(session, category=TaskCategory.RESEARCH, parts=2)["model_hint"] == "sonnet"
    asked = policy.recommend(session, category=TaskCategory.RESEARCH, open_questions=["?"])
    assert asked["model_hint"] == "sonnet"
    # hohes Risiko mit bewährtem lokalen Agenten: delegieren bleibt lokal, die Gründe stehen trotzdem da
    _bench(session, agent["id"], TaskCategory.RESEARCH, 16)
    high = policy.recommend(session, category=TaskCategory.RESEARCH, risk=RiskLevel.HIGH)
    assert (high["decision"], high["model_hint"]) == ("delegate", "local")
    assert high["escalation_reasons"]


def test_routing_decision_is_stored_and_linked_to_the_session(client: TestClient, fake: FakeOllama) -> None:
    """ADR 0030: jede Empfehlung wird gespeichert; die Hook-Meldung ordnet sie Sitzung und Agent zu."""
    _agent(client, fake)
    headers = {"X-AICC-Orchestrator-Token": client.app.state.hook_token}  # type: ignore[attr-defined]
    body = {"category": "architecture", "risk_level": "high", "open_questions": ["geheim? nein"]}
    first = client.post("/api/orchestrator/route", json=body, headers=headers).json()
    second = client.post("/api/orchestrator/route", json={"category": "research"}, headers=headers).json()
    assert first["routing_id"] != second["routing_id"]

    def route_hook(tool_use_id: str, response: Any) -> None:
        payload = {"hook_event_name": "PostToolUse", "tool_name": "mcp__aicc__route_task"}
        _hook(client, {**payload, "tool_use_id": tool_use_id, "tool_input": {}, "tool_response": response})

    _hook(client, {"hook_event_name": "SessionStart", "source": "startup"})
    route_hook("r1", [{"type": "text", "text": json.dumps(first)}])  # wie MCP es liefert: JSON als Text
    route_hook("r2", {"text": "kaputt"})  # ohne ID: nichts passiert
    route_hook("r3", [{"type": "text", "text": json.dumps(first)}])  # erneut: bleibt einmal zugeordnet

    mine = client.get("/api/orchestrator/routing-decisions?session_id=s-orch", headers=headers).json()
    assert [d["id"] for d in mine] == [first["routing_id"]]
    row = mine[0]
    assert (row["session_id"], row["agent_id"]) == ("s-orch", "main")
    assert (row["decision"], row["model_hint"], row["category"], row["risk_level"]) == (
        first["decision"],
        "opus",
        "architecture",
        "high",
    )
    assert row["escalation_reasons"] == first["escalation_reasons"] and row["open_questions"] == 1
    assert "geheim" not in json.dumps(mine)  # Fragen nur gezählt, nicht gespeichert
    everything = client.get("/api/orchestrator/routing-decisions", headers=headers).json()
    assert {d["id"] for d in everything} == {first["routing_id"], second["routing_id"]}
    assert client.get("/api/orchestrator/routing-decisions").status_code in {401, 403}
    # Oberfläche: gleiche Daten ohne Hook-Token, nur lesend.
    assert client.get("/api/routing-decisions?session_id=s-orch").json() == mine
    assert len(client.get("/api/routing-decisions?limit=1").json()) == 1
    assert client.get("/api/routing-decisions?limit=0").status_code == 422
