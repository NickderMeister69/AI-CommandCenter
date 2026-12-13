"""Abgeleitete Sitzungszustände (ADR 0025): reine Ableitung, Projektzuordnung, API-Felder."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aicc.domain.enums import ObservedStatus
from aicc.domain.session_state import ACTIVE_WINDOW, STALE_AFTER, derive
from aicc.services.observe import project_of

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def _d(status: ObservedStatus, ago: timedelta, end_reason: str | None = None, tool: str | None = None):
    return derive(status, NOW - ago, end_reason, tool, NOW)


def test_ended_by_hook_is_measured() -> None:
    s = _d(ObservedStatus.ENDED, timedelta(minutes=1), "clear")
    assert (s.phase, s.basis) == ("ended", "measured")
    assert "clear" in s.reason


def test_ended_by_heartbeat_timeout_is_estimated() -> None:
    s = _d(ObservedStatus.ENDED, timedelta(hours=3), "heartbeat_timeout")
    assert (s.phase, s.basis) == ("ended", "estimated")


def test_ended_without_reason_says_so() -> None:
    assert "Grund nicht gemeldet" in _d(ObservedStatus.ENDED, timedelta(0)).reason


def test_ended_wins_over_stale() -> None:
    assert _d(ObservedStatus.ENDED, STALE_AFTER * 2, "logout").phase == "ended"


@pytest.mark.parametrize("status", [ObservedStatus.ACTIVE, ObservedStatus.IDLE, ObservedStatus.WAITING_USER])
def test_long_silence_is_stale_and_estimated(status: ObservedStatus) -> None:
    s = _d(status, STALE_AFTER + timedelta(seconds=1), tool="Bash")
    assert (s.phase, s.basis) == ("stale", "estimated")


def test_stale_boundary_is_exclusive() -> None:
    assert _d(ObservedStatus.IDLE, STALE_AFTER).phase == "exists"


def test_waiting_for_permission_is_a_measured_request() -> None:
    s = _d(ObservedStatus.WAITING_USER, timedelta(minutes=1))
    assert (s.phase, s.basis) == ("request", "measured")


def test_open_tool_is_a_measured_request() -> None:
    s = _d(ObservedStatus.ACTIVE, timedelta(seconds=5), tool="Bash")
    assert (s.phase, s.basis) == ("request", "measured")
    assert "Bash" in s.reason


def test_running_request_without_tool_is_only_estimated_inference() -> None:
    s = _d(ObservedStatus.ACTIVE, timedelta(seconds=5))
    assert (s.phase, s.basis) == ("inference", "estimated")


@pytest.mark.parametrize("status", [ObservedStatus.IDLE, ObservedStatus.ERROR])
def test_recent_report_is_active(status: ObservedStatus) -> None:
    assert _d(status, ACTIVE_WINDOW).phase == "active"
    assert _d(status, ACTIVE_WINDOW).basis == "measured"


def test_older_report_only_exists() -> None:
    s = _d(ObservedStatus.IDLE, ACTIVE_WINDOW + timedelta(seconds=1))
    assert (s.phase, s.basis) == ("exists", "measured")


def test_naive_timestamps_also_work() -> None:
    naive = NOW.replace(tzinfo=None)
    assert derive(ObservedStatus.IDLE, naive, None, None, naive).phase == "active"


# --- Projektzuordnung -------------------------------------------------------------------------

ROOT = os.path.join(os.sep, "work")
PROJ = os.path.join(ROOT, "proj")
PROJECTS = [("Proj", PROJ), ("Proj2", PROJ + "2"), ("Inner", os.path.join(PROJ, "sub"))]


@pytest.mark.parametrize(
    ("cwd", "expected"),
    [
        (PROJ, "Proj"),
        (os.path.join(PROJ, "src"), "Proj"),
        (os.path.join(PROJ, "sub", "x"), "Inner"),  # tiefster Treffer gewinnt
        (PROJ + "2", "Proj2"),  # kein Präfix-Fehltreffer
        (PROJ + "20", None),
        (os.path.join(ROOT, "other"), None),
        (None, None),
        ("", None),
    ],
)
def test_project_of(cwd: str | None, expected: str | None) -> None:
    assert project_of(cwd, PROJECTS) == expected


def test_project_of_without_projects() -> None:
    assert project_of(PROJ, []) is None


# --- API --------------------------------------------------------------------------------------

URL = "/api/observe/claude-code"


def _hook(client: TestClient, sid: str, cwd: str, payload: dict[str, Any]) -> None:
    headers = {
        "X-AICC-Hook-Token": client.app.state.hook_token,  # type: ignore[attr-defined]
        "X-AICC-Account": "privat",
        "X-AICC-Capture": "metadata",
    }
    body = {"session_id": sid, "transcript_path": "/x.jsonl", "cwd": cwd, **payload}
    assert client.post(URL, json=body, headers=headers).status_code == 204


def test_api_reports_state_and_project(client: TestClient, tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    assert client.post("/api/projects", json={"name": "P", "path": str(proj)}).status_code == 201

    _hook(client, "s-in", str(proj / "src"), {"hook_event_name": "UserPromptSubmit", "prompt": "x"})
    _hook(client, "s-in", str(proj / "src"), {"hook_event_name": "PreToolUse", "tool_name": "Bash"})
    _hook(client, "s-out", str(tmp_path / "elsewhere"), {"hook_event_name": "Stop"})

    rows = {s["id"]: s for s in client.get("/api/observe/sessions").json()}
    assert rows["s-in"]["project"] == "P"
    assert rows["s-in"]["state"]["phase"] == "request"
    assert rows["s-in"]["state"]["basis"] == "measured"
    assert rows["s-out"]["project"] is None
    assert rows["s-out"]["state"]["phase"] == "active"

    detail = client.get("/api/observe/sessions/s-in").json()
    assert detail["project"] == "P"
    assert detail["state"]["phase"] == "request"


def test_api_ended_session_state(client: TestClient) -> None:
    _hook(client, "s-end", "/nowhere", {"hook_event_name": "UserPromptSubmit", "prompt": "x"})
    _hook(client, "s-end", "/nowhere", {"hook_event_name": "SessionEnd", "reason": "logout"})
    state = client.get("/api/observe/sessions/s-end").json()["state"]
    assert state == {"phase": "ended", "basis": "measured", "reason": "beendet (logout)"}
