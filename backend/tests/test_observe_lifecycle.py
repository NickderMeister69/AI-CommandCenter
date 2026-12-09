"""Beobachtete Sitzungen ohne SessionEnd (ADR 0022): geschlossenes VS-Code-Fenster, Absturz, Timeout.

Testdaten – keine echten Sitzungen. Der Windows-Test startet einen echten Kindprozess als „Claude Code“.
"""

from __future__ import annotations

import socket
import subprocess
import sys
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from aicc.domain.enums import CaptureLevel, ObservedStatus
from aicc.models import Event, ObservedSession, ObservedToolCall, utcnow
from aicc.services import observe, procwatch

URL = "/api/observe/claude-code"
HOUR = timedelta(hours=1)


class FakeProcesses:
    """Stellt die lokale Prozesstabelle nach: welcher Prozess schickt den Hook, welche leben noch."""

    def __init__(self) -> None:
        self.sender: int | None = None
        self.alive: set[int] = set()

    def owner(self, client_port: int, server_port: int) -> int | None:
        return self.sender

    def started(self, pid: int) -> int | None:
        return 1000 + pid if pid in self.alive else None

    def is_alive(self, pid: int, started: int | None) -> bool | None:
        return pid in self.alive and started == 1000 + pid


@pytest.fixture
def procs(monkeypatch: pytest.MonkeyPatch) -> FakeProcesses:
    fake = FakeProcesses()
    monkeypatch.setattr(procwatch, "connection_owner", fake.owner)
    monkeypatch.setattr(procwatch, "process_started", fake.started)
    monkeypatch.setattr(procwatch, "is_alive", fake.is_alive)
    return fake


def _hook(client: TestClient, sid: str, event: str, **extra: Any) -> None:
    r = client.post(
        URL,
        json={"session_id": sid, "hook_event_name": event, "cwd": "/proj", **extra},
        headers={"X-AICC-Hook-Token": client.app.state.hook_token, "X-AICC-Account": "privat"},  # type: ignore[attr-defined]
    )
    assert r.status_code == 204, r.text


def _window(client: TestClient, procs: FakeProcesses, sid: str, pid: int) -> None:
    """Ein VS-Code-Fenster mit laufender Claude-Code-Sitzung (Prozess pid), mitten in einem Werkzeugaufruf."""
    procs.sender = pid
    procs.alive.add(pid)
    _hook(client, sid, "SessionStart", source="startup")
    _hook(client, sid, "UserPromptSubmit", prompt="Baue X")
    _hook(client, sid, "PreToolUse", tool_name="Bash", tool_use_id=f"{sid}-t1", tool_input={"command": "ls"})


def _open_ids(client: TestClient) -> set[str]:
    return {s["id"] for s in client.get("/api/observe/sessions", params={"active_only": True}).json()}


def _end_lost(session: Session) -> int:
    return observe.end_lost_sessions(session, heartbeat_timeout=2 * HOUR)


def test_closed_window_ends_only_its_session(
    client: TestClient, session: Session, procs: FakeProcesses
) -> None:
    _window(client, procs, "fenster-a", 101)
    _window(client, procs, "fenster-b", 202)
    assert _open_ids(client) == {"fenster-a", "fenster-b"}
    assert _end_lost(session) == 0  # beide Prozesse laufen

    procs.alive.discard(101)  # Fenster A geschlossen – kein SessionEnd
    assert _end_lost(session) == 1
    assert _open_ids(client) == {"fenster-b"}

    a = client.get("/api/observe/sessions/fenster-a").json()
    assert a["status"] == "ended"
    assert a["end_reason"] == "process_exited"
    assert a["prompt_count"] == 1  # Verlauf bleibt erhalten
    assert all(ag["status"] == "ended" for ag in a["agents"])
    call = session.scalars(select(ObservedToolCall).where(ObservedToolCall.session_id == "fenster-a")).one()
    assert call.status.value == "unknown"  # laufender Aufruf: Ausgang unbekannt, nicht gelöscht
    assert client.get("/api/observe/sessions/fenster-b").json()["status"] == "active"

    lost = session.scalars(select(Event).where(Event.type == "observed.SessionLost")).all()
    assert [e.data["observed_session_id"] for e in lost] == ["fenster-a"]  # Push an die Oberfläche
    assert _end_lost(session) == 0  # kein zweites Ende, kein zweites Ereignis


