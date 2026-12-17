"""R7 / ADR 0028: Fehlerklassen, Versuchslimits, automatische Wiederholung und Review-Limit.

Direkt ausgeführte Läufe nutzen den Ollama-Adapter gegen den Test-Server aus test_ollama; das Ergebnis
eines Laufs wird je Test über `OllamaAdapter.execute` vorgegeben (NUR FÜR TESTS, keine Modellantworten).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from aicc.adapters.base import DirectOutcome
from aicc.adapters.ollama import OllamaAdapter
from aicc.domain.enums import (
    ActorKind,
    BenchmarkStatus,
    FailureKind,
    ReleaseLevel,
    RunStatus,
    TaskCategory,
    TaskStatus,
)
from aicc.models import BenchmarkRun, Event, Run, Task
from aicc.runner.manager import RunManager, classify
from aicc.runner.process import ProcessOutcome
from aicc.services import attempts, benchmark, events, orchestrator, release, tasks
from tests.test_ollama import FakeOllama, _agent, _task
from tests.test_ollama import fake as fake  # Fixture

TIMEOUT = DirectOutcome(ok=False, text="", duration_ms=5, timed_out=True, error="Zeitlimit überschritten")
FAIL = DirectOutcome(ok=False, text="", duration_ms=5, error="Modell meldet Fehler")
NOT_STARTED = DirectOutcome(ok=False, text="", duration_ms=5, started=False, error="nicht erreichbar")
OK = DirectOutcome(ok=True, text="Fertig.", duration_ms=5)


def _script(monkeypatch: pytest.MonkeyPatch, outcomes: list[Any]) -> list[int]:
    """Gibt die Ergebnisse der Läufe der Reihe nach vor; eine Ausnahme wird geworfen. Liefert Aufrufzähler."""
    calls: list[int] = []

    def execute(self: OllamaAdapter, request: Any, *, on_line: Callable[[str], None], cancel: Any) -> Any:
        calls.append(1)
        item = outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        if callable(item):
            return item()
        return item

    monkeypatch.setattr(OllamaAdapter, "execute", execute)
    return calls


def _runner(client: TestClient) -> RunManager:
    return client.app.state.runner  # type: ignore[attr-defined,no-any-return]


def _start(client: TestClient, task_id: str) -> Any:
    return client.post(f"/api/tasks/{task_id}/runs")


def _settle(client: TestClient) -> None:
    """Wartet, bis alle Läufe samt automatischer Wiederholungen beendet sind."""
    assert _runner(client).wait_idle(20)


def _runs(session: Session, task_id: str) -> list[Run]:
    session.expire_all()
    return list(session.scalars(select(Run).where(Run.task_id == task_id).order_by(Run.created_at)))


def _events(session: Session, task_id: str, type_: str) -> list[Event]:
    return list(session.scalars(select(Event).where(Event.task_id == task_id, Event.type == type_)))


def _status(session: Session, task_id: str) -> TaskStatus:
    session.expire_all()
    task = session.get(Task, task_id)
    assert task is not None
    return task.status


def _set_status(
    session: Session, task_id: str, target: TaskStatus, actor: ActorKind = ActorKind.USER
) -> None:
    task = session.get(Task, task_id)
    assert task is not None
    tasks.apply_status(session, task, target, "Test", actor)
    session.commit()


# ------------------------------------------------------------------ Einordnung (getrennt vom Wiederholen)
def _outcome(**kw: Any) -> ProcessOutcome:
    base: dict[str, Any] = {
        "exit_code": 0,
        "timed_out": False,
        "cancelled": False,
        "duration_ms": 1,
        "line_count": 0,
        "tail": "",
    }
    return ProcessOutcome(**{**base, **kw})


@pytest.mark.parametrize(
    ("kw", "user_cancelled", "closing", "expected"),
    [
        ({}, False, False, (RunStatus.SUCCEEDED, None)),
        ({}, False, True, (RunStatus.SUCCEEDED, None)),  # Erfolg bleibt Erfolg, auch beim Herunterfahren
        ({"cancelled": True}, True, False, (RunStatus.CANCELLED, FailureKind.CANCELLED)),
        ({"cancelled": True}, True, True, (RunStatus.CANCELLED, FailureKind.CANCELLED)),
        ({"cancelled": True}, False, True, (RunStatus.INTERRUPTED, FailureKind.INTERRUPTED)),
        ({"cancelled": True}, False, False, (RunStatus.CANCELLED, FailureKind.CANCELLED)),
        ({"timed_out": True, "exit_code": None}, False, False, (RunStatus.TIMED_OUT, FailureKind.TIMED_OUT)),
        (
            {"internal": True, "exit_code": 0, "error": "x"},
            False,
            False,
            (RunStatus.FAILED, "internal_error"),
        ),
        ({"exit_code": None, "error": "fehlt"}, False, False, (RunStatus.FAILED, FailureKind.SPAWN_FAILED)),
        ({"exit_code": 2}, False, False, (RunStatus.FAILED, FailureKind.EXIT_NONZERO)),
        ({"exit_code": 1, "started": True, "error": "x"}, False, False, (RunStatus.FAILED, "exit_nonzero")),
        (
            {"exit_code": 0, "pid": 7, "error": "x"},
            False,
            False,
            (RunStatus.FAILED, FailureKind.EXIT_NONZERO),
        ),
    ],
)
def test_classify(kw: dict[str, Any], user_cancelled: bool, closing: bool, expected: tuple[Any, Any]) -> None:
    assert classify(_outcome(**kw), user_cancelled=user_cancelled, closing=closing) == expected


# ------------------------------------------------------------------ automatische Wiederholung
def test_timeout_retried_until_limit_then_failed(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _script(monkeypatch, [TIMEOUT, TIMEOUT, TIMEOUT, OK])
    task = _task(client, _agent(client, fake))
    assert _start(client, task["id"]).status_code == 202
    _settle(client)

    runs = _runs(session, task["id"])
    assert len(calls) == 3  # genau drei Versuche, kein vierter
    assert [r.status for r in runs] == [RunStatus.TIMED_OUT] * 3
    assert {r.failure_kind for r in runs} == {FailureKind.TIMED_OUT}
    assert {r.agent_id for r in runs} == {runs[0].agent_id}  # gleicher Agent, kein stiller Wechsel
    assert [r.started_by_kind for r in runs[1:]] == [ActorKind.SYSTEM] * 2
    retries = _events(session, task["id"], "run.retry")
    assert [e.data["retry_of"] for e in retries] == [runs[0].id, runs[1].id]
    assert [e.data["attempt"] for e in retries] == [2, 3]
    assert _status(session, task["id"]) is TaskStatus.FAILED
    task_row = session.get(Task, task["id"])
    assert task_row is not None and task_row.attempts == 3
    assert "Versuchslimit 3/3" in (task_row.status_reason or "")

    # Oberfläche: Versuche und Fehlerart kommen über die API (neueste zuerst).
    api_runs = client.get(f"/api/tasks/{task['id']}/runs").json()
    assert [r["id"] for r in api_runs] == [r.id for r in reversed(runs)]
    assert [(r["attempt"], r["retry_of"]) for r in api_runs] == [
        (3, runs[1].id),
        (2, runs[0].id),
        (None, None),
    ]
    assert {r["failure_kind"] for r in api_runs} == {"timed_out"}
    detail = client.get(f"/api/tasks/{task['id']}").json()
    assert (detail["attempts"], detail["round_attempts"], detail["max_run_attempts"]) == (3, 3, 3)

    # Erst nach Neuplanung (Rücksetzpunkt failed → planned) gibt es eine neue Runde.
    _set_status(session, task["id"], TaskStatus.PLANNED)
    assert attempts.round_attempts(session, task["id"]) == 0
    _set_status(session, task["id"], TaskStatus.ASSIGNED)
    assert _start(client, task["id"]).status_code == 202
    _settle(client)
    assert _status(session, task["id"]) is TaskStatus.IN_REVIEW
    assert len(_runs(session, task["id"])) == 4  # Historie bleibt erhalten


def test_timeout_retry_then_success(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _script(monkeypatch, [TIMEOUT, OK])
    task = _task(client, _agent(client, fake))
    _start(client, task["id"])
    _settle(client)
    runs = _runs(session, task["id"])
    assert [r.status for r in runs] == [RunStatus.TIMED_OUT, RunStatus.SUCCEEDED]
    assert runs[1].failure_kind is None  # Erfolg hat keine Fehlerart
    assert _status(session, task["id"]) is TaskStatus.IN_REVIEW


@pytest.mark.parametrize(
    ("outcome", "kind"),
    [
        (FAIL, FailureKind.EXIT_NONZERO),
        (NOT_STARTED, FailureKind.SPAWN_FAILED),
        (RuntimeError("kaputt"), FailureKind.INTERNAL_ERROR),
    ],
)
def test_other_failures_are_not_retried(
    client: TestClient,
    fake: FakeOllama,
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
    outcome: Any,
    kind: FailureKind,
) -> None:
    calls = _script(monkeypatch, [outcome, OK])
    task = _task(client, _agent(client, fake))
    _start(client, task["id"])
    _settle(client)
    runs = _runs(session, task["id"])
    assert len(calls) == 1 and len(runs) == 1
    assert runs[0].failure_kind == kind
    assert _status(session, task["id"]) is TaskStatus.BLOCKED
    assert _events(session, task["id"], "run.retry") == []


def test_benchmark_task_is_not_retried(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _script(monkeypatch, [TIMEOUT, OK])
    agent = _agent(client, fake)
    task = _task(client, agent)
    session.add(
        BenchmarkRun(
            benchmark_id="research/x",
            category=TaskCategory.RESEARCH,
            agent_id=agent["id"],
            task_id=task["id"],
            fingerprint="f",
            status=BenchmarkStatus.PENDING,
        )
    )
    session.commit()
    _start(client, task["id"])
    _settle(client)
    assert len(calls) == 1
    assert _events(session, task["id"], "run.retry") == []
    # Die Benchmark-Auswertung entscheidet selbst über den Ausgang (bestehender Pfad: FAILED).
    assert _status(session, task["id"]) is TaskStatus.FAILED


def test_failed_retry_start_keeps_task_blocked(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    def timeout_and_disable_agent() -> DirectOutcome:
        # Ab jetzt meldet die Vorprüfung ein Problem: die Wiederholung darf nicht starten.
        monkeypatch.setattr(RunManager, "_agent_problems", staticmethod(lambda _a: ["Agent pausiert (Test)"]))
        return TIMEOUT

    calls = _script(monkeypatch, [timeout_and_disable_agent, OK])
    task = _task(client, _agent(client, fake))
    _start(client, task["id"])
    _settle(client)
    assert len(calls) == 1
    assert _status(session, task["id"]) is TaskStatus.BLOCKED
    skipped = _events(session, task["id"], "run.retry_skipped")
    assert len(skipped) == 1
    assert "Agent pausiert (Test)" in skipped[0].data["details"]
    (api_run,) = client.get(f"/api/tasks/{task['id']}/runs").json()
    assert api_run["retry_skipped_reason"] == skipped[0].data["reason"] != ""


def test_retry_keeps_null_complexity_rule(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Wiederholung prüft wie jeder Start: ohne gespeicherte Komplexität ist „review“ nötig (ADR 0031)."""

    def timeout_and_demote() -> DirectOutcome:
        # Stufe sinkt während des Laufs (z. B. Abstufung über die Korrekturquote, ADR 0020).
        monkeypatch.setattr(release, "level_of", lambda *_: ReleaseLevel.ASSISTED)
        return TIMEOUT

    calls = _script(monkeypatch, [timeout_and_demote, OK])
    task = _task(client, _agent(client, fake))
    _start(client, task["id"])
    _settle(client)
    assert len(calls) == 1
    assert len(_runs(session, task["id"])) == 1
    assert _status(session, task["id"]) is TaskStatus.BLOCKED
    skipped = _events(session, task["id"], "run.retry_skipped")
    assert len(skipped) == 1
    assert "Komplexität complex" in str(skipped[0].data), skipped[0].data


