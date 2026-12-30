"""Desktop-Start: Monitorwahl, Browser-Aufruf, Auslieferung der Oberfläche durch das Backend."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aicc import desktop
from aicc.config import Settings
from aicc.desktop import Monitor, browser_args, pick_monitor
from aicc.main import create_app
from tests.conftest import BASE_URL, CLIENT_HEADERS, migrate_db


def mon(left: int, width: int = 1920, primary: bool = False) -> Monitor:
    return Monitor(left, 0, left + width, 1080, left, 0, left + width, 1040, primary)


# Typische Anordnungen: linker Monitor mit negativer x-Position (Hauptmonitor rechts davon)
SETUP = [mon(0, primary=True), mon(-2560, 2560), mon(1920)]


@pytest.mark.parametrize(
    ("choice", "left"),
    [("left", -2560), ("right", 1920), ("primary", 0), ("0", -2560), ("1", 0), ("9", 1920)],
)
def test_pick_monitor(choice: str, left: int) -> None:
    chosen = pick_monitor(SETUP, choice)
    assert chosen is not None and chosen.left == left


def test_pick_monitor_without_monitors() -> None:
    assert pick_monitor([], "left") is None


def test_browser_args_place_window_on_work_area(tmp_path: Path) -> None:
    args = browser_args("msedge.exe", "http://127.0.0.1:8765/", tmp_path, SETUP[1])
    assert args[0] == "msedge.exe"
    assert "--app=http://127.0.0.1:8765/" in args
    assert f"--user-data-dir={tmp_path}" in args  # eigenes Profil, normaler Browser bleibt unberührt
    assert "--window-position=-2560,0" in args and "--window-size=2560,1040" in args
    assert not [a for a in browser_args("x", "u", tmp_path, None) if a.startswith("--window-")]


def test_monitor_setting_is_validated() -> None:
    assert Settings(desktop_monitor="right").desktop_monitor == "right"
    with pytest.raises(ValueError, match="desktop_monitor"):
        Settings(desktop_monitor="links; rm")


def test_list_monitors_is_empty_outside_windows() -> None:
    if desktop.sys.platform != "win32":
        assert desktop.list_monitors() == []


# ------------------------------------------------------------------ Oberfläche über das Backend
@pytest.fixture
def ui_client(tmp_path: Path) -> Iterator[TestClient]:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<title>AI Command Center</title>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    migrate_db(f"sqlite:///{tmp_path / 'ui.db'}")
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'ui.db'}",
        runs_dir=str(tmp_path / "runs"),
        hook_token_file=str(tmp_path / "token"),
        worktrees_dir=str(tmp_path / "wt"),
        frontend_dist=str(dist),
        log_json=False,
    )
    with TestClient(create_app(settings), base_url=BASE_URL, headers=CLIENT_HEADERS) as c:
        yield c


def test_backend_serves_ui_with_spa_fallback(ui_client: TestClient) -> None:
    assert "AI Command Center" in ui_client.get("/").text
    assert "AI Command Center" in ui_client.get("/tasks/123").text  # Seitenpfad → index.html
    assert ui_client.get("/assets/app.js").text == "console.log(1)"
    assert ui_client.get("/assets/fehlt.js").status_code == 404  # Dateien nicht umbiegen
    assert ui_client.get("/api/health").json()["status"] == "ok"  # API hat Vorrang
    assert ui_client.get("/api/gibtsnicht").status_code == 404
    assert ui_client.app.state.ui_available is True  # type: ignore[attr-defined]


def test_own_origin_may_write_foreign_may_not(ui_client: TestClient) -> None:
    body = {"name": "P", "path": str(Path.cwd())}
    own = ui_client.post("/api/projects", json=body, headers={"Origin": "http://127.0.0.1:8765"})
    assert own.status_code == 201, own.text
    foreign = ui_client.post(
        "/api/projects", json={**body, "name": "Q"}, headers={"Origin": "https://evil.example"}
    )
    assert foreign.status_code == 403


def test_without_build_no_ui(client: TestClient) -> None:
    assert client.app.state.ui_available is False  # type: ignore[attr-defined]
    assert client.get("/").status_code == 404


# ------------------------------------------------------------------ Start
def test_run_only_opens_window_when_backend_already_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[str] = []
    monkeypatch.setattr(desktop, "backend_running", lambda settings, timeout=1.5: True)
    monkeypatch.setattr(desktop, "open_window", lambda settings, url: opened.append(url) or "ok")
    settings = Settings(runs_dir=str(tmp_path / "runs"), hook_token_file=str(tmp_path / "t"))
    assert desktop.run(settings) == 0
    assert opened == ["http://127.0.0.1:8765/"]
    assert (tmp_path / "logs" / "desktop.log").exists()


def test_run_without_window_opens_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(desktop, "backend_running", lambda settings, timeout=1.5: True)
    monkeypatch.setattr(desktop, "open_window", lambda settings, url: opened.append(url) or "ok")
    settings = Settings(runs_dir=str(tmp_path / "runs"), hook_token_file=str(tmp_path / "t"))
    assert desktop.run(settings, show_window=False) == 0
    assert opened == []


def test_run_refuses_without_built_ui(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop, "backend_running", lambda settings, timeout=1.5: False)
    migrate_db(f"sqlite:///{tmp_path / 'd.db'}")
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'd.db'}",
        runs_dir=str(tmp_path / "runs"),
        hook_token_file=str(tmp_path / "t"),
        frontend_dist=str(tmp_path / "fehlt"),
    )
    assert desktop.run(settings) == 2


def test_backend_running_false_on_free_port() -> None:
    assert desktop.backend_running(Settings(port=1), timeout=0.5) is False


# ------------------------------------------------------------------ Beenden
def test_shutdown_only_in_desktop_app(client: TestClient) -> None:
    assert client.get("/api/health").json()["desktop"] is False
    r = client.post("/api/system/shutdown")
    assert r.status_code == 409 and "Desktop-App" in r.json()["detail"]
    calls: list[int] = []
    client.app.state.shutdown = lambda: calls.append(1)  # type: ignore[attr-defined]
    assert client.get("/api/health").json()["desktop"] is True
    r = client.post("/api/system/shutdown")
    assert r.status_code == 202 and calls == [1]
    assert "system.shutdown" in [e["type"] for e in client.get("/api/events").json()]


def test_desktop_run_starts_real_server_and_stops_on_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Echter Server auf freiem Port: Fenster öffnen (ersetzt) → „Beenden“ → run() kehrt zurück."""
    import socket
    import urllib.request

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<title>AI Command Center</title>", encoding="utf-8")
    migrate_db(f"sqlite:///{tmp_path / 'd.db'}")
    settings = Settings(
        port=port,
        database_url=f"sqlite:///{tmp_path / 'd.db'}",
        runs_dir=str(tmp_path / "runs"),
        hook_token_file=str(tmp_path / "t"),
        worktrees_dir=str(tmp_path / "wt"),
        frontend_dist=str(dist),
        log_json=False,
    )
    seen: dict[str, object] = {}

    def fake_open(s: Settings, url: str) -> str:
        with urllib.request.urlopen(url + "api/health", timeout=5) as resp:  # noqa: S310
            seen["health"] = resp.read().decode()
        with urllib.request.urlopen(url, timeout=5) as resp:  # noqa: S310
            seen["ui"] = resp.read().decode()
        req = urllib.request.Request(  # noqa: S310 - feste lokale Testadresse
            url + "api/system/shutdown", method="POST", headers={"X-AICC-Client": "test"}
        )
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
            seen["shutdown"] = resp.status
        return "ok"

    monkeypatch.setattr(desktop, "open_window", fake_open)
    assert desktop.run(settings) == 0
    assert '"desktop":true' in str(seen["health"]).replace(" ", "")
    assert "AI Command Center" in str(seen["ui"])
    assert seen["shutdown"] == 202
    assert desktop.backend_running(settings, timeout=0.5) is False


