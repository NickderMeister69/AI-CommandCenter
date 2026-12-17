"""FastAPI-Anwendung."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session, sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.types import Scope

from aicc import __version__
from aicc.api.routes import orch, router, ws_router
from aicc.api.security import LocalOnlyMiddleware
from aicc.config import RUNNER_SHUTDOWN_TIMEOUT, Settings, get_settings
from aicc.db import (
    SchemaError,
    SchemaLock,
    ensure_schema_current,
    lock_path,
    make_engine,
    make_session_factory,
    sqlite_path,
)
from aicc.runner.manager import RunManager
from aicc.services import agents, benchmark, claude_accounts, observe, team
from aicc.services.errors import ServiceError
from aicc.services.events import EventHub, install_publish_hooks

log = logging.getLogger(__name__)


class SpaFiles(StaticFiles):
    """Liefert die gebaute Oberfläche aus; unbekannte Seitenpfade (z. B. /tasks/123) bekommen index.html."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            path = path.replace("\\", "/")  # Starlette liefert unter Windows Backslash-Pfade
            if exc.status_code != 404 or path.startswith(("api/", "ws/")) or "." in path.rsplit("/", 1)[-1]:
                raise
            return await super().get_response("index.html", scope)


async def _every(
    session_factory: sessionmaker[Session], interval_s: int, job: Callable[[Session], object], what: str
) -> None:
    """Führt job sofort und dann alle interval_s Sekunden aus, z. B. die Agentenprüfung: so sind Agenten
    nach einem Neustart ohne Klick wieder bereit (auch wenn Ollama erst später startet)."""

    def _run() -> None:
        with session_factory() as session:
            job(session)

    while True:
        try:
            await asyncio.to_thread(_run)  # Prüfungen blockieren, daher außerhalb der Event-Loop
        except Exception:
            log.warning("%s im Hintergrund fehlgeschlagen", what, exc_info=True)
        await asyncio.sleep(interval_s)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    # ADR 0032: Schema nur prüfen, nie migrieren. Vor make_engine, das Datei und Ordner anlegen würde.
    ensure_schema_current(settings.database_url)
    db_file = sqlite_path(settings.database_url)
    engine = make_engine(settings.database_url)
    session_factory = make_session_factory(engine)
    hub = EventHub()
    install_publish_hooks(session_factory, hub)
    runner = RunManager(session_factory, settings)
    runner.after_run.append(lambda session: benchmark.advance(session, runner))
    runner.after_run.append(lambda session: team.advance(session, runner))
    hook_token = observe.load_or_create_token(settings.hook_token_file)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        hub.bind_loop(asyncio.get_running_loop())
        # Dieselbe Sperre wie `aicc migrate`: solange das Backend läuft, kann niemand migrieren.
        lock = SchemaLock.try_acquire(lock_path(db_file)) if db_file is not None else None
        if db_file is not None and lock is None:
            app.state.startup_locked = True
            app.state.startup_error = (
                f"Sperre {lock_path(db_file)} ist belegt – eine Migration oder ein anderes Backend läuft."
            )
            raise SchemaError(app.state.startup_error)
        try:
            ensure_schema_current(settings.database_url)  # erneut unter der Sperre
        except SchemaError as exc:
            app.state.startup_error = str(exc)
            if lock is not None:
                lock.release()
            raise
        try:
            async with _running(app):
                yield
        finally:
            if lock is not None:
                lock.release()

    @asynccontextmanager
    async def _running(app: FastAPI) -> AsyncIterator[None]:
        with session_factory() as session:
            interrupted = runner.recover_on_startup(session)
            reset = agents.reset_runtime_status_on_startup(session)
            observe.mark_stale_sessions(session)
            observe.purge_old(session, settings.observe_retention_days)
            benchmark.advance(session, runner)  # Warteschlange nach Neustart fortsetzen
        log.info(
            "Backend gestartet",
            extra={"version": __version__, "agents_reset": reset, "runs_interrupted": interrupted},
        )
        heartbeat = timedelta(minutes=settings.observe_heartbeat_timeout_min)
        loops = [
            asyncio.create_task(_every(session_factory, interval, job, what))
            for interval, job, what in (
                (settings.agent_health_interval_s, agents.recheck_unready, "Agentenprüfung"),
                (
                    settings.observe_watch_interval_s,
                    lambda s: observe.end_lost_sessions(s, heartbeat_timeout=heartbeat),
                    "Sitzungsüberwachung",
                ),
            )
            if interval
        ]
        try:
            yield
        finally:
            # Jeder Schritt einzeln abgesichert: ein Fehler darf die übrigen nicht überspringen lassen.
            for loop in loops:
                loop.cancel()
            await asyncio.gather(*loops, return_exceptions=True)
            try:
                # Thread, damit die Ereignisschleife beim Warten auf Läufe (bis 15 s) weiterläuft.
                await asyncio.to_thread(runner.shutdown, RUNNER_SHUTDOWN_TIMEOUT)
            except Exception:
                log.exception("Runner-Shutdown fehlgeschlagen")
            finally:
                engine.dispose()

    app = FastAPI(title="AI Command Center", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.startup_error = None  # Grund, falls der Start (Lifespan) verweigert wurde
    app.state.startup_locked = False  # True: verweigert, weil die Sperre belegt ist (Exitcode 4)
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.hub = hub
    app.state.runner = runner
    app.state.hook_token = hook_token
    app.state.claude_host = claude_accounts.SystemClaudeHost()
    app.state.auth_cache = claude_accounts.AuthCache()

    # Eigene Adresse zählt immer als zulässiger Origin (Oberfläche direkt vom Backend, Desktop-App)
    origins = [
        *settings.cors_origins,
        f"http://127.0.0.1:{settings.port}",
        f"http://localhost:{settings.port}",
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-AICC-Client"],
    )
    # Äußerste Schicht: lehnt fremde Hosts/Origins und schreibende Anfragen ohne Client-Header ab.
    app.add_middleware(LocalOnlyMiddleware, allowed_origins=origins)

    @app.exception_handler(ServiceError)
    async def _service_error(_request: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code, content={"detail": exc.message, "reasons": exc.details}
        )

    app.include_router(router)
    app.include_router(orch)
    app.include_router(ws_router)
    dist = Path(settings.frontend_dist)
    if (dist / "index.html").is_file():
        app.mount("/", SpaFiles(directory=dist, html=True), name="ui")
        app.state.ui_available = True
    else:
        app.state.ui_available = False
    return app
