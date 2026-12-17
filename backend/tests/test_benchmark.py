"""Benchmark: Aufgaben, Auswertung gegen den Schlüssel, Warteschlange, Freigabestufen und Delegations-Policy.

Die Läufe gehen an den Ollama-Test-Server aus test_ollama.py (erzeugt keine echten Modellantworten).
"""

from __future__ import annotations

import json
import shutil
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aicc.domain.enums import TaskCategory
from aicc.services import benchmark
from aicc.services.benchmark_code import grade_code
from tests.conftest import grant
from tests.test_claude_code_adapter import COMMAND as FAKE_CLAUDE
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
        if t.code is not None:
            continue  # eigener Test unten
        reference = (REPO_BENCHMARKS / t.id / "reference.md").read_text(encoding="utf-8")
        assert benchmark.grade(reference, t.expect, t.forbid)["passed"], t.id
        assert not benchmark.grade("Ich weiß es nicht.", t.expect, t.forbid)["passed"], t.id
        assert reference.strip() not in t.prompt  # die Musterantwort geht nie an den Agenten


def _code_answer(code: str) -> str:
    return f"Hier ist die Lösung:\n\n```python\n{code}```\n"


def test_repository_code_benchmarks_reference_passes_and_fixture_fails(tmp_path: Path) -> None:
    """Musterlösung besteht (als Antwort und im Arbeitsordner); der Ausgangszustand scheitert."""
    code_tasks = [t for t in benchmark.load_all(REPO_BENCHMARKS) if t.code is not None]
    assert {t.category for t in code_tasks} >= {
        TaskCategory.PROGRAMMING,
        TaskCategory.DEBUGGING,
        TaskCategory.TESTING,
    }
    for t in code_tasks:
        assert t.code is not None
        target = t.code["target"]
        reference = (t.folder / "reference" / target).read_text(encoding="utf-8")
        assert reference.strip() not in t.prompt_for(with_folder=False), t.id
        assert grade_code(t.code, t.folder, _code_answer(reference), None)["passed"], t.id
        assert not grade_code(t.code, t.folder, "Ich weiß es nicht.", None)["passed"], t.id

        work = tmp_path / t.id.replace("/", "__")
        shutil.copytree(t.folder / "fixture", work)
        if (work / target).is_file():
            assert not grade_code(t.code, t.folder, None, work)["passed"], t.id  # Ausgangszustand
        shutil.copytree(t.folder / "reference", work, dirs_exist_ok=True)
        assert grade_code(t.code, t.folder, None, work)["passed"], t.id


@pytest.fixture
def code_bench(tmp_path: Path) -> Path:
    """Kleine Code-Aufgabe mit verstecktem und geschütztem sichtbarem Test."""
    d = tmp_path / "code" / "programming" / "01-add"
    (d / "fixture" / "tests").mkdir(parents=True)
    (d / "hidden_tests").mkdir()
    (d / "prompt.md").write_text("Implementiere add(a, b) in calc.py.", encoding="utf-8")
    (d / "fixture" / "calc.py").write_text(
        "def add(a, b):\n    raise NotImplementedError\n", encoding="utf-8"
    )
    (d / "fixture" / "tests" / "test_visible.py").write_text(
        "from calc import add\n\n\ndef test_visible():\n    assert add(1, 1) == 2\n", encoding="utf-8"
    )
    (d / "hidden_tests" / "test_hidden.py").write_text(
        "from calc import add\n\n\ndef test_hidden():\n    assert add(-2, 5) == 3\n", encoding="utf-8"
    )
    (d / "task.json").write_text(
        json.dumps(
            {
                "title": "Addition",
                "kind": "code",
                "target": "calc.py",
                "check": "tests",
                "protected": ["tests/test_visible.py"],
            }
        ),
        encoding="utf-8",
    )
    return tmp_path / "code"