def test_desktop_shutdown_is_bounded_when_a_request_never_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Eine nie endende Anfrage darf das Beenden nicht ewig aufhalten (sonst bleibt die Sperre belegt)."""
    import asyncio
    import socket
    import threading
    import urllib.request

    from aicc import main

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<title>AI Command Center</title>", encoding="utf-8")
    migrate_db(f"sqlite:///{tmp_path / 'd.db'}")
    settings = Settings(
        port=port,
        database_url=f"sqlite:///{tmp_path / 'd.db'}",
        runs_dir=str(tmp_path / "runs"),
        hook_token_file=str(tmp_path / "t"),
        worktrees_dir=str(tmp_path / "wt"),
        frontend_dist=str(dist),
        log_json=False,
    )
    real_create_app = main.create_app

    def create_app_with_hang(s: Settings):  # type: ignore[no-untyped-def]
        app = real_create_app(s)

        async def hang() -> None:
            await asyncio.sleep(3600)

        app.add_api_route("/api/test-hang", hang)
        app.router.routes.insert(0, app.router.routes.pop())  # vor die Oberfläche (Catch-all)
        return app

    hanging = socket.socket()

    def fake_open(s: Settings, url: str) -> str:
        hanging.connect(("127.0.0.1", port))
        hanging.sendall(f"GET /api/test-hang HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
        req = urllib.request.Request(  # noqa: S310 - feste lokale Testadresse
            url + "api/system/shutdown", method="POST", headers={"X-AICC-Client": "test"}
        )
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
            assert resp.status == 202
        return "ok"

    monkeypatch.setattr(main, "create_app", create_app_with_hang)
    monkeypatch.setattr(desktop, "open_window", fake_open)
    monkeypatch.setattr(desktop, "SHUTDOWN_TIMEOUT", 1)
    result: dict[str, int] = {}
    t = threading.Thread(target=lambda: result.setdefault("rc", desktop.run(settings)), daemon=True)
    t.start()
    t.join(15)
    hanging.close()
    assert not t.is_alive(), "run() hängt beim Beenden"
    assert result["rc"] == 0
    assert desktop.backend_running(settings, timeout=0.5) is False


def test_aborted_connection_does_not_close_the_port() -> None:
    """WinError 64 beim Annehmen darf nur diese Verbindung kosten, nicht den ganzen Port (ADR 0009)."""
    import asyncio
    import socket

    import uvicorn

    from aicc.config import SERVER_LOOP

    class FlakySocket(socket.socket):
        failures = 1

        def accept(self):  # type: ignore[no-untyped-def]
            if self.failures:
                self.failures -= 1
                raise OSError(64, "Der angegebene Netzwerkname ist nicht mehr verfügbar")
            return super().accept()

    factory = uvicorn.Config("aicc.main:app", loop=SERVER_LOOP).get_loop_factory()
    assert factory is not None
    loop = factory()
    errors: list[dict[str, object]] = []
    loop.set_exception_handler(lambda _loop, ctx: errors.append(ctx))

    async def scenario() -> bytes:
        async def handle(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.write(b"ok")
            writer.close()

        sock = FlakySocket()
        sock.bind(("127.0.0.1", 0))
        server = await asyncio.start_server(handle, sock=sock)
        reader, writer = await asyncio.open_connection(*sock.getsockname())
        data = await asyncio.wait_for(reader.read(), 5)
        writer.close()
        server.close()
        return data

    try:
        assert isinstance(loop, asyncio.SelectorEventLoop)
        assert loop.run_until_complete(scenario()) == b"ok"
        assert len(errors) == 1  # der Fehler ist wirklich aufgetreten
    finally:
        loop.close()


def test_both_start_commands_use_the_safe_loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    from aicc import __main__ as cli
    from aicc import main
    from aicc.config import SERVER_LOOP

    class Started(Exception):
        pass

    loops: list[object] = []

    def capture(*_args: object, **kwargs: object) -> None:
        loops.append(kwargs.get("loop"))
        raise Started

    monkeypatch.setattr(uvicorn, "Config", capture)
    monkeypatch.setattr(uvicorn, "run", capture)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("x", encoding="utf-8")
    url = f"sqlite:///{tmp_path / 'd.db'}"
    migrate_db(url)
    settings = Settings(
        port=1,
        database_url=url,
        runs_dir=str(tmp_path / "runs"),
        hook_token_file=str(tmp_path / "t"),
        frontend_dist=str(dist),
        log_json=False,
    )
    app = create_app(settings)
    monkeypatch.setattr(main, "create_app", lambda _settings: app)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(desktop, "backend_running", lambda *_a, **_k: False)
    with pytest.raises(Started):
        desktop.run(settings)
    with pytest.raises(Started):
        cli.main(["serve"])
    assert loops == [SERVER_LOOP, SERVER_LOOP]
