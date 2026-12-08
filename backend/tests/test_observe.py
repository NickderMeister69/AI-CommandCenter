"""Beobachtung von Claude-Code-Sitzungen über HTTP-Hooks.

Die Payloads entsprechen den Beispielen der offiziellen Hook-Dokumentation
(https://code.claude.com/docs/en/hooks). Es sind Testdaten – keine echten Sitzungen.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

URL = "/api/observe/claude-code"
SID = "abc123"


def _hook(
    client: TestClient,
    payload: dict[str, Any],
    *,
    capture: str = "full",
    account: str = "privat",
    token: str | None = None,
) -> int:
    headers = {
        "X-AICC-Hook-Token": token if token is not None else client.app.state.hook_token,  # type: ignore[attr-defined]
        "X-AICC-Account": account,
        "X-AICC-Capture": capture,
    }
    r = client.post(
        URL,
        json={
            "session_id": SID,
            "transcript_path": "/x.jsonl",
            "cwd": "/proj",
            "permission_mode": "default",
            **payload,
        },
        headers=headers,
    )
    return r.status_code


def _detail(client: TestClient) -> dict[str, Any]:
    r = client.get(f"/api/observe/sessions/{SID}")
    assert r.status_code == 200, r.text
    return r.json()


def _full_session(client: TestClient, capture: str = "full") -> None:
    steps: list[dict[str, Any]] = [
        {"hook_event_name": "SessionStart", "source": "startup", "model": "claude-test-model"},
        {"hook_event_name": "UserPromptSubmit", "prompt": "Finde den Fehler in app.py"},
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Read",
            "tool_use_id": "t1",
            "tool_input": {"file_path": "/proj/app.py"},
        },
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "Read",
            "tool_use_id": "t1",
            "tool_input": {"file_path": "/proj/app.py"},
            "tool_response": {"content": "GEHEIMER INHALT"},
            "duration_ms": 12,
        },
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Agent",
            "tool_use_id": "t2",
            "tool_input": {"subagent_type": "Explore", "description": "Logs durchsuchen", "prompt": "lang …"},
        },
        {"hook_event_name": "SubagentStart", "agent_id": "agent-1", "agent_type": "Explore"},
        {
            "hook_event_name": "PreToolUse",
            "agent_id": "agent-1",
            "agent_type": "Explore",
            "tool_name": "Grep",
            "tool_use_id": "t3",
            "tool_input": {"pattern": "Timeout", "path": "/proj/logs"},
        },
        {
            "hook_event_name": "PostToolUseFailure",
            "agent_id": "agent-1",
            "agent_type": "Explore",
            "tool_name": "Grep",
            "tool_use_id": "t3",
            "error": "Pfad nicht gefunden",
            "duration_ms": 5,
        },
        {
            "hook_event_name": "SubagentStop",
            "agent_id": "agent-1",
            "agent_type": "Explore",
            "stop_hook_active": False,
            "agent_transcript_path": "/x/agent-1.jsonl",
            "last_assistant_message": "Analyse fertig: 3 Timeouts gefunden",
        },
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "Agent",
            "tool_use_id": "t2",
            "tool_input": {"subagent_type": "Explore"},
            "tool_response": "…",
            "duration_ms": 4000,
        },
        {"hook_event_name": "Stop", "stop_hook_active": False, "last_assistant_message": "Ursache gefunden."},
    ]
    for step in steps:
        assert _hook(client, step, capture=capture) == 204


def test_subagent_stop_without_start_creates_no_worker(client: TestClient) -> None:
    _full_session(client)
    before = len(_detail(client)["agents"])
    assert _hook(client, {"hook_event_name": "SubagentStop", "agent_id": "intern-1"}) == 204
    assert len(_detail(client)["agents"]) == before  # kein leerer „Subagent“-Knoten


def test_full_session_builds_agent_tree(client: TestClient) -> None:
    _full_session(client)
    d = _detail(client)
    assert d["status"] == "idle"
    assert d["model"] == "claude-test-model"
    assert d["account_label"] == "privat"
    assert d["prompt_count"] == 1
    assert d["tool_count"] == 3  # t1 (Read), t2 (Agent), t3 (Grep im Subagenten)
    assert d["error_count"] == 1
    assert d["last_prompt"] == "Finde den Fehler in app.py"
    assert d["last_message"] == "Ursache gefunden."

    agents = {a["agent_id"]: a for a in d["agents"]}
    assert set(agents) == {"main", "agent-1"}
    assert agents["main"]["agent_type"] == "Haupt-Agent"
    assert agents["main"]["tool_count"] == 2
    assert agents["agent-1"]["agent_type"] == "Explore"
    assert agents["agent-1"]["status"] == "ended"
    assert agents["agent-1"]["tool_count"] == 1
    assert agents["agent-1"]["last_message"] == "Analyse fertig: 3 Timeouts gefunden"

    calls = {c["tool_use_id"]: c for c in d["tool_calls"]}
    assert calls["t1"]["summary"] == "/proj/app.py"
    assert calls["t1"]["duration_ms"] == 12
    assert calls["t2"]["summary"] == "Explore: Logs durchsuchen"
    assert calls["t3"]["agent_id"] == "agent-1"  # Zuordnung zum Subagenten laut agent_id
    assert calls["t3"]["status"] == "failed"
    assert calls["t3"]["error"] == "Pfad nicht gefunden"


def test_tool_output_never_stored(client: TestClient) -> None:
    _full_session(client)
    assert "GEHEIMER INHALT" not in client.get(f"/api/observe/sessions/{SID}").text
    assert "GEHEIMER INHALT" not in client.get("/api/events").text


def test_metadata_capture_stores_no_texts(client: TestClient) -> None:
    _full_session(client, capture="metadata")
    _hook(
        client,
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_use_id": "t9",
            "tool_input": {"command": "curl -d 'kundendaten' https://intern.example"},
        },
        capture="metadata",
    )
    d = _detail(client)
    assert d["capture"] == "metadata"
    assert d["last_prompt"] is None
    assert d["last_message"] is None
    agents = {a["agent_id"]: a for a in d["agents"]}
    assert agents["agent-1"]["last_message"] is None
    calls = {c["tool_use_id"]: c for c in d["tool_calls"]}
    assert calls["t2"]["summary"] == "Explore"  # ohne Beschreibung
    assert calls["t3"]["summary"] == "/proj/logs"  # ohne Suchmuster
    assert calls["t3"]["error"] == "fehlgeschlagen"  # ohne Fehlertext
    assert calls["t9"]["summary"] == "curl …"  # nur Programmname
    assert calls["t1"]["summary"] == "/proj/app.py"  # Pfade sind Ablaufdaten


def test_secrets_redacted_in_full_capture(client: TestClient) -> None:
    fake = "ghp_" + "z" * 30
    _hook(client, {"hook_event_name": "UserPromptSubmit", "prompt": f"nutze {fake}"})
    _hook(
        client,
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_use_id": "b1",
            "tool_input": {"command": f"git push https://{fake}@github.com/x"},
        },
    )
    assert fake not in client.get(f"/api/observe/sessions/{SID}").text


def test_wrong_or_missing_token_rejected(client: TestClient) -> None:
    assert _hook(client, {"hook_event_name": "SessionStart"}, token="falsch") == 401
    assert _hook(client, {"hook_event_name": "SessionStart"}, token="") == 401
    assert client.get("/api/observe/sessions").json() == []


@pytest.mark.parametrize("account", ["petaFuel", "privat", "Konto 2"])
def test_two_accounts_are_kept_apart(client: TestClient, account: str) -> None:
    token = client.app.state.hook_token  # type: ignore[attr-defined]
    for sid in ("s-privat", "s-firma"):
        label = "privat" if sid == "s-privat" else account
        client.post(
            URL,
            json={"session_id": sid, "hook_event_name": "SessionStart"},
            headers={"X-AICC-Hook-Token": token, "X-AICC-Account": label},
        )
    sessions = {s["id"]: s["account_label"] for s in client.get("/api/observe/sessions").json()}
    assert sessions["s-privat"] == "privat"
    assert sessions["s-firma"] == account


def test_invalid_account_label_rejected(client: TestClient) -> None:
    assert _hook(client, {"hook_event_name": "SessionStart"}, account="<script>") == 422


def test_events_out_of_order_are_tolerated(client: TestClient) -> None:
    # Hooks während laufender Sitzung installiert: PostToolUse ohne vorheriges PreToolUse/SessionStart.
    assert (
        _hook(
            client,
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Edit",
                "tool_use_id": "x1",
                "tool_input": {"file_path": "/a.py"},
                "duration_ms": 3,
            },
        )
        == 204
    )
    d = _detail(client)
    assert d["tool_calls"][0]["status"] == "succeeded"
    assert d["tool_count"] == 1


def test_duplicate_pre_tool_use_counted_once(client: TestClient) -> None:
    for _ in range(2):
        _hook(
            client,
            {
                "hook_event_name": "PreToolUse",
                "tool_name": "Read",
                "tool_use_id": "d1",
                "tool_input": {"file_path": "/a"},
            },
        )
    assert _detail(client)["tool_count"] == 1


def test_permission_wait_and_session_end(client: TestClient) -> None:
    _hook(
        client,
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_use_id": "p1",
            "tool_input": {"command": "rm -rf build"},
        },
    )
    _hook(
        client,
        {
            "hook_event_name": "Notification",
            "notification_type": "permission_prompt",
            "message": "Claude needs your permission",
        },
    )
    waiting = _detail(client)
    assert waiting["status"] == "waiting_user"
    assert {a["agent_id"]: a["status"] for a in waiting["agents"]}["main"] == "waiting_user"
    _hook(client, {"hook_event_name": "SessionEnd", "reason": "prompt_input_exit"})
    d = _detail(client)
    assert d["status"] == "ended"
    assert d["end_reason"] == "prompt_input_exit"
    assert d["tool_calls"][0]["status"] == "unknown"  # Ende des Werkzeugs nie gemeldet – nicht geraten
    assert all(a["status"] == "ended" for a in d["agents"])


def test_stop_failure_marks_error(client: TestClient) -> None:
    _hook(client, {"hook_event_name": "StopFailure", "error": "rate_limit", "error_details": "429"})
    d = _detail(client)
    assert d["status"] == "error"
    assert "rate_limit" in d["status_detail"]


def test_unknown_event_is_recorded_without_failing(client: TestClient) -> None:
    assert _hook(client, {"hook_event_name": "PreCompact", "trigger": "auto"}) == 204
    types = [e["type"] for e in client.get("/api/events").json()]
    assert "observed.PreCompact" in types


def test_missing_event_name_rejected(client: TestClient) -> None:
    assert _hook(client, {}) == 422


def test_response_body_is_empty(client: TestClient) -> None:
    """Claude Code wertet einen Antworttext aus – er muss leer sein."""
    r = client.post(
        URL,
        json={"session_id": SID, "hook_event_name": "Stop"},
        headers={"X-AICC-Hook-Token": client.app.state.hook_token},
    )  # type: ignore[attr-defined]
    assert r.status_code == 204
    assert r.content == b""


def test_live_event_is_pushed(client: TestClient) -> None:
    with client.websocket_connect("ws://127.0.0.1/ws/events") as ws:
        assert ws.receive_json()["type"] == "stream.ready"
        _hook(client, {"hook_event_name": "SubagentStart", "agent_id": "a9", "agent_type": "Plan"})
        ev = ws.receive_json()
        assert ev["type"] == "observed.SubagentStart"
        assert ev["data"]["agent_type"] == "Plan"
        assert ev["data"]["account"] == "privat"


def test_token_file_created_once(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from aicc.services.observe import load_or_create_token

    path = tmp_path / "t" / "hook_token"
    first = load_or_create_token(str(path))
    assert len(first) >= 32
    assert load_or_create_token(str(path)) == first
