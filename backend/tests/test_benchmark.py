"""Benchmark: Aufgaben, Auswertung gegen den Schlüssel, Warteschlange, Freigabestufen und Delegations-Policy.

Die Läufe gehen an den Ollama-Test-Server aus test_ollama.py (erzeugt keine echten Modellantworten).
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aicc.domain.enums import TaskCategory
from aicc.services import benchmark
from tests.test_ollama import FakeOllama, _agent

REPO_BENCHMARKS = Path(__file__).resolve().parents[2] / "benchmarks"


@pytest.fixture
def fake() -> Iterator[FakeOllama]:
    f = FakeOllama()
    yield f
    f.close()


@pytest.fixture
def bench_dir(tmp_path: Path, client: TestClient) -> Path:
    """Eine kleine Log-Analyse-Aufgabe; der Schlüssel verlangt „Timeout“ und Zeile 3."""
    d = tmp_path / "bench" / "log_analysis" / "01-test"
    d.mkdir(parents=True)
    (d / "prompt.md").write_text("Finde die Ursache im Log.", encoding="utf-8")
    (d / "task.json").write_text(
        json.dumps(
            {
                "title": "Log prüfen",
                "expect": [
                    {"label": "Timeout", "any": ["timeout"]},
                    {"label": "Zeile 3", "any": ["zeile\\s*3\\b"]},
                ],
                "forbid": [{"label": "Netzwerk", "any": ["netzwerk"]}],
            }
        ),
        encoding="utf-8",
    )
    client.app.state.settings.benchmarks_dir = str(tmp_path / "bench")  # type: ignore[attr-defined]
    return tmp_path / "bench"


def _wait(client: TestClient, expected: int, timeout: float = 20) -> list[dict[str, Any]]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        client.app.state.runner.wait_idle(10)  # type: ignore[attr-defined]
        runs = client.get("/api/benchmark/runs").json()
        if sum(1 for r in runs if r["status"] != "pending") >= expected:
            return runs
        time.sleep(0.05)
    raise AssertionError("Benchmark wurde nicht rechtzeitig ausgewertet")


def _profile(client: TestClient, agent_id: str, category: str) -> dict[str, Any]:
    for p in client.get("/api/benchmark/profiles").json():
        if p["agent_id"] == agent_id:
            return next(c for c in p["categories"] if c["category"] == category)
    raise AssertionError("Agent fehlt im Profil")


# ------------------------------------------------------------------ Aufgaben und Schlüssel
def test_repository_benchmarks_load_and_reference_answers_pass() -> None:
    """Jeder Schlüssel ist erfüllbar (Musterantwort besteht) und nicht trivial (leere Antwort scheitert)."""
    tasks = benchmark.load_all(REPO_BENCHMARKS)
    assert len(tasks) >= 8
    assert {t.category for t in tasks} >= {
        TaskCategory.LOG_ANALYSIS,
        TaskCategory.RESEARCH,
        TaskCategory.DOCUMENTATION,
    }
    for t in tasks:
        reference = (REPO_BENCHMARKS / t.id / "reference.md").read_text(encoding="utf-8")
        assert benchmark.grade(reference, t.expect, t.forbid)["passed"], t.id
        assert not benchmark.grade("Ich weiß es nicht.", t.expect, t.forbid)["passed"], t.id
        assert reference.strip() not in t.prompt  # die Musterantwort geht nie an den Agenten


def test_grade_reports_missing_and_forbidden_and_ignores_thinking() -> None:
    expect = [{"label": "A", "any": ["alpha"]}, {"label": "B", "any": ["beta"]}]
    forbid = [{"label": "X", "any": ["falsch"]}]
    assert benchmark.grade("ALPHA und Beta", expect, forbid) == {
        "passed": True,
        "score": 1.0,
        "found": ["A", "B"],
        "missing": [],
        "forbidden": [],
    }
    result = benchmark.grade("<think>beta</think> alpha, falsch", expect, forbid)
    assert not result["passed"] and result["missing"] == ["B"] and result["forbidden"] == ["X"]
    assert result["score"] == 0.5


def test_invalid_definition_is_rejected(tmp_path: Path) -> None:
    d = tmp_path / "research" / "kaputt"
    d.mkdir(parents=True)
    (d / "prompt.md").write_text("Frage", encoding="utf-8")
    (d / "task.json").write_text(json.dumps({"expect": [{"label": "x", "any": []}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="any"):
        benchmark.load_all(tmp_path)


@pytest.mark.parametrize(
    ("k", "n", "lower", "upper"),
    [(0, 0, 0.0, 1.0), (10, 10, 0.722, 1.0), (16, 16, 0.806, 1.0), (0, 10, 0.0, 0.278)],
)
def test_wilson_interval(k: int, n: int, lower: float, upper: float) -> None:
    lo, hi = benchmark.wilson(k, n)
    assert lo == pytest.approx(lower, abs=0.001) and hi == pytest.approx(upper, abs=0.001)


# ------------------------------------------------------------------ Läufe
def test_benchmark_runs_sequentially_and_is_graded(
    client: TestClient, fake: FakeOllama, bench_dir: Path
) -> None:
    fake.chunks = ["Ursache: Timeout ", "in Zeile 3."]
    agent = _agent(client, fake)
    r = client.post("/api/benchmark/runs", json={"agent_id": agent["id"], "repeat": 3})
    assert r.status_code == 202, r.text
    assert r.json() == {"queued": 3}
    runs = _wait(client, 3)
    assert [x["status"] for x in runs] == ["passed"] * 3
    assert fake.max_active == 1  # ein Agent bearbeitet immer nur einen Benchmark zugleich
    sent = json.dumps(fake.requests)
    assert "Finde die Ursache im Log." in sent and "zeile" not in sent.lower()  # Schlüssel bleibt geheim
    task = client.get(f"/api/tasks/{runs[0]['task_id']}").json()
    assert task["status"] == "succeeded"  # über das reguläre Gate abgeschlossen
    profile = _profile(client, agent["id"], "log_analysis")
    assert (profile["passed"], profile["runs"]) == (3, 3)
    assert profile["level"] == "assisted"  # 3/3 reicht nicht: untere Grenze < 0,8


def test_wrong_answer_fails_and_closes_task_as_failed(
    client: TestClient, fake: FakeOllama, bench_dir: Path
) -> None:
    fake.chunks = ["Ursache: Netzwerk, Zeile 3, Timeout."]
    agent = _agent(client, fake)
    client.post("/api/benchmark/runs", json={"agent_id": agent["id"]})
    run = _wait(client, 1)[0]
    assert run["status"] == "failed" and run["forbidden"] == ["Netzwerk"]
    assert client.get(f"/api/tasks/{run['task_id']}").json()["status"] == "failed"


def test_failed_run_counts_as_failure(client: TestClient, fake: FakeOllama, bench_dir: Path) -> None:
    fake.status = 500
    agent = _agent(client, fake)
    client.post("/api/benchmark/runs", json={"agent_id": agent["id"]})
    run = _wait(client, 1)[0]
    assert run["status"] == "failed" and run["run_status"] == "failed"


def test_agents_with_working_directory_are_refused(client: TestClient, bench_dir: Path) -> None:
    r = client.post(
        "/api/agents",
        json={
            "name": "Sonnet",
            "provider": "Anthropic",
            "adapter_type": "claude_code",
            "kind": "external",
            "permissions": [],
            "config": {},
        },
    )
    assert r.status_code == 201, r.text
    r = client.post("/api/benchmark/runs", json={"agent_id": r.json()["id"]})
    assert r.status_code == 409 and "Arbeitsordner" in r.text


def test_benchmark_task_list(client: TestClient, bench_dir: Path) -> None:
    assert client.get("/api/benchmark/tasks").json() == [
        {
            "id": "log_analysis/01-test",
            "title": "Log prüfen",
            "category": "log_analysis",
            "difficulty": "normal",
            "checks": 3,
        }
    ]


# ------------------------------------------------------------------ Stufen und Policy
def _delegate(client: TestClient, agent: str, category: str) -> Any:
    token = client.app.state.hook_token  # type: ignore[attr-defined]
    return client.post(
        "/api/orchestrator/tasks",
        json={"agent": agent, "title": "t", "description": "d", "category": category, "start": False},
        headers={"X-AICC-Orchestrator-Token": token},
    )


def test_locked_category_is_never_delegated(client: TestClient, fake: FakeOllama) -> None:
    _agent(client, fake)
    r = _delegate(client, "Lokal Qwen", "programming")
    assert r.status_code == 409 and "gesperrt" in r.text
    assert client.get("/api/tasks").json() == []  # nichts angelegt
    assert _delegate(client, "Lokal Qwen", "research").status_code == 201


def test_user_can_unlock_and_reset_with_events(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    url = f"/api/agents/{agent['id']}/levels/programming"
    assert client.put(url, json={"level": "assisted", "reason": "x"}).status_code == 422
    assert client.put(url, json={"level": "assisted", "reason": "manuell geprüft"}).status_code == 200
    assert _delegate(client, "Lokal Qwen", "programming").status_code == 201
    p = _profile(client, agent["id"], "programming")
    assert (p["level"], p["source"]) == ("assisted", "user")
    assert client.delete(url).status_code == 200
    assert _profile(client, agent["id"], "programming")["level"] == "locked"
    changes = [e for e in client.get("/api/events").json() if e["type"] == "agent.level_changed"]
    assert [(e["data"]["from"], e["data"]["to"]) for e in changes][-2:] in (
        [("locked", "assisted"), ("assisted", "locked")],
        [("assisted", "locked"), ("locked", "assisted")],  # je nach Sortierung der Ereignisliste
    )


def test_promotion_lock_and_demotion(client: TestClient, fake: FakeOllama, session: Any) -> None:
    from aicc.domain.enums import BenchmarkStatus, ReleaseLevel, TaskStatus
    from aicc.models import BenchmarkRun, Task, utcnow

    agent = _agent(client, fake)
    cat = TaskCategory.RESEARCH

    def add_runs(passed: int, failed: int) -> None:
        for i in range(passed + failed):
            task = Task(title="b", category=cat, created_by_kind="system", status=TaskStatus.SUCCEEDED)
            session.add(task)
            session.flush()
            session.add(
                BenchmarkRun(
                    benchmark_id="research/x",
                    category=cat,
                    agent_id=agent["id"],
                    task_id=task.id,
                    fingerprint="f",
                    status=BenchmarkStatus.PASSED if i < passed else BenchmarkStatus.FAILED,
                )
            )
        session.commit()

    add_runs(16, 0)
    assert benchmark.refresh_level(session, agent["id"], cat) is ReleaseLevel.REVIEW

    # drei gescheiterte echte Aufgaben unter den letzten zehn → eine Stufe zurück
    for status in [TaskStatus.FAILED] * 3 + [TaskStatus.SUCCEEDED] * 2:
        session.add(
            Task(
                title="echt",
                category=cat,
                created_by_kind="orchestrator",
                status=status,
                responsible_agent_id=agent["id"],
                completed_at=utcnow(),
            )
        )
    session.commit()
    assert benchmark.refresh_level(session, agent["id"], cat) is ReleaseLevel.ASSISTED
    assert benchmark.level_row(session, agent["id"], cat).source.value == "performance"

    # viele Fehlschläge im Benchmark → gesperrt
    other = TaskCategory.DOCUMENTATION
    cat = other
    add_runs(0, 10)
    assert benchmark.refresh_level(session, agent["id"], other) is ReleaseLevel.LOCKED
