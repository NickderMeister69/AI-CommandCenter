"""Zustellnachweis für Team-Nachrichten (ADR 0004): „delivered“ erst nach dem ersten Ausgabeereignis."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from aicc.adapters.claude_code import StreamJsonParser
from aicc.domain.enums import MessageStatus, MessageType, RecipientKind
from aicc.models import Event, Message, Run
from aicc.runner.manager import RunManager
from aicc.services import team
from tests.test_ollama import FakeOllama
from tests.test_team_delivery import (
    StubRunner,
    _agent_id,
    _ask,
    _inject_after_context,
    _prepared,
    _reopen,
)


@pytest.fixture
def fake() -> Iterator[FakeOllama]:
    f = FakeOllama()
    f.reply = lambda body: ["Nichts auffällig."]
    yield f
    f.close()


def _status(client: TestClient, message_id: str) -> MessageStatus:
    s: Session = client.app.state.session_factory()  # type: ignore[attr-defined]
    try:
        return s.get(Message, message_id).status  # type: ignore[union-attr]
    finally:
        s.close()


def _run_with_question(
    client: TestClient, fake: FakeOllama, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, str, RunManager]:
    """Frage steht im Kontext des nächsten Laufs; Rückgabe: (Konfig-Aufgabe, Nachrichten-ID, Runner)."""
    _, cfg_task = _prepared(client, fake)
    runner: RunManager = client.app.state.runner  # type: ignore[attr-defined]
    s: Session = client.app.state.session_factory()  # type: ignore[attr-defined]
    try:
        msg = _ask(s, cfg_task)
        msg_id = msg.id
        _reopen(s, cfg_task)
    finally:
        s.close()
    return cfg_task, msg_id, runner


def test_successful_run_marks_message_delivered_and_is_not_repeated(
    client: TestClient, fake: FakeOllama
) -> None:
    cfg_task, msg_id, runner = _run_with_question(client, fake, None)  # type: ignore[arg-type]
    assert _status(client, msg_id) is MessageStatus.STORED
    s: Session = client.app.state.session_factory()  # type: ignore[attr-defined]
    try:
        runner.start_run(s, cfg_task)
        runner.wait_idle(10)
        runner.wait_idle(10)
        assert _status(client, msg_id) is MessageStatus.DELIVERED
        stub = StubRunner()
        assert team.advance(s, stub) == []  # type: ignore[arg-type]
    finally:
        s.close()


def test_failed_adapter_leaves_message_stored(client: TestClient, fake: FakeOllama) -> None:
    """Fehler vor dem ersten gültigen Antwort-Chunk (HTTP 500) ist kein Zustellnachweis."""
    cfg_task, msg_id, runner = _run_with_question(client, fake, None)  # type: ignore[arg-type]
    fake.status = 500
    s: Session = client.app.state.session_factory()  # type: ignore[attr-defined]
    try:
        runner.start_run(s, cfg_task)
        runner.wait_idle(10)
        assert _status(client, msg_id) is MessageStatus.STORED
    finally:
        s.close()


def test_run_not_started_during_shutdown_leaves_message_stored(client: TestClient, fake: FakeOllama) -> None:
    cfg_task, msg_id, runner = _run_with_question(client, fake, None)  # type: ignore[arg-type]
    s: Session = client.app.state.session_factory()  # type: ignore[attr-defined]
    try:
        runner._closing = True
        try:
            runner.start_run(s, cfg_task)  # Lauf wird angelegt, aber nie gestartet
        finally:
            runner._closing = False
        assert _status(client, msg_id) is MessageStatus.STORED
    finally:
        s.close()


def test_team_message_stays_stored_and_only_agent_ids_are_tracked(
    client: TestClient, fake: FakeOllama
) -> None:
    _, cfg_task = _prepared(client, fake)
    s: Session = client.app.state.session_factory()  # type: ignore[attr-defined]
    try:
        agent_msg = _ask(s, cfg_task)
        team_msg = Message(
            task_id=cfg_task,
            sender_kind=agent_msg.sender_kind,
            sender_agent_id=agent_msg.sender_agent_id,
            recipient_kind=RecipientKind.TEAM,
            message_type=MessageType.FINDING,
            content="Erkenntnis für alle",
        )
        s.add(team_msg)
        s.commit()
        ctx = RunManager._context(s, cfg_task, _agent_id(s, "Konfig-Agent"))
        ids = {mid for _, mid in ctx if mid is not None}
        assert agent_msg.id in ids
        assert team_msg.id not in ids
        assert any("Erkenntnis für alle" in text for text, _ in ctx)
    finally:
        s.close()


def test_marker_is_idempotent_and_never_overwrites_other_status(client: TestClient, fake: FakeOllama) -> None:
    _, cfg_task = _prepared(client, fake)
    runner: RunManager = client.app.state.runner  # type: ignore[attr-defined]
    s: Session = client.app.state.session_factory()  # type: ignore[attr-defined]
    try:
        a, b = _ask(s, cfg_task), _ask(s, cfg_task)
        b.status = MessageStatus.READ
        s.commit()
        mark = runner._delivery_marker([a.id, b.id])
        assert mark is not None
        mark()
        mark()
        assert _status(client, a.id) is MessageStatus.DELIVERED
        assert _status(client, b.id) is MessageStatus.READ
        assert runner._delivery_marker([]) is None
    finally:
        s.close()


def test_marker_failure_does_not_raise_and_is_retried(client: TestClient, fake: FakeOllama) -> None:
    _, cfg_task = _prepared(client, fake)
    runner: RunManager = client.app.state.runner  # type: ignore[attr-defined]
    s: Session = client.app.state.session_factory()  # type: ignore[attr-defined]
    try:
        msg = _ask(s, cfg_task)
        mark = runner._delivery_marker([msg.id])
        assert mark is not None
        good = runner._factory
        runner._factory = lambda: (_ for _ in ()).throw(RuntimeError("DB weg"))  # type: ignore[assignment]
        try:
            mark()  # darf nicht werfen
        finally:
            runner._factory = good
        assert _status(client, msg.id) is MessageStatus.STORED
        mark()  # zweiter Versuch gelingt
        assert _status(client, msg.id) is MessageStatus.DELIVERED
    finally:
        s.close()


def test_legacy_message_before_tracking_uses_old_time_rule(client: TestClient, fake: FakeOllama) -> None:
    """Ohne Zustellstatus-Stichtag (Altbestand) gilt der spätere Lauf wie bisher als Zustellung."""
    _, cfg_task = _prepared(client, fake)
    s: Session = client.app.state.session_factory()  # type: ignore[attr-defined]
    try:
        msg = _ask(s, cfg_task)
        last = s.scalars(
            select(Run.created_at).where(Run.task_id == cfg_task).order_by(Run.created_at.desc())
        ).first()
        msg.created_at = last  # type: ignore[assignment]
        s.commit()
        s.execute(delete(Event).where(Event.type == team.TRACKING_EVENT))
        s.commit()
        assert team.advance(s, StubRunner()) == []  # type: ignore[arg-type]
        team.ensure_delivery_tracking(s)  # Stichtag nach der Nachricht ⇒ Nachricht bleibt Altbestand
        assert team.advance(s, StubRunner()) == []  # type: ignore[arg-type]
        team.ensure_delivery_tracking(s)  # idempotent
        assert len(s.scalars(select(Event).where(Event.type == team.TRACKING_EVENT)).all()) == 1
    finally:
        s.close()


def test_message_after_tracking_start_needs_delivery_status(client: TestClient, fake: FakeOllama) -> None:
    _, cfg_task = _prepared(client, fake)
    s: Session = client.app.state.session_factory()  # type: ignore[attr-defined]
    try:
        msg = _ask(s, cfg_task)  # jünger als der Stichtag (Backend-Start), „stored“
        stub = StubRunner()
        assert team.advance(s, stub) == [cfg_task]  # type: ignore[arg-type]
        msg.status = MessageStatus.DELIVERED
        s.commit()
        assert team.advance(s, StubRunner()) == []  # type: ignore[arg-type]
    finally:
        s.close()


def _event(kind: str, **extra: Any) -> str:
    return json.dumps({"type": kind, **extra})


def test_stream_parser_delivered_only_after_model_answer() -> None:
    p = StreamJsonParser()
    p.feed("Fehler: unbekanntes Argument")  # Rauschen auf stderr
    p.feed(_event("system", subtype="init", model="m", tools=[]))
    p.feed(_event("result", is_error=True, result="API-Fehler"))
    assert p.delivered is False
    p.feed(_event("assistant", message={"content": [{"type": "text", "text": "Hallo"}]}))
    assert p.delivered is True


def test_message_arriving_after_context_is_not_marked(
    client: TestClient, fake: FakeOllama, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Text und ID stammen aus derselben Abfrage: eine spätere Frage bleibt „stored“ und wird nachgeholt."""
    _, cfg_task = _prepared(client, fake)
    runner: RunManager = client.app.state.runner  # type: ignore[attr-defined]
    _inject_after_context(monkeypatch, client.app.state.session_factory, cfg_task, before=False)  # type: ignore[attr-defined]
    s: Session = client.app.state.session_factory()  # type: ignore[attr-defined]
    try:
        _reopen(s, cfg_task)
        runner.start_run(s, cfg_task)
        runner.wait_idle(10)
        runner.wait_idle(10)
        s.expire_all()
        rows = s.scalars(
            select(Message).where(Message.task_id == cfg_task, Message.message_type == MessageType.QUESTION)
        )
        assert [m.status for m in rows] == [MessageStatus.DELIVERED]  # im Folgelauf zugestellt, genau einmal
    finally:
        s.close()
