"""Schutz der lokalen API vor Zugriffen fremder Webseiten.

Das Backend lauscht nur auf 127.0.0.1, aber jede im Browser geöffnete Webseite kann Anfragen an
127.0.0.1 schicken. Weil das Backend Prozesse startet, wird das abgewehrt durch:

1. Host-Prüfung (gegen DNS-Rebinding): nur `127.0.0.1`, `localhost`, `[::1]`.
2. Pflicht-Header für schreibende Anfragen (`X-AICC-Client`): Ein fremder Origin kann diesen Header
   nur nach einem CORS-Preflight senden – und der wird für fremde Origins abgelehnt.
3. Origin-Prüfung beim WebSocket-Aufbau.
"""

from __future__ import annotations

from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

CLIENT_HEADER = "x-aicc-client"
ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]", "::1"})
_UNSAFE = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _host_without_port(host: str) -> str:
    if host.startswith("["):  # IPv6 [::1]:8765
        return host.split("]")[0] + "]"
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


class LocalOnlyMiddleware:
    def __init__(self, app: ASGIApp, allowed_origins: list[str]) -> None:
        self.app = app
        self.allowed_origins = frozenset(allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        host = _host_without_port(headers.get("host", ""))
        if host not in ALLOWED_HOSTS:
            await self._reject(scope, receive, send, 421, "Unzulässiger Host – nur lokaler Zugriff erlaubt.")
            return

        origin = headers.get("origin")
        if scope["type"] == "websocket":
            if origin is not None and origin not in self.allowed_origins:
                await self._reject(scope, receive, send, 403, "WebSocket von fremdem Origin abgelehnt.")
                return
        elif scope.get("method") in _UNSAFE:
            if origin is not None and origin not in self.allowed_origins:
                await self._reject(scope, receive, send, 403, "Anfrage von fremdem Origin abgelehnt.")
                return
            if CLIENT_HEADER not in headers:
                await self._reject(
                    scope, receive, send, 403, f"Header {CLIENT_HEADER} fehlt (Schutz vor fremden Webseiten)."
                )
                return
        await self.app(scope, receive, send)

    @staticmethod
    async def _reject(scope: Scope, receive: Receive, send: Send, status: int, detail: str) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008, "reason": detail[:120]})
            return
        response: Response = JSONResponse({"detail": detail, "reasons": []}, status_code=status)
        await response(scope, receive, send)
