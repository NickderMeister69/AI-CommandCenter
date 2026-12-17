"""WebSocket-Ereignisstrom: Trennung und Shutdown dürfen nicht hängen.

Der Handler wartet auf neue Ereignisse; Client-Trennung und Server-Shutdown muss er trotzdem sofort bemerken.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any, cast

import pytest
import uvicorn
from fastapi import WebSocket
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import ClientConnection, connect

from aicc.api.routes import events_stream
from aicc.config import Settings
from aicc.main import create_app
from aicc.services.events import EventHub

SHUTDOWN_LIMIT_S = 5.0


def _wait_until(cond: Callable[[], bool], timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class LiveServer:
    """Echter Uvicorn-Server in einem Thread (wie im Betrieb, nicht der TestClient)."""

    def __init__(self, settings: Settings) -> None:
        self.app = create_app(settings)
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=0, log_config=None))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.clients = contextlib.ExitStack()

    @property
    def hub(self) -> EventHub:
        return cast(EventHub, self.app.state.hub)

    @property
    def port(self) -> int:
        return int(self.server.servers[0].sockets[0].getsockname()[1])

    def start(self) -> None:
        self.thread.start()
        assert _wait_until(lambda: self.server.started, 10), "Server startet nicht"

    def connect(self) -> ClientConnection:
        url = f"ws://127.0.0.1:{self.port}/ws/events"
        ws = self.clients.enter_context(connect(url, open_timeout=5, close_timeout=2))
        assert _recv(ws)["type"] == "stream.ready"
        return ws

    def stop(self) -> float:
        """Fährt herunter wie Strg+C, liefert die Dauer. Hängt er, wird hart beendet (Test schlägt fehl)."""
        started = time.monotonic()
        self.server.should_exit = True
        self.thread.join(SHUTDOWN_LIMIT_S * 2)
        duration = time.monotonic() - started
        if self.thread.is_alive():
            self.server.force_exit = True
            self.thread.join(10)
        return duration


def _recv(ws: ClientConnection) -> dict[str, Any]:
    import json

    return cast(dict[str, Any], json.loads(ws.recv(timeout=5)))


@pytest.fixture
def live(settings: Settings) -> Iterator[LiveServer]:
    server = LiveServer(settings)
    server.start()
    try:
        yield server
    finally:
        if server.thread.is_alive():
            server.stop()
        with contextlib.suppress(Exception):
            server.clients.close()


def test_regular_client_close_unsubscribes(live: LiveServer) -> None:
    ws = live.connect()
    assert live.hub.subscriber_count == 1
    ws.close()
    assert _wait_until(lambda: live.hub.subscriber_count == 0), "Abo bleibt nach regulärem Schließen bestehen"
    assert live.stop() < SHUTDOWN_LIMIT_S


def test_abrupt_disconnect_while_waiting_unsubscribes(live: LiveServer) -> None:
    """Verbindung bricht ab (ohne Close-Handshake), während der Handler auf ein Ereignis wartet."""
    ws = live.connect()
    ws.socket.close()
    assert _wait_until(lambda: live.hub.subscriber_count == 0), "Abgebrochene Verbindung wird nicht bemerkt"
    with contextlib.suppress(Exception):
        ws.close()
    assert live.stop() < SHUTDOWN_LIMIT_S


def test_shutdown_with_open_websocket_is_fast(live: LiveServer) -> None:
    ws = live.connect()
    duration = live.stop()
    assert duration < SHUTDOWN_LIMIT_S, f"Shutdown dauerte {duration:.1f} s"
    with pytest.raises(ConnectionClosed):
        ws.recv(timeout=2)


def test_shutdown_with_several_clients(live: LiveServer) -> None:
    clients = [live.connect() for _ in range(3)]
    assert live.hub.subscriber_count == 3
    live.hub.publish({"id": 10**9, "type": "test.ping", "data": {}})
    for ws in clients:
        assert _recv(ws)["type"] == "test.ping"  # Semantik unverändert: alle erhalten das Ereignis
    clients[0].close()
    assert _wait_until(lambda: live.hub.subscriber_count == 2)
    duration = live.stop()
    assert duration < SHUTDOWN_LIMIT_S, f"Shutdown dauerte {duration:.1f} s"
    for ws in clients[1:]:
        with pytest.raises(ConnectionClosed):
            ws.recv(timeout=2)


# ------------------------------------------------------------------ Handler direkt: keine verwaisten Tasks
class FakeWebSocket:
    def __init__(self, hub: EventHub) -> None:
        self.app = SimpleNamespace(state=SimpleNamespace(hub=hub))
        self.incoming: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.sent: list[dict[str, Any]] = []
        self.closed = False

    async def accept(self) -> None:
        pass

    async def receive(self) -> dict[str, Any]:
        return await self.incoming.get()

    async def send_json(self, data: dict[str, Any]) -> None:
        self.sent.append(data)

    async def close(self) -> None:
        self.closed = True


async def _run_until_ready(hub: EventHub) -> tuple[FakeWebSocket, asyncio.Task[None]]:
    ws = FakeWebSocket(hub)
    handler = asyncio.create_task(events_stream(cast(WebSocket, ws)))
    for _ in range(100):
        if ws.sent:
            break
        await asyncio.sleep(0.01)
    assert ws.sent == [{"type": "stream.ready", "data": {"last_id": 0}}]
    return ws, handler


def test_handler_leaves_no_tasks_after_disconnect() -> None:
    async def scenario() -> None:
        hub = EventHub()
        hub.bind_loop(asyncio.get_running_loop())
        ws, handler = await _run_until_ready(hub)
        hub.publish({"id": 1, "type": "x", "data": {}})
        await asyncio.sleep(0.05)
        assert ws.sent[-1]["type"] == "x"
        await ws.incoming.put({"type": "websocket.disconnect", "code": 1001})
        done, _ = await asyncio.wait({handler}, timeout=2)
        assert handler in done, "Handler bemerkt die Trennung nicht"
        assert handler.exception() is None
        assert hub.subscriber_count == 0
        assert asyncio.all_tasks() == {asyncio.current_task()}, "verwaiste Hintergrundtasks"

    asyncio.run(scenario())


def test_handler_leaves_no_tasks_when_cancelled() -> None:
    """Hartes Abbrechen (z. B. erzwungener Shutdown): Aufräumen trotzdem vollständig."""

    async def scenario() -> None:
        hub = EventHub()
        hub.bind_loop(asyncio.get_running_loop())
        _, handler = await _run_until_ready(hub)
        handler.cancel()
        done, _ = await asyncio.wait({handler}, timeout=2)
        assert handler in done
        assert handler.cancelled(), "Abbruch wird weitergereicht, nicht verschluckt"
        assert hub.subscriber_count == 0
        assert asyncio.all_tasks() == {asyncio.current_task()}, "verwaiste Hintergrundtasks"

    asyncio.run(scenario())


def test_handler_survives_disconnect_parallel_to_event() -> None:
    """Ereignis und Trennung im selben Moment: Handler endet sauber, keine verwaisten Tasks."""

    async def scenario() -> None:
        hub = EventHub()
        hub.bind_loop(asyncio.get_running_loop())
        ws, handler = await _run_until_ready(hub)
        hub.publish({"id": 1, "type": "x", "data": {}})
        await ws.incoming.put({"type": "websocket.disconnect", "code": 1001})
        done, _ = await asyncio.wait({handler}, timeout=2)
        assert handler in done
        assert handler.exception() is None
        assert hub.subscriber_count == 0
        assert asyncio.all_tasks() == {asyncio.current_task()}

    asyncio.run(scenario())


# ------------------------------------------------------------------ Lifespan (R1: F1, F2, F4)
def _spy_shutdown(app: Any, monkeypatch: pytest.MonkeyPatch, runner_shutdown: Callable[[], Any]) -> list[str]:
    calls: list[str] = []

    def runner_stop(*_: Any, **__: Any) -> list[str]:
        calls.append("runner")
        runner_shutdown()
        return []

    monkeypatch.setattr(app.state.runner, "shutdown", runner_stop)
    monkeypatch.setattr(app.state.engine, "dispose", lambda *_, **__: calls.append("engine"))
    return calls


def test_lifespan_cleans_up_when_body_raises(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = settings.model_copy(update={"agent_health_interval_s": 3600})  # Schleife läuft → muss enden
    app = create_app(settings)
    calls = _spy_shutdown(app, monkeypatch, lambda: None)

    async def scenario() -> None:
        with pytest.raises(RuntimeError, match="boom"):
            async with app.router.lifespan_context(app):
                raise RuntimeError("boom")
        assert asyncio.all_tasks() == {asyncio.current_task()}, "Überwachungsschleifen laufen weiter"

    asyncio.run(scenario())
    assert calls == ["runner", "engine"]


def test_lifespan_still_disposes_engine_when_runner_shutdown_fails(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(settings)

    def fail() -> None:
        raise OSError("kaputt")

    calls = _spy_shutdown(app, monkeypatch, fail)

    async def scenario() -> None:
        async with app.router.lifespan_context(app):
            pass

    asyncio.run(scenario())
    assert calls == ["runner", "engine"]


def test_blocking_runner_shutdown_keeps_event_loop_responsive(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(settings)
    _spy_shutdown(app, monkeypatch, lambda: time.sleep(1.0))
    ticks = 0

    async def scenario() -> None:
        nonlocal ticks

        async def ticker() -> None:
            nonlocal ticks
            while True:
                await asyncio.sleep(0.05)
                ticks += 1

        async with app.router.lifespan_context(app):
            t = asyncio.create_task(ticker())
        await asyncio.sleep(0)  # Lifespan ist beendet; Ticker lief währenddessen
        t.cancel()

    asyncio.run(scenario())
    assert ticks >= 10, f"Ereignisschleife stand während des Runner-Shutdowns ({ticks} Ticks)"


# ------------------------------------------------------------------ `aicc serve` (R1: F3)
def test_serve_passes_graceful_shutdown_timeout(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    from aicc import __main__ as cli
    from aicc.config import SHUTDOWN_TIMEOUT

    seen: dict[str, Any] = {}
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    assert cli.main(["serve"]) == 0
    assert seen["timeout_graceful_shutdown"] == SHUTDOWN_TIMEOUT
