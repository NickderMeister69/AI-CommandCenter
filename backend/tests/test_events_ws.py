from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from aicc.api import routes
from tests.conftest import make_task


def test_websocket_receives_live_event(client: TestClient) -> None:
    with client.websocket_connect("ws://127.0.0.1/ws/events") as ws:
        assert ws.receive_json()["type"] == "stream.ready"
        task = make_task(client)
        ev = ws.receive_json()
        assert ev["type"] == "task.created"
        assert ev["task_id"] == task["id"]


def test_websocket_backlog_after_id(client: TestClient) -> None:
    make_task(client, title="a")
    make_task(client, title="b")
    with client.websocket_connect("ws://127.0.0.1/ws/events?after_id=1") as ws:
        ev = ws.receive_json()
        assert ev["id"] == 2
        ready = ws.receive_json()
        assert ready == {"type": "stream.ready", "data": {"last_id": 2}}


def test_websocket_backlog_skips_to_newest(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Mehr Ereignisse als die Nachlieferung fasst: die neuesten kommen, nicht die ältesten."""
    monkeypatch.setattr(routes, "WS_BACKLOG", 2)
    for title in "abc":
        make_task(client, title=title)
    with client.websocket_connect("ws://127.0.0.1/ws/events?after_id=0") as ws:
        assert [ws.receive_json()["id"], ws.receive_json()["id"]] == [2, 3]
        assert ws.receive_json() == {"type": "stream.ready", "data": {"last_id": 3}}


def test_rolled_back_change_produces_no_event(client: TestClient) -> None:
    before = len(client.get("/api/events").json())
    r = client.post("/api/tasks", json={"title": "x", "category": "other", "depends_on": ["fehlt"]})
    assert r.status_code == 404
    assert len(client.get("/api/events").json()) == before


def test_events_are_ordered_and_filterable(client: TestClient) -> None:
    t = make_task(client)
    make_task(client)
    ids = [e["id"] for e in client.get("/api/events").json()]
    assert ids == sorted(ids)
    only = client.get("/api/events", params={"task_id": t["id"]}).json()
    assert {e["task_id"] for e in only} == {t["id"]}
