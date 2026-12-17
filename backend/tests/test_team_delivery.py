"""Hypothesennachweis zur CI-Flakiness von test_question_answer_round_trip_between_agents.

`team.advance` entscheidet über `max(Run.created_at) >= msg.created_at`, ob eine Nachricht „schon in einem
späteren Lauf zugestellt“ wurde. Diese Tests prüfen das Soll-Verhalten (zugestellt heißt: stand im Kontext des
Laufs) mit kontrolliert angelegten Nachrichten und Läufen. Antworten liefert nur der Ollama-Testserver.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from aicc.domain.enums import MessageType, RecipientKind, TaskStatus
from aicc.models import Agent, Event, Run, Task
from aicc.runner.manager import RunManager
from aicc.services import messages, team
from tests.test_ollama import FakeOllama
from tests.test_team import _team

QUESTION = "Wie hoch ist das Timeout?"


@pytest.fixture
def fake() -> Iterator[FakeOllama]:
    f = FakeOllama()
    f.reply = lambda body: ["Nichts auffällig."]  # keine Marker: nur kontrollierte Nachrichten im Test
    yield f
    f.close()


class StubRunner:
    """Nimmt nur Startwünsche von `team.advance` entgegen (kein Thread, kein Prozess)."""

    def __init__(self) -> None:
        self.started: list[str] = []

    def start_run(self, session: Session, task_id: str, **_: Any) -> None:
        self.started.append(task_id)


def _agent_id(session: Session, name: str) -> str:
    return session.scalars(select(Agent.id).where(Agent.name == name)).one()


def _ask(session: Session, cfg_task: str) -> Any:
    """Frage des Log-Agenten an den Konfig-Agenten, wie `team.extract` sie speichert."""
    return messages.record_agent_message(
        session,
        task_id=cfg_task,
        sender_agent_id=_agent_id(session, "Log-Agent"),
        recipient_kind=RecipientKind.AGENT,
        recipient_agent_id=_agent_id(session, "Konfig-Agent"),
        message_type=MessageType.QUESTION,
        content=QUESTION,
    )


def _auto_runs(session: Session) -> int:
    return int(
        session.scalar(select(func.count()).select_from(Event).where(Event.type == "team.auto_run")) or 0
    )


def _asked(fake: FakeOllama) -> int:
    """Wie viele Anfragen an den Konfig-Agenten die Frage im Kontext hatten."""
    return sum(
        1
        for r in fake.requests
        if r["model"] == "llama3.2:latest"
        and QUESTION in json.dumps(r.get("messages", []), ensure_ascii=False)
    )


def _inject_after_context(
    monkeypatch: pytest.MonkeyPatch, session_factory: Any, cfg_task: str, *, before: bool
) -> None:
    """Legt die Frage genau um den Kontextaufbau von `start_run` herum an.

    before=True: Frage steht vor dem Kontextaufbau (also im Kontext).
    before=False: Frage entsteht nach dem Kontextaufbau, aber vor dem Speichern des Laufs.
    """
    original = RunManager._context
    injected = False  # die Frage entsteht genau einmal (ein einzelnes Zeitfenster, kein Dauerzustand)

    def wrapped(session: Session, task_id: str, agent_id: str) -> Any:
        nonlocal injected
        if task_id != cfg_task or injected:
            return original(session, task_id, agent_id)
        injected = True
        with session_factory() as other:
            if before:
                _ask(other, cfg_task)
            result = original(session, task_id, agent_id)
            if not before:
                _ask(other, cfg_task)
        return result

    monkeypatch.setattr(RunManager, "_context", staticmethod(wrapped))


def _reopen(s: Session, task_id: str) -> None:
    """Setzt die abgeschlossene Aufgabe wieder auf „in Bearbeitung“ (nur Testaufbau, direkt in der DB)."""
    s.get(Task, task_id).status = TaskStatus.IN_PROGRESS  # type: ignore[union-attr]
    s.commit()


def _prepared(client: TestClient, fake: FakeOllama) -> tuple[str, str]:
    """Team mit zwei abgeschlossenen Läufen ohne Nachrichten; Rückgabe: (Log-, Konfig-Aufgabe)."""
    _, log_task, cfg_task = _team(client, fake)
    runner = client.app.state.runner  # type: ignore[attr-defined]
    runner.wait_idle(10)
    return log_task, cfg_task


def test_tie_message_not_in_run_context_is_still_delivered(client: TestClient, fake: FakeOllama) -> None:
    """Fall 1: Nachricht und letzter Lauf haben denselben created_at, der Lauf kannte die Nachricht nicht."""
    _, cfg_task = _prepared(client, fake)
    s: Session = client.app.state.session_factory()  # type: ignore[attr-defined]
    try:
        msg = _ask(s, cfg_task)
        last = s.scalar(select(func.max(Run.created_at)).where(Run.task_id == cfg_task))
        msg.created_at = last  # Gleichstand, z. B. durch grobe Uhrauflösung
        s.commit()
        stub = StubRunner()
        started = team.advance(s, stub)  # type: ignore[arg-type]
        assert started == [cfg_task], "Frage wurde nie zugestellt, gilt aber als zugestellt (>=)"
        assert stub.started == [cfg_task]
    finally:
        s.close()


def test_message_created_after_context_but_before_run_is_delivered(
    client: TestClient, fake: FakeOllama, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fall 2: Kontext gebaut, dann Frage gespeichert, dann Lauf gespeichert (Lauf jünger als die Frage)."""
    _, cfg_task = _prepared(client, fake)
    runner = client.app.state.runner  # type: ignore[attr-defined]
    _inject_after_context(monkeypatch, client.app.state.session_factory, cfg_task, before=False)  # type: ignore[attr-defined]
    fake.requests.clear()
    s: Session = client.app.state.session_factory()  # type: ignore[attr-defined]
    try:
        _reopen(s, cfg_task)
        runner.start_run(s, cfg_task)
        runner.wait_idle(10)  # inkl. after_run → team.advance im Lauf-Thread
        runner.wait_idle(10)
        assert _asked(fake) == 1, (
            f"Frage wurde dem Konfig-Agenten nie zugestellt (Anfragen: {len(fake.requests)})"
        )
    finally:
        s.close()


def test_message_already_in_run_context_is_not_delivered_again(
    client: TestClient, fake: FakeOllama, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fall 3 (Kontrolle): Frage stand im Kontext des Laufs, kein weiterer Lauf."""
    _, cfg_task = _prepared(client, fake)
    runner = client.app.state.runner  # type: ignore[attr-defined]
    _inject_after_context(monkeypatch, client.app.state.session_factory, cfg_task, before=True)  # type: ignore[attr-defined]
    fake.requests.clear()
    s: Session = client.app.state.session_factory()  # type: ignore[attr-defined]
    try:
        before = _auto_runs(s)
        _reopen(s, cfg_task)
        runner.start_run(s, cfg_task)
        runner.wait_idle(10)
        runner.wait_idle(10)
        assert _asked(fake) == 1  # genau der eine Lauf, in dessen Kontext die Frage stand
        s.expire_all()
        assert _auto_runs(s) == before
        assert s.scalar(select(func.count()).select_from(Run).where(Run.task_id == cfg_task)) == 2
        assert s.get(Task, cfg_task) is not None
    finally:
        s.close()
