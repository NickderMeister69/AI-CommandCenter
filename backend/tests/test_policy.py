"""Orchestrator-Policy (ADR 0018): Empfehlung selbst, delegieren, zerlegen oder Rückfrage aus Messdaten."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aicc.domain.enums import ActorKind, BenchmarkStatus, RiskLevel, TaskCategory, TaskStatus
from aicc.mcp_server import build_server
from aicc.models import BenchmarkRun, Task
from aicc.services import benchmark, policy
from tests.test_ollama import FakeOllama, _agent
from tests.test_orchestrator import ClientBackend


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


def test_high_correction_rate_blocks_delegation(client: TestClient, fake: FakeOllama, session: Any) -> None:
    from aicc.models import Event

    agent = _agent(client, fake)
    for i in range(5):
        task = Task(
            title="echt",
            category=TaskCategory.RESEARCH,
            created_by_kind="orchestrator",
            status=TaskStatus.SUCCEEDED,
            responsible_agent_id=agent["id"],
        )
        session.add(task)
        session.flush()
        if i < 2:  # 2 von 5 erst nach abgelehntem Review fertig = 40 %
            from aicc.domain.enums import CheckKind
            from aicc.models import QualityCheck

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
    r = policy.recommend(session, category=TaskCategory.RESEARCH)
    assert r["decision"] == "self" and "Korrekturquote 2/5" in r["candidates"][0]["blockers"][0]


def test_route_via_api_and_mcp(client: TestClient, fake: FakeOllama) -> None:
    _agent(client, fake)
    token = client.app.state.hook_token  # type: ignore[attr-defined]
    r = client.post(
        "/api/orchestrator/route",
        json={"category": "research", "complexity": "simple"},
        headers={"X-AICC-Orchestrator-Token": token},
    )
    assert r.status_code == 200 and r.json()["decision"] == "delegate"
    assert client.post("/api/orchestrator/route", json={"category": "research"}).status_code in {401, 403}
    server = build_server(ClientBackend(client))
    result = asyncio.run(server.call_tool("route_task", {"category": "programming"}))
    assert "self" in str(result)
