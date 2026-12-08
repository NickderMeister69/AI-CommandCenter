from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from aicc.config import Settings
from aicc.main import create_app
from tests.conftest import BASE_URL


@pytest.fixture
def raw(settings: Settings):
    # Ohne Client-Header – simuliert eine fremde Webseite bzw. ein unbekanntes Programm.
    with TestClient(create_app(settings), base_url=BASE_URL) as c:
        yield c


def test_write_without_client_header_rejected(raw: TestClient) -> None:
    r = raw.post("/api/tasks", json={"title": "x", "category": "other"})
    assert r.status_code == 403
    assert raw.get("/api/tasks").json() == []


def test_read_without_header_allowed(raw: TestClient) -> None:
    assert raw.get("/api/health").status_code == 200


def test_foreign_origin_rejected_even_with_header(raw: TestClient) -> None:
    r = raw.post(
        "/api/tasks",
        json={"title": "x", "category": "other"},
        headers={"X-AICC-Client": "x", "Origin": "https://evil.example"},
    )
    assert r.status_code == 403


def test_allowed_origin_with_header_accepted(raw: TestClient) -> None:
    r = raw.post(
        "/api/tasks",
        json={"title": "x", "category": "other"},
        headers={"X-AICC-Client": "web", "Origin": "http://127.0.0.1:5173"},
    )
    assert r.status_code == 201


@pytest.mark.parametrize("host", ["evil.example", "192.168.1.5", "testserver"])
def test_foreign_host_rejected(raw: TestClient, host: str) -> None:
    assert raw.get("/api/health", headers={"Host": host}).status_code == 421


def test_preflight_for_foreign_origin_not_allowed(raw: TestClient) -> None:
    r = raw.options(
        "/api/tasks",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-aicc-client,content-type",
        },
    )
    assert "access-control-allow-origin" not in r.headers


def test_websocket_foreign_origin_rejected(raw: TestClient) -> None:
    with (
        pytest.raises(WebSocketDisconnect),
        raw.websocket_connect("ws://127.0.0.1/ws/events", headers={"Origin": "https://evil.example"}) as ws,
    ):
        ws.receive_json()


def test_websocket_allowed_origin(raw: TestClient) -> None:
    with raw.websocket_connect("ws://127.0.0.1/ws/events", headers={"Origin": "http://localhost:5173"}) as ws:
        assert ws.receive_json()["type"] == "stream.ready"