def test_reused_pid_counts_as_ended(client: TestClient, session: Session, procs: FakeProcesses) -> None:
    _window(client, procs, "s1", 7)
    session.get(ObservedSession, "s1").process_started = 1  # type: ignore[union-attr]  # anderer Prozess, gleiche PID
    session.commit()
    assert _end_lost(session) == 1


def test_living_process_keeps_long_idle_session_open(
    client: TestClient, session: Session, procs: FakeProcesses
) -> None:
    _window(client, procs, "s1", 7)
    session.get(ObservedSession, "s1").last_event_at = utcnow() - 10 * HOUR  # type: ignore[union-attr]
    session.commit()
    assert _end_lost(session) == 0


def test_heartbeat_timeout_without_known_process(
    client: TestClient, session: Session, procs: FakeProcesses
) -> None:
    procs.sender = None  # Prozess nicht ermittelbar (z. B. anderes Betriebssystem)
    _hook(client, "alt", "SessionStart")
    _hook(client, "neu", "SessionStart")
    session.get(ObservedSession, "alt").last_event_at = utcnow() - 3 * HOUR  # type: ignore[union-attr]
    session.commit()
    assert _end_lost(session) == 1
    assert client.get("/api/observe/sessions/alt").json()["end_reason"] == "heartbeat_timeout"
    assert _open_ids(client) == {"neu"}

    _hook(client, "alt", "UserPromptSubmit", prompt="doch noch da")  # meldet sich wieder → lebt weiter
    alt = client.get("/api/observe/sessions/alt").json()
    assert (alt["status"], alt["end_reason"], alt["ended_at"]) == ("active", None, None)


def test_regular_session_end_is_not_reopened(client: TestClient, procs: FakeProcesses) -> None:
    _window(client, procs, "s1", 7)
    _hook(client, "s1", "SessionEnd", reason="prompt_input_exit")
    _hook(client, "s1", "Stop")  # verspätetes Ereignis
    session = client.get("/api/observe/sessions/s1").json()
    assert (session["status"], session["end_reason"]) == ("ended", "prompt_input_exit")
    assert _open_ids(client) == set()


def test_repeated_start_keeps_one_entry(client: TestClient, procs: FakeProcesses) -> None:
    _window(client, procs, "s1", 7)
    _window(client, procs, "s1", 8)  # z. B. --resume in neuem Fenster: gleiche Sitzung, neuer Prozess
    ids = [s["id"] for s in client.get("/api/observe/sessions").json()]
    assert ids == ["s1"]
    procs.alive.discard(7)
    assert _open_ids(client) == {"s1"}


# ------------------------------------------------------------------ echter Prozess unter Windows
@pytest.fixture
def fake_claude() -> Iterator[tuple[subprocess.Popen[str], int, int]]:
    """Kindprozess, der wie Claude Code eine lokale TCP-Verbindung zum Backend öffnet."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    port = server.getsockname()[1]
    code = (
        "import socket,sys,time;"
        f"c=socket.create_connection(('127.0.0.1',{port}));"
        "print(c.getsockname()[1],flush=True);time.sleep(60)"
    )
    # Basis-Interpreter: die venv-python.exe unter Windows ist nur ein Starter mit eigenem Kindprozess
    python = getattr(sys, "_base_executable", sys.executable)
    child = subprocess.Popen(  # noqa: S603 - fester Testbefehl
        [python, "-c", code], stdout=subprocess.PIPE, text=True
    )
    conn, _ = server.accept()
    try:
        assert child.stdout is not None
        yield child, int(child.stdout.readline()), port
    finally:
        child.kill()
        child.wait()
        conn.close()
        server.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Prozessüberwachung gibt es nur unter Windows")
def test_real_process_exit_is_detected(
    session: Session, fake_claude: tuple[subprocess.Popen[str], int, int]
) -> None:
    child, child_port, server_port = fake_claude
    payload = {"session_id": "echt", "hook_event_name": "SessionStart"}
    observe.ingest(
        session, payload, account="privat", capture=CaptureLevel.METADATA, peer=(child_port, server_port)
    )
    obs = session.get(ObservedSession, "echt")
    assert obs is not None and obs.process_id == child.pid and obs.process_started
    assert _end_lost(session) == 0

    child.kill()  # wie ein geschlossenes VS-Code-Fenster oder ein Absturz
    child.wait()
    assert _end_lost(session) == 1
    session.refresh(obs)
    assert obs.status is ObservedStatus.ENDED and obs.end_reason == "process_exited"