def test_code_grading_detects_wrong_code_and_protected_changes(code_bench: Path, tmp_path: Path) -> None:
    t = benchmark.load_all(code_bench)[0]
    assert t.code is not None
    wrong = grade_code(t.code, t.folder, _code_answer("def add(a, b):\n    return abs(a) + b\n"), None)
    assert not wrong["passed"] and wrong["tests_failed"] == 1 and wrong["tests_passed"] == 1

    work = tmp_path / "work"
    shutil.copytree(t.folder / "fixture", work)
    (work / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    assert grade_code(t.code, t.folder, None, work)["passed"]
    (work / "tests" / "test_visible.py").write_text("def test_visible():\n    pass\n", encoding="utf-8")
    cheated = grade_code(t.code, t.folder, None, work)
    assert not cheated["passed"] and cheated["violations"] == ["tests/test_visible.py"]


def test_mutant_grading_requires_every_mutant_to_be_caught(tmp_path: Path) -> None:
    d = tmp_path / "testing" / "01-even"
    (d / "fixture").mkdir(parents=True)
    (d / "mutants").mkdir()
    (d / "prompt.md").write_text("Schreibe Tests für is_even.", encoding="utf-8")
    (d / "fixture" / "num.py").write_text("def is_even(n):\n    return n % 2 == 0\n", encoding="utf-8")
    (d / "mutants" / "01.py").write_text("def is_even(n):\n    return n % 2 == 1\n", encoding="utf-8")
    (d / "mutants" / "02.py").write_text("def is_even(n):\n    return n == 0\n", encoding="utf-8")
    spec = {"kind": "code", "target": "tests/test_num.py", "check": "mutants", "module": "num.py"}
    (d / "task.json").write_text(json.dumps(spec), encoding="utf-8")
    t = benchmark.load_all(tmp_path)[0]
    assert t.code is not None
    weak = "from num import is_even\n\n\ndef test_zero():\n    assert is_even(0)\n"
    result = grade_code(t.code, t.folder, _code_answer(weak), None)
    assert not result["passed"] and result["survived"] == ["02"]
    strong = weak + "\n\ndef test_four():\n    assert is_even(4) and not is_even(3)\n"
    assert grade_code(t.code, t.folder, _code_answer(strong), None)["passed"]
    broken = "def test_x():\n    assert False\n"
    assert "korrekten Code" in grade_code(t.code, t.folder, _code_answer(broken), None)["error"]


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


def test_code_benchmark_with_text_agent_is_graded_by_tests(
    client: TestClient, fake: FakeOllama, code_bench: Path
) -> None:
    client.app.state.settings.benchmarks_dir = str(code_bench)  # type: ignore[attr-defined]
    fake.chunks = [
        "<think>```python\nkaputt\n```</think>",
        _code_answer("def add(a, b):\n    return a + b\n"),
    ]
    agent = _agent(client, fake)
    client.post("/api/benchmark/runs", json={"agent_id": agent["id"]})
    run = _wait(client, 1)[0]
    assert run["status"] == "passed", run
    sent = json.dumps(fake.requests)
    assert (
        "raise NotImplementedError" in sent and "test_hidden" not in sent
    )  # Ausgangsdatei ja, versteckter Test nie


def test_folder_agents_get_a_reset_work_folder(client: TestClient, code_bench: Path, tmp_path: Path) -> None:
    settings = client.app.state.settings  # type: ignore[attr-defined]
    settings.benchmarks_dir = str(code_bench)
    settings.benchmark_work_dir = str(tmp_path / "work")
    r = client.post(
        "/api/agents",
        json={
            "name": "Sonnet",
            "provider": "Anthropic",
            "adapter_type": "claude_code",
            "kind": "external",
            "permissions": [],
            "config": {"command": FAKE_CLAUDE},  # Nachbildung, nie die echte CLI
        },
    )
    assert r.status_code == 201, r.text
    leftover = tmp_path / "work" / "programming__01-add" / "alt.txt"
    leftover.parent.mkdir(parents=True)
    leftover.write_text("vom letzten Lauf", encoding="utf-8")
    r = client.post("/api/benchmark/runs", json={"agent_id": r.json()["id"]})
    assert r.status_code == 202, r.text
    run = _wait(client, 1)[0]
    task = client.get(f"/api/tasks/{run['task_id']}").json()
    project = client.get(f"/api/projects/{task['project_id']}").json()
    assert project["name"] == "Benchmark programming/01-add"
    assert "Arbeitsordner" in task["description"] and "NotImplementedError" not in task["description"]
    work = Path(project["path"])
    assert not leftover.exists() and (work / "tests" / "test_visible.py").is_file()
    assert not (work / "hidden_tests").exists()
    assert run["status"] == "failed"  # die Nachbildung ändert nichts – calc.py bleibt unfertig
    # ADR 0029: Benchmark-Projekte sind archiviert; nur der Benchmark selbst darf darin laufen
    assert project["status"] == "archived"
    assert len(client.get(f"/api/tasks/{task['id']}/runs").json()) >= 1
    r = client.post("/api/tasks", json={"title": "x", "category": "programming", "project_id": project["id"]})
    assert r.status_code == 409
    assert project["id"] not in [p["id"] for p in client.get("/api/projects?status=active").json()]


def test_benchmark_task_list(client: TestClient, bench_dir: Path) -> None:
    assert client.get("/api/benchmark/tasks").json() == [
        {
            "id": "log_analysis/01-test",
            "title": "Log prüfen",
            "category": "log_analysis",
            "difficulty": "normal",
            "checks": 3,
            "kind": "text",
        }
    ]


# ------------------------------------------------------------------ Stufen und Policy
_RISK = {"risk_level": "low", "complexity": "normal"}  # Pflichtangaben seit ADR 0031


def _delegate(client: TestClient, agent: str, category: str, **extra: Any) -> Any:
    token = client.app.state.hook_token  # type: ignore[attr-defined]
    return client.post(
        "/api/orchestrator/tasks",
        json={
            "agent": agent,
            "title": "t",
            "description": "d",
            "category": category,
            "start": False,
            **_RISK,
            **extra,
        },
        headers={"X-AICC-Orchestrator-Token": token},
    )


def test_locked_category_is_never_delegated(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    r = _delegate(client, "Lokal Qwen", "programming")
    assert r.status_code == 409 and "gesperrt" in r.text
    assert client.get("/api/tasks").json() == []  # nichts angelegt
    # research ist nicht gesperrt (assisted): complex erst ab review,
    # simple/normal schon mit assisted (ADR 0031)
    r = _delegate(client, "Lokal Qwen", "research", complexity="complex")
    assert r.status_code == 409 and "gesperrt" not in r.text and "mindestens review" in r.text
    assert len(client.get("/api/tasks").json()) == 0  # abgelehnt, nichts angelegt
    for complexity in ("simple", "normal"):
        assert _delegate(client, "Lokal Qwen", "research", complexity=complexity).status_code == 201
    grant(client, agent, "research")
    assert _delegate(client, "Lokal Qwen", "research", complexity="complex").status_code == 201


def test_user_can_unlock_and_reset_with_events(client: TestClient, fake: FakeOllama) -> None:
    agent = _agent(client, fake)
    url = f"/api/agents/{agent['id']}/levels/programming"
    assert client.put(url, json={"level": "assisted", "reason": "x"}).status_code == 422
    assert client.put(url, json={"level": "assisted", "reason": "manuell geprüft"}).status_code == 200
    p = _profile(client, agent["id"], "programming")
    assert (p["level"], p["source"]) == ("assisted", "user")
    r = _delegate(
        client, "Lokal Qwen", "programming", complexity="complex"
    )  # entsperrt, „complex“ erst ab review
    assert r.status_code == 409 and "gesperrt" not in r.text and "mindestens review" in r.text
    assert client.put(url, json={"level": "review", "reason": "manuell geprüft"}).status_code == 200
    assert _delegate(client, "Lokal Qwen", "programming", complexity="complex").status_code == 201
    assert client.delete(url).status_code == 200
    assert _profile(client, agent["id"], "programming")["level"] == "locked"
    changes = [e for e in client.get("/api/events").json() if e["type"] == "agent.level_changed"]
    assert sorted((e["data"]["from"], e["data"]["to"]) for e in changes) == sorted(
        [("locked", "assisted"), ("assisted", "review"), ("review", "locked")]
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


def test_correction_rate_counts_rejected_reviews_of_real_tasks(
    client: TestClient, fake: FakeOllama, session: Any
) -> None:
    from aicc.domain.enums import TaskStatus
    from aicc.models import Task, utcnow
    from aicc.services import orchestrator

    agent = _agent(client, fake)

    def finished_task(rejections: int) -> None:
        task = Task(
            title="echt",
            category=TaskCategory.RESEARCH,
            created_by_kind="orchestrator",
            status=TaskStatus.IN_REVIEW,
            responsible_agent_id=agent["id"],
        )
        session.add(task)
        session.commit()
        for _ in range(rejections):
            orchestrator.review(session, task_id=task.id, accepted=False, notes="Quelle fehlt")
            task.status = TaskStatus.IN_REVIEW  # Nacharbeit erledigt, erneut zur Prüfung
            session.commit()
        orchestrator.review(session, task_id=task.id, accepted=True, notes="passt")
        task.status, task.completed_at = TaskStatus.SUCCEEDED, utcnow()
        session.commit()

    finished_task(0)
    finished_task(2)
    finished_task(0)
    research = _profile(client, agent["id"], "research")
    assert (research["corrected"], research["finished"]) == (1, 3)
    assert _profile(client, agent["id"], "documentation")["finished"] == 0


def test_task_list_hides_benchmark_tasks(client: TestClient, fake: FakeOllama, bench_dir: Path) -> None:
    fake.chunks = ["Netzwerk"]
    agent = _agent(client, fake)
    client.post("/api/benchmark/runs", json={"agent_id": agent["id"]})
    run = _wait(client, 1)[0]
    assert run["status"] == "failed"  # zählt im Dashboard nicht als Problem
    assert run["task_id"] not in {t["id"] for t in client.get("/api/tasks").json()}
    assert run["task_id"] in {t["id"] for t in client.get("/api/tasks?include_benchmark=true").json()}


# ------------------------------------------------------------------ FAILED → CANCELLED (ADR 0027)
def test_failed_benchmark_task_cannot_be_cancelled(
    client: TestClient, fake: FakeOllama, session: Any
) -> None:
    from aicc.domain.enums import BenchmarkStatus, TaskStatus
    from aicc.models import BenchmarkRun, Task, utcnow

    agent = _agent(client, fake)
    task = Task(
        title="b",
        category=TaskCategory.RESEARCH,
        created_by_kind="system",
        status=TaskStatus.FAILED,
        completed_at=utcnow(),
    )
    session.add(task)
    session.flush()
    session.add(
        BenchmarkRun(
            benchmark_id="research/x",
            category=TaskCategory.RESEARCH,
            agent_id=agent["id"],
            task_id=task.id,
            fingerprint="f",
            status=BenchmarkStatus.FAILED,
        )
    )
    session.commit()
    before = client.get("/api/events", params={"task_id": task.id}).json()
    r = client.post(
        f"/api/tasks/{task.id}/transition",
        json={"to": "cancelled", "reason": "Benchmark verwerfen", "expected_version": task.version},
    )
    assert r.status_code == 409, r.text
    assert "Benchmark" in r.json()["detail"]
    session.refresh(task)
    assert task.status is TaskStatus.FAILED
    assert client.get("/api/events", params={"task_id": task.id}).json() == before
    # Ohne Begründung zuerst der Benchmark-Schutz, nicht die Begründungsprüfung.
    r = client.post(
        f"/api/tasks/{task.id}/transition", json={"to": "cancelled", "expected_version": task.version}
    )
    assert r.status_code == 409


def test_cancelled_failures_still_demote_and_count(
    client: TestClient, fake: FakeOllama, session: Any
) -> None:
    from aicc.domain.enums import BenchmarkStatus, ReleaseLevel, TaskStatus
    from aicc.models import BenchmarkRun, Task, utcnow

    agent = _agent(client, fake)
    cat = TaskCategory.RESEARCH
    for _ in range(16):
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
                status=BenchmarkStatus.PASSED,
            )
        )
    session.commit()
    assert benchmark.refresh_level(session, agent["id"], cat) is ReleaseLevel.REVIEW

    def real(status: TaskStatus) -> Task:
        t = Task(
            title="echt",
            category=cat,
            created_by_kind="orchestrator",
            status=status,
            responsible_agent_id=agent["id"],
            completed_at=utcnow(),
        )
        session.add(t)
        session.commit()
        return t

    failed = [real(TaskStatus.FAILED) for _ in range(3)]
    real(TaskStatus.SUCCEEDED)
    # Nie gescheitert, nur abgebrochen: zählt weiterhin nicht zur Bewertung.
    never_failed = Task(
        title="echt", category=cat, created_by_kind="orchestrator", responsible_agent_id=agent["id"]
    )
    session.add(never_failed)
    session.commit()
    r = client.post(
        f"/api/tasks/{never_failed.id}/transition",
        json={"to": "cancelled", "reason": "nicht mehr nötig", "expected_version": never_failed.version},
    )
    assert r.status_code == 200, r.text

    for t in failed:
        r = client.post(
            f"/api/tasks/{t.id}/transition",
            json={"to": "cancelled", "reason": "Aufgabe hinfällig", "expected_version": t.version},
        )
        assert r.status_code == 200, r.text
    session.expire_all()
    assert {t.status for t in failed} == {TaskStatus.CANCELLED}

    p = _profile(client, agent["id"], "research")
    assert (p["real_failed"], p["real_finished"]) == (3, 4)
    assert p["finished"] == 4  # Basis der Korrekturquote enthält die abgebrochenen Fehlschläge
    assert benchmark.refresh_level(session, agent["id"], cat) is ReleaseLevel.ASSISTED


def test_load_all_ignores_generated_caches(tmp_path: Path) -> None:
    """`__pycache__`/`.pyc` (z. B. von Testläufen im Ordner) dürfen weder Fehler noch den Digest ändern."""
    src = Path(__file__).resolve().parents[2] / "benchmarks"
    root = tmp_path / "benchmarks"
    shutil.copytree(src, root, ignore=shutil.ignore_patterns("__pycache__"))
    before = {t.id: t.fingerprint for t in benchmark.load_all(root)}
    for hidden in root.glob("*/*/hidden_tests"):
        cache = hidden / "__pycache__"
        cache.mkdir()
        (cache / "x.cpython-312.pyc").write_bytes(b"\xcb\r\r\n\x03\x00\xff")
    for fixture in root.glob("*/*/fixture"):
        (fixture / "stray.pyc").write_bytes(b"\xcb\xff")
    assert {t.id: t.fingerprint for t in benchmark.load_all(root)} == before
