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


def _status(client: TestClient, sid: str) -> tuple[str, str | None]:
    s = client.get(f"/api/observe/sessions/{sid}").json()
    return s["status"], s["end_reason"]


def _events(session: Session, kind: str) -> list[dict[str, Any]]:
    return [e.data for e in session.scalars(select(Event).where(Event.type == kind).order_by(Event.id))]


def test_activity_after_end_other_reopens_session(
    client: TestClient, session: Session, procs: FakeProcesses
) -> None:
    # Ohne SessionStart: http-Hooks gibt es für SessionStart nicht, das Ereignis kommt in der Praxis nie an.
    procs.sender = 7
    _hook(client, "s1", "UserPromptSubmit", prompt="Baue X")
    _hook(client, "s1", "SessionEnd", reason="other")
    assert _status(client, "s1") == ("ended", "other")

    procs.sender = 8  # fortgesetzt, ggf. in neuem Prozess
    _hook(client, "s1", "UserPromptSubmit", prompt="Continue")
    s = client.get("/api/observe/sessions/s1").json()
    assert (s["status"], s["end_reason"], s["ended_at"]) == ("active", None, None)
    assert s["prompt_count"] == 2
    assert session.get(ObservedSession, "s1").process_id == 8  # type: ignore[union-attr]
    assert [s["id"] for s in client.get("/api/observe/sessions").json()] == ["s1"]  # kein Duplikat
    prompts = _events(session, "observed.UserPromptSubmit")
    assert "reopened_after" not in prompts[0]
    assert prompts[1]["reopened_after"] == "other"  # nachvollziehbar


@pytest.mark.parametrize("event", ["PreToolUse", "SubagentStart", "PermissionRequest"])
def test_other_activity_events_reopen_too(client: TestClient, procs: FakeProcesses, event: str) -> None:
    _hook(client, "s1", "UserPromptSubmit")
    _hook(client, "s1", "SessionEnd", reason="other")
    _hook(client, "s1", event, tool_name="Bash", tool_use_id="t1", agent_id="sub1", agent_type="Explore")
    assert _status(client, "s1")[0] in {"active", "waiting_user"}


@pytest.mark.parametrize("event", ["Stop", "PostToolUse", "StopFailure", "SubagentStop", "Notification"])
def test_late_wrap_up_after_end_other_does_not_reopen(
    client: TestClient, procs: FakeProcesses, event: str
) -> None:
    _hook(client, "s1", "UserPromptSubmit")
    _hook(client, "s1", "SessionEnd", reason="other")
    _hook(client, "s1", event, tool_use_id="t1", agent_id="sub1")
    assert _status(client, "s1") == ("ended", "other")


@pytest.mark.parametrize("reason", ["clear", "logout", "prompt_input_exit", "resume"])
def test_final_end_reasons_stay_ended(client: TestClient, procs: FakeProcesses, reason: str) -> None:
    _hook(client, "s1", "UserPromptSubmit")
    _hook(client, "s1", "SessionEnd", reason=reason)
    _hook(client, "s1", "UserPromptSubmit", prompt="verspätet")
    _hook(client, "s1", "PreToolUse", tool_name="Bash", tool_use_id="t1")
    assert _status(client, "s1") == ("ended", reason)


def test_reopen_keeps_parallel_sessions_separate(client: TestClient, procs: FakeProcesses) -> None:
    _hook(client, "a", "UserPromptSubmit")
    _hook(client, "b", "UserPromptSubmit")
    _hook(client, "a", "SessionEnd", reason="other")
    _hook(client, "b", "SessionEnd", reason="clear")
    _hook(client, "a", "UserPromptSubmit")
    assert _status(client, "a") == ("active", None)
    assert _status(client, "b") == ("ended", "clear")
    assert _open_ids(client) == {"a"}


def test_session_end_records_reason(client: TestClient, session: Session, procs: FakeProcesses) -> None:
    _hook(client, "s1", "UserPromptSubmit")
    _hook(client, "s1", "SessionEnd", reason="other")
    _hook(client, "s1", "UserPromptSubmit")
    _hook(client, "s1", "SessionEnd", reason="clear")
    assert [e["reason"] for e in _events(session, "observed.SessionEnd")] == ["other", "clear"]


def test_end_of_unknown_session_creates_no_entry(
    client: TestClient, session: Session, procs: FakeProcesses
) -> None:
    _hook(client, "nie-gesehen", "SessionEnd", reason="other")
    assert session.get(ObservedSession, "nie-gesehen") is None  # keine Geister-Sitzung in der Liste
    ends = _events(session, "observed.SessionEnd")
    assert ends == [
        {
            "observed_session_id": "nie-gesehen",
            "reason": "other",
            "without_session": True,
            "account": "privat",
        }
    ]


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