def test_retry_keeps_stored_complexity(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gespeicherte Komplexität bleibt über die Wiederholung erhalten; „simple“ reicht mit „assisted“."""
    calls = _script(monkeypatch, [TIMEOUT, OK])
    agent = _agent(client, fake)
    t = client.post(
        "/api/tasks", json={"title": "t", "description": "d", "category": "research", "complexity": "simple"}
    ).json()
    r = client.post(f"/api/tasks/{t['id']}/assignments", json={"agent_id": agent["id"], "reason": "test"})
    assert r.status_code == 201, r.text  # Startwert assisted genügt für simple
    _start(client, t["id"])
    _settle(client)
    assert len(calls) == 2
    assert len(_runs(session, t["id"])) == 2
    task = session.get(Task, t["id"])
    assert task is not None and task.complexity == "simple"


def test_no_retry_while_shutting_down(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    def timeout_during_shutdown() -> DirectOutcome:
        _runner(client)._closing = True
        return TIMEOUT

    calls = _script(monkeypatch, [timeout_during_shutdown, OK])
    task = _task(client, _agent(client, fake))
    _start(client, task["id"])
    _settle(client)
    _runner(client)._closing = False
    assert len(calls) == 1
    assert _status(session, task["id"]) is TaskStatus.BLOCKED


# ------------------------------------------------------------------ Versuchslimit bei manuellen Starts
def test_manual_rounds_limit_and_conflict(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Startfehler zählen als Versuch, sind aber kein Agentenfehler: Aufgabe bleibt blockiert.
    _script(monkeypatch, [NOT_STARTED, NOT_STARTED, NOT_STARTED, OK])
    task = _task(client, _agent(client, fake))
    for _ in range(3):
        if _status(session, task["id"]) is TaskStatus.BLOCKED:
            _set_status(session, task["id"], TaskStatus.IN_PROGRESS)
        assert _start(client, task["id"]).status_code == 202
        _settle(client)
        assert _status(session, task["id"]) is TaskStatus.BLOCKED
    _set_status(session, task["id"], TaskStatus.IN_PROGRESS)
    r = _start(client, task["id"])
    assert r.status_code == 409
    assert "Versuchslimit dieser Arbeitsrunde erreicht (3/3)" in r.text
    assert len(_runs(session, task["id"])) == 3


def test_third_agent_failure_fails_task(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _script(monkeypatch, [FAIL, NOT_STARTED, FAIL])
    task = _task(client, _agent(client, fake))
    for expected in (TaskStatus.BLOCKED, TaskStatus.BLOCKED, TaskStatus.FAILED):
        if _status(session, task["id"]) is TaskStatus.BLOCKED:
            _set_status(session, task["id"], TaskStatus.IN_PROGRESS)
        _start(client, task["id"])
        _settle(client)
        assert _status(session, task["id"]) is expected


def test_review_rejection_starts_new_round(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _script(monkeypatch, [NOT_STARTED, NOT_STARTED, OK, OK])
    task = _task(client, _agent(client, fake))
    for _ in range(2):
        if _status(session, task["id"]) is TaskStatus.BLOCKED:
            _set_status(session, task["id"], TaskStatus.IN_PROGRESS)
        _start(client, task["id"])
        _settle(client)
    _set_status(session, task["id"], TaskStatus.IN_PROGRESS)
    _start(client, task["id"])
    _settle(client)
    assert _status(session, task["id"]) is TaskStatus.IN_REVIEW
    assert attempts.round_attempts(session, task["id"]) == 3
    orchestrator.review(session, task_id=task["id"], accepted=False, notes="bitte nachbessern")
    session.commit()
    assert attempts.round_attempts(session, task["id"]) == 0  # neue Runde
    assert _start(client, task["id"]).status_code == 202
    _settle(client)
    assert _status(session, task["id"]) is TaskStatus.IN_REVIEW


def test_concurrent_starts_create_one_run(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()

    def slow() -> DirectOutcome:
        release.wait(10)
        return OK

    _script(monkeypatch, [slow, OK, OK, OK, OK, OK])
    task = _task(client, _agent(client, fake))
    codes: list[int] = []
    barrier = threading.Barrier(6)

    def go() -> None:
        barrier.wait()
        codes.append(_start(client, task["id"]).status_code)

    threads = [threading.Thread(target=go) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
    release.set()
    _settle(client)
    assert sorted(codes) == [202] + [409] * 5
    assert len(_runs(session, task["id"])) == 1
    task_row = session.get(Task, task["id"])
    assert task_row is not None and task_row.attempts == 1


# ------------------------------------------------------------------ Rundenzählung aus Ereignissen
def test_round_counting_is_idempotent(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _script(monkeypatch, [FAIL])
    task = _task(client, _agent(client, fake))
    _start(client, task["id"])
    _settle(client)
    run = _runs(session, task["id"])[0]
    assert attempts.round_attempts(session, task["id"]) == 1
    # Doppelt aufgezeichnetes run.started zählt den Lauf nicht doppelt.
    events.record(
        session, "run.started", actor_kind=ActorKind.SYSTEM, task_id=task["id"], data={"run_id": run.id}
    )
    session.commit()
    assert attempts.round_attempts(session, task["id"]) == 1
    # Mehrfach ausgelöste Rücksetzereignisse erzeugen keine zusätzlichen Runden: nur das letzte zählt.
    for _ in range(2):
        events.record(
            session,
            "task.status_changed",
            actor_kind=ActorKind.USER,
            task_id=task["id"],
            data={"from": "failed", "to": "planned", "reason": "Test"},
        )
    session.commit()
    assert attempts.round_attempts(session, task["id"]) == 0
    assert attempts.round_start(session, task["id"]) == max(
        e.id for e in _events(session, task["id"], "task.status_changed")
    )


def test_cancelled_and_interrupted_runs_do_not_use_budget(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _script(monkeypatch, [FAIL])
    task = _task(client, _agent(client, fake))
    _start(client, task["id"])
    _settle(client)
    run = _runs(session, task["id"])[0]
    for status in (RunStatus.CANCELLED, RunStatus.INTERRUPTED):
        run.status = status
        session.commit()
        assert attempts.round_attempts(session, task["id"]) == 0


# ------------------------------------------------------------ Abbruch und Unterbrechung über echte Pfade
def _hang(
    monkeypatch: pytest.MonkeyPatch, *, honour_cancel: bool = True
) -> tuple[threading.Event, threading.Event]:
    """Lauf hängt bis zum Abbruch (honour_cancel) oder bis `release` gesetzt ist. Liefert (started, release).

    `started` wird erst im Adapter gesetzt, also nachdem der Runner den Lauf auf RUNNING gesetzt und
    den Versuch gezählt hat.
    """
    started, release = threading.Event(), threading.Event()

    def execute(self: OllamaAdapter, request: Any, *, on_line: Callable[[str], None], cancel: Any) -> Any:
        started.set()
        while not release.is_set() and not (honour_cancel and cancel.is_set()):
            release.wait(0.02)
        return DirectOutcome(ok=False, text="", duration_ms=5, cancelled=True, error="Abgebrochen")

    monkeypatch.setattr(OllamaAdapter, "execute", execute)
    return started, release


def _assert_attempt_kept_without_budget(session: Session, task_id: str) -> None:
    session.expire_all()
    task_row = session.get(Task, task_id)
    assert task_row is not None
    assert task_row.attempts == 1  # Ausführungsversuch bleibt gezählt (ADR 0026)
    assert attempts.round_attempts(session, task_id) == 0  # verbraucht kein Rundenbudget (ADR 0028)
    assert len(_runs(session, task_id)) == 1
    assert not _events(session, task_id, "run.retry")


def test_user_cancel_via_api_keeps_attempt(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    started, _ = _hang(monkeypatch)
    task = _task(client, _agent(client, fake))
    run_id = _start(client, task["id"]).json()["id"]
    assert started.wait(10)
    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 202
    _settle(client)
    run = _runs(session, task["id"])[0]
    assert run.status is RunStatus.CANCELLED
    assert run.failure_kind == FailureKind.CANCELLED
    assert _status(session, task["id"]) is TaskStatus.WAITING
    _assert_attempt_kept_without_budget(session, task["id"])


def test_shutdown_interrupts_run_and_keeps_attempt(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    started, _ = _hang(monkeypatch)
    task = _task(client, _agent(client, fake))
    _start(client, task["id"])
    assert started.wait(10)
    runner = _runner(client)
    try:
        assert runner.shutdown(timeout=10) == []  # regulärer Abbruchweg beim Herunterfahren
    finally:
        runner._closing = False
    run = _runs(session, task["id"])[0]
    assert run.status is RunStatus.INTERRUPTED
    assert run.failure_kind == FailureKind.INTERRUPTED
    assert _status(session, task["id"]) is TaskStatus.BLOCKED
    _assert_attempt_kept_without_budget(session, task["id"])


def test_run_left_running_is_recovered_on_startup_and_keeps_attempt(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Der Lauf reagiert nicht auf den Abbruch: nach Ablauf der Frist bleibt er gespeichert „laufend“,
    # wie nach einem Absturz des Backends. Der nächste Start kennzeichnet ihn über recover_on_startup.
    started, release = _hang(monkeypatch, honour_cancel=False)
    task = _task(client, _agent(client, fake))
    _start(client, task["id"])
    assert started.wait(10)
    runner = _runner(client)
    try:
        assert runner.shutdown(timeout=0.2)  # Frist überschritten
        assert _runs(session, task["id"])[0].status is RunStatus.RUNNING
        assert runner.recover_on_startup(session) == 1  # wie in main.py beim Start
        run = _runs(session, task["id"])[0]
        assert run.status is RunStatus.INTERRUPTED
        assert run.failure_kind == FailureKind.INTERRUPTED
        assert _status(session, task["id"]) is TaskStatus.BLOCKED
        assert len(_events(session, task["id"], "run.interrupted")) == 1
        _assert_attempt_kept_without_budget(session, task["id"])
    finally:
        release.set()  # den liegengebliebenen Test-Thread beenden
        _settle(client)
        runner._closing = False


# ------------------------------------------------------------------ Review-Ablehnungen (getrennt gezählt)
def _to_review(session: Session, task_id: str) -> None:
    task = session.get(Task, task_id)
    assert task is not None
    if task.status is not TaskStatus.IN_PROGRESS:
        tasks.apply_status(session, task, TaskStatus.IN_PROGRESS, "Test", ActorKind.USER)
    tasks.apply_status(session, task, TaskStatus.IN_REVIEW, "Test", ActorKind.SYSTEM)
    session.commit()


def _review_task(client: TestClient, fake: FakeOllama, session: Session) -> str:
    task = _task(client, _agent(client, fake))
    _to_review(session, task["id"])
    return str(task["id"])


def test_third_review_rejection_fails_task(client: TestClient, fake: FakeOllama, session: Session) -> None:
    task_id = _review_task(client, fake, session)
    for n in (1, 2):
        task, _ = orchestrator.review(session, task_id=task_id, accepted=False, notes=f"Mangel {n}")
        session.commit()
        assert task.status is TaskStatus.IN_PROGRESS
        assert attempts.review_rejections(session, task_id) == n
        _to_review(session, task_id)
    task, _ = orchestrator.review(session, task_id=task_id, accepted=False, notes="Mangel 3")
    session.commit()
    assert task.status is TaskStatus.FAILED
    assert "Review-Limit 3/3" in (task.status_reason or "")
    assert task.attempts == 0  # Review-Ablehnungen zählen nicht als Runner-Versuch

    # Neuplanung setzt auch das Review-Limit zurück.
    _set_status(session, task_id, TaskStatus.PLANNED)
    assert attempts.review_rejections(session, task_id) == 0


def test_manual_third_rejection_is_conflict(client: TestClient, fake: FakeOllama, session: Session) -> None:
    task_id = _review_task(client, fake, session)
    for _ in range(2):
        _set_status(session, task_id, TaskStatus.IN_PROGRESS)
        _to_review(session, task_id)
    task = client.get(f"/api/tasks/{task_id}").json()
    r = client.post(
        f"/api/tasks/{task_id}/transition",
        json={"to": "in_progress", "reason": "noch mal", "expected_version": task["version"]},
    )
    assert r.status_code == 409
    assert "Review-Limit erreicht (3/3)" in r.text
    r = client.post(
        f"/api/tasks/{task_id}/transition",
        json={"to": "failed", "reason": "zu viele Nacharbeiten", "expected_version": task["version"]},
    )
    assert r.status_code == 200, r.text


def test_system_transitions_are_not_rejections(
    client: TestClient, fake: FakeOllama, session: Session
) -> None:
    """Teamnachrichten holen eine Aufgabe durch SYSTEM zurück in Bearbeitung – keine Review-Ablehnung."""
    task_id = _review_task(client, fake, session)
    for _ in range(4):
        _set_status(session, task_id, TaskStatus.IN_PROGRESS, ActorKind.SYSTEM)
        _to_review(session, task_id)
    assert attempts.review_rejections(session, task_id) == 0
    task, _ = orchestrator.review(session, task_id=task_id, accepted=False, notes="erste Ablehnung")
    session.commit()
    assert task.status is TaskStatus.IN_PROGRESS


# ------------------------------------------------------------------ Herabstufung: „jemals FAILED“
def test_ever_failed_counts_for_real_tasks_only(
    client: TestClient, fake: FakeOllama, session: Session
) -> None:
    agent = _agent(client, fake)
    cat = TaskCategory.RESEARCH

    def finished(history: list[tuple[str, str]], status: TaskStatus, *, bench: bool = False) -> None:
        t = Task(
            title="echt",
            category=cat,
            created_by_kind="orchestrator",
            status=status,
            responsible_agent_id=agent["id"],
        )
        session.add(t)
        session.flush()
        t.completed_at = t.created_at
        for frm, to in history:
            events.record(
                session,
                "task.status_changed",
                actor_kind=ActorKind.USER,
                task_id=t.id,
                data={"from": frm, "to": to, "reason": "Test"},
            )
        if bench:
            session.add(
                BenchmarkRun(
                    benchmark_id="research/x",
                    category=cat,
                    agent_id=agent["id"],
                    task_id=t.id,
                    fingerprint="f",
                    status=BenchmarkStatus.PASSED,
                )
            )
        session.commit()

    replanned = [("in_progress", "failed"), ("failed", "planned"), ("in_review", "succeeded")]
    finished(replanned, TaskStatus.SUCCEEDED)  # erfolgreich nach Neuplanung: bleibt ein Fehlschlag
    finished([("in_review", "succeeded")], TaskStatus.SUCCEEDED)  # sauberer Erfolg
    finished([*replanned[:2], ("planned", "cancelled")], TaskStatus.CANCELLED)  # abgebrochener Fehlschlag
    finished([("planned", "cancelled")], TaskStatus.CANCELLED)  # nie gescheitert: zählt nicht
    finished(replanned, TaskStatus.SUCCEEDED, bench=True)  # Benchmark: verfälscht die Bewertung nie
    assert benchmark._real_failures(session, agent["id"], cat) == (2, 3)


# ------------------------------------------------------------------ Audit-Befunde P3-1, P3-3, P3-4
def _blocked_task(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch, n: int
) -> str:
    """Aufgabe mit n gescheiterten Startversuchen (nicht gestartet), danach blockiert."""
    _script(monkeypatch, [NOT_STARTED] * n)
    task = _task(client, _agent(client, fake))
    for _ in range(n):
        if _status(session, task["id"]) is TaskStatus.BLOCKED:
            _set_status(session, task["id"], TaskStatus.IN_PROGRESS)
        assert _start(client, task["id"]).status_code == 202
        _settle(client)
    assert _status(session, task["id"]) is TaskStatus.BLOCKED
    return str(task["id"])


def test_limit_message_for_blocked_task_names_the_way_out(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aicc.services.errors import ConflictError

    task_id = _blocked_task(client, fake, session, monkeypatch, 3)
    with pytest.raises(ConflictError) as err:
        _runner(client).start_run(session, task_id, actor=ActorKind.SYSTEM, retry_of="x")
    text = " ".join(err.value.details or [])
    assert "Versuchslimit dieser Arbeitsrunde erreicht (3/3)" in text
    assert "erst auf „fehlgeschlagen“ setzen" in text


def test_retry_start_refused_while_shutting_down(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aicc.services.errors import ConflictError

    task_id = _blocked_task(client, fake, session, monkeypatch, 1)
    runner = _runner(client)
    runner._closing = True
    try:
        with pytest.raises(ConflictError, match="heruntergefahren"):
            runner.start_run(session, task_id, actor=ActorKind.SYSTEM, retry_of="x")
    finally:
        runner._closing = False
    assert len(_runs(session, task_id)) == 1  # kein neuer Lauf
    assert _status(session, task_id) is TaskStatus.BLOCKED
    assert _events(session, task_id, "run.retry") == []


def test_no_thread_is_started_once_shutdown_began(
    client: TestClient, fake: FakeOllama, session: Session
) -> None:
    task = _task(client, _agent(client, fake))
    runner = _runner(client)
    runner._closing = True
    try:
        run = runner.start_run(session, task["id"])
    finally:
        runner._closing = False
    assert run.status is RunStatus.QUEUED  # wird beim nächsten Start als unterbrochen markiert
    assert run.id not in runner._threads


def test_only_active_run_conflicts_count_as_running(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import IntegrityError

    from aicc.runner.manager import _is_active_run_conflict

    def error(msg: str) -> IntegrityError:
        return IntegrityError("INSERT", {}, Exception(msg))

    assert _is_active_run_conflict(error("UNIQUE constraint failed: runs.task_id"))
    assert not _is_active_run_conflict(error("FOREIGN KEY constraint failed"))
    assert not _is_active_run_conflict(error("NOT NULL constraint failed: runs.command"))

    task = _task(client, _agent(client, fake))

    def flush(*_a: Any, **_k: Any) -> None:
        raise error("FOREIGN KEY constraint failed")

    monkeypatch.setattr(session, "flush", flush)
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        _runner(client).start_run(session, task["id"])
    monkeypatch.undo()
    assert _runs(session, task["id"]) == []


class _ObservedLock:
    """Sperre, die meldet, wenn ein anderer Thread auf sie wartet (für Wettlauftests)."""

    def __init__(self) -> None:
        self._inner = threading.Lock()
        self.owner: int | None = None
        self.contended = threading.Event()

    def __enter__(self) -> None:
        if self.owner is not None and self.owner != threading.get_ident():
            self.contended.set()
        self._inner.acquire()
        self.owner = threading.get_ident()

    def __exit__(self, *exc: object) -> None:
        self.owner = None
        self._inner.release()


def test_shutdown_racing_retry_start_waits_for_and_stops_the_new_run(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P3-3: shutdown() kommt, während die Wiederholung unter _lock speichert. Er wartet auf die Sperre,
    sieht danach den angemeldeten Thread, bricht ihn ab und wartet auf ihn – kein Lauf bleibt aktiv."""
    from aicc.domain.enums import ACTIVE_RUN_STATES

    task_id = _blocked_task(client, fake, session, monkeypatch, 1)
    _hang(monkeypatch)  # der neue Lauf hängt, bis er abgebrochen wird
    runner = _runner(client)
    lock = _ObservedLock()
    monkeypatch.setattr(runner, "_lock", lock)
    real_commit = session.commit
    late: list[list[str]] = []
    shutdown = threading.Thread(target=lambda: late.append(runner.shutdown(timeout=10)))

    def commit() -> None:
        if lock.owner == threading.get_ident() and not shutdown.is_alive():
            shutdown.start()  # Shutdown beginnt, während start_run die Sperre hält …
            assert lock.contended.wait(10)  # … und wartet nachweislich auf sie
            assert not runner._closing
        real_commit()

    monkeypatch.setattr(session, "commit", commit)
    try:
        run = runner.start_run(session, task_id, actor=ActorKind.SYSTEM, retry_of="vorheriger-lauf")
        shutdown.join(15)
    finally:
        runner._closing = False
    assert not shutdown.is_alive() and late == [[]]  # alle Threads innerhalb der Frist beendet
    assert run.id in runner._threads and not runner._threads[run.id].is_alive()
    session.expire_all()
    row = session.get(Run, run.id)
    assert row is not None and row.status not in ACTIVE_RUN_STATES


def test_retry_after_shutdown_began_creates_nothing(
    client: TestClient, fake: FakeOllama, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P3-3: läuft shutdown() schon, startet _maybe_retry keine automatische Wiederholung mehr."""
    task_id = _blocked_task(client, fake, session, monkeypatch, 1)
    run = _runs(session, task_id)[0]
    run.failure_kind = FailureKind.TIMED_OUT  # sonst bräche _maybe_retry schon vor der Shutdown-Prüfung ab
    session.commit()
    runner = _runner(client)
    calls: list[str | None] = []
    with monkeypatch.context() as m:  # Kontrolle: ohne Shutdown würde wiederholt
        m.setattr(runner, "start_run", lambda *a, **kw: calls.append(kw.get("retry_of")))
        runner._maybe_retry(run.id)
    assert calls == [run.id]
    assert runner.shutdown(timeout=5) == []
    try:
        runner._maybe_retry(run.id)
    finally:
        runner._closing = False
    session.expire_all()
    assert len(_runs(session, task_id)) == 1
    assert _status(session, task_id) is TaskStatus.BLOCKED
    assert _events(session, task_id, "run.retry") == []
