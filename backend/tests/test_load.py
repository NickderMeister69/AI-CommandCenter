"""Auslastung und Durchsatz je Agent (GET /api/network/stats) – nur aus gemessenen Zeiten."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from aicc.services.load import busy_share
from tests.conftest import grant

T0 = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def _m(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def test_busy_share_merges_overlaps_and_clips_to_window() -> None:
    window = (_m(0), _m(60))
    assert busy_share([], *window) == 0.0
    assert busy_share([(_m(0), _m(30))], *window) == 0.5
    assert busy_share([(_m(0), _m(30)), (_m(15), _m(45))], *window) == 0.75  # Überlappung zählt einmal
    assert busy_share([(_m(-30), _m(6)), (_m(54), _m(90))], *window) == 0.2  # außerhalb abgeschnitten


def test_network_stats_for_agent_with_runs(client: TestClient) -> None:
    import time

    from tests.test_ollama import FakeOllama, _agent

    fake = FakeOllama()
    try:
        fake.delay = 0.1  # messbare Dauer
        agent = _agent(client, fake)
        r = client.post(
            "/api/tasks", json={"title": "t", "description": "d", "category": "research", "risk_level": "low"}
        )
        task_id = r.json()["id"]
        grant(client, agent, "research")
        client.post(f"/api/tasks/{task_id}/assignments", json={"agent_id": agent["id"], "reason": "Test"})
        assert client.post(f"/api/tasks/{task_id}/runs", json={}).status_code in {201, 202}
        client.app.state.runner.wait_idle(20)  # type: ignore[attr-defined]
        time.sleep(0.1)
        stats = client.get("/api/network/stats").json()
    finally:
        fake.close()
    s = stats["agents"][agent["id"]]
    assert s["runs"] == 1 and s["succeeded"] == 1 and s["active"] == 0
    assert 0 <= s["load"] < 0.01  # Lauf dauerte Millisekunden – von 60 Minuten
    assert s["output_tokens"] > 0 and s["tokens_per_s"] is not None
    assert stats["observed"] == {}
