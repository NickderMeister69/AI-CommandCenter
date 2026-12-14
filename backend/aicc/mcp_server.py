"""MCP-Server des AI Command Centers für Claude Code (stdio).

Claude Code startet ihn als lokalen Prozess (`claude mcp add … -- uv run … python -m aicc mcp`).
Er übersetzt Werkzeugaufrufe in Anfragen an das laufende Backend (Orchestrator-Zugang mit dem lokalen
Token). Damit kann Claude Code lokale Modelle als Agenten anlegen, Aufgaben delegieren, Ergebnisse
lesen, Nachrichten senden und Ergebnisse prüfen. Alles erscheint live im Command Center
(Agentennetz, Aufgaben, Nachrichten, Ereignisprotokoll).

Wichtig: stdout gehört dem MCP-Protokoll – Protokollausgaben gehen nach stderr.
"""

from __future__ import annotations

import asyncio
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from aicc.config import Settings, get_settings

INSTRUCTIONS = (
    "Werkzeuge des lokalen AI Command Centers. Damit delegierst du Teilaufgaben an Agenten – vor allem "
    "lokale Modelle (Ollama) – und siehst ihre Ergebnisse. Ablauf: status → (optional create_local_agent) → "
    "delegate_task → get_task → review_task. Lokale Modelle können keine Dateien lesen oder Programme "
    "ausführen: gib ihnen den nötigen Kontext im Aufgabentext mit. Prüfe ihre Ergebnisse, bevor du sie "
    "übernimmst. Keine Zugangsdaten oder Secrets in Aufgaben schreiben."
)


class BackendError(RuntimeError):
    pass


class Backend:
    """Schlanker HTTP-Client für das lokale Backend (nur Standardbibliothek)."""

    def __init__(self, settings: Settings) -> None:
        self.base = f"http://127.0.0.1:{settings.port}"
        token_file = Path(settings.hook_token_file)
        self.token = token_file.read_text(encoding="utf-8").strip() if token_file.is_file() else ""

    def call(self, method: str, path: str, body: dict[str, Any] | None = None, *, timeout: float = 30) -> Any:
        if not self.token:
            raise BackendError(
                "Kein Token gefunden – bitte das Command Center einmal starten (start.ps1), "
                "dann erneut versuchen."
            )
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(  # noqa: S310 - feste lokale http-Adresse
            self.base + path,
            data=data,
            method=method,
            headers={
                "Content-Type": "application/json",
                "X-AICC-Client": "mcp",
                "X-AICC-Orchestrator-Token": self.token,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            raise BackendError(error_message(exc.code, exc.read())) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise BackendError(
                "Das AI Command Center ist nicht erreichbar (127.0.0.1). Läuft es? "
                "Start: .\\scripts\\start.ps1"
            ) from exc
        return json.loads(raw) if raw else None


def error_message(code: int, body: bytes) -> str:
    """Fehlerantwort des Backends ({"detail", "reasons"}) als lesbarer Text für Claude Code."""
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    detail = data.get("detail")
    msg = detail if isinstance(detail, str) else f"HTTP {code}"
    reasons = data.get("reasons") or []
    return msg + (f" ({'; '.join(map(str, reasons))})" if reasons else "")


def _agent_view(a: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": a["id"],
        "name": a["name"],
        "adapter": a["adapter_type"],
        "model": a.get("model"),
        "status": a["status"],
        "status_reason": a.get("status_reason"),
        "enabled": a["enabled"],
        "capabilities": a.get("capabilities", []),
        "can_run": a.get("adapter_implemented", False) and a["enabled"],
    }


def build_server(backend: Backend | None = None) -> Any:
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError

    api = backend or Backend(get_settings())
    server = MCPServer(name="aicc", instructions=INSTRUCTIONS)

    async def call(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        try:
            return await asyncio.to_thread(api.call, method, path, body)
        except BackendError as exc:  # verständliche Meldung an Claude Code statt Stacktrace
            raise ToolError(str(exc)) from exc

    @server.tool(
        description="Überblick: alle Agenten mit Status, Freigabestufen je Kategorie (fehlende Kategorie = "
        "gesperrt) und offene Aufgaben."
    )
    async def status() -> dict[str, Any]:
        agents = await call("GET", "/api/agents")
        open_tasks = await call("GET", "/api/tasks")
        levels = {
            p["agent_id"]: {c["category"]: c["level"] for c in p["categories"] if c["level"] != "locked"}
            for p in await call("GET", "/api/benchmark/profiles")
        }
        return {
            "agents": [{**_agent_view(a), "freigaben": levels.get(a["id"], {})} for a in agents],
            "open_tasks": [
                {
                    "task_id": t["id"],
                    "title": t["title"],
                    "status": t["status"],
                    "agent_id": t["responsible_agent_id"],
                }
                for t in open_tasks
                if t["status"] not in {"succeeded", "failed", "cancelled"}
            ][:30],
        }

    @server.tool(
        description="Vor dem Verteilen aufrufen: empfiehlt nach gemessenen Daten decision=self (selbst "
        "erledigen), delegate (an agent), decompose (in parts Teilaufgaben; parallel = wie viele "
        "gleichzeitig sinnvoll) oder ask (erst Rückfrage). risk_level: low, medium, high, critical. "
        "complexity: simple, normal, complex. open_questions: was vor Beginn unklar ist. "
        "Sicherheitsrelevantes mit risk_level high melden. model_hint (local, sonnet, opus) und "
        "escalation_reasons sagen, mit welchem Modell du selbst oder deine Unteragenten arbeiten (ADR 0030): "
        "opus nur mit Grund, rein mechanische Teile (suchen, Tests laufen lassen) mit haiku. "
        "Abweichen nur mit Begründung."
    )
    async def route_task(
        category: str,
        risk_level: str = "low",
        complexity: str = "normal",
        parts: int = 1,
        open_questions: list[str] | None = None,
    ) -> dict[str, Any]:
        result: dict[str, Any] = await call(
            "POST",
            "/api/orchestrator/route",
            {
                "category": category,
                "risk_level": risk_level,
                "complexity": complexity,
                "parts": parts,
                "open_questions": open_questions or [],
            },
        )
        return result

    @server.tool(
        description="Legt eine gemeinsame Oberaufgabe an (Team-Bereich). Danach Teilaufgaben mit "
        "delegate_task(parent=task_id) an verschiedene Agenten geben: Sie sehen sich gegenseitig, können "
        "einander fragen (FRAGE an/ANTWORT an) und Erkenntnisse teilen; Rückfragen starten automatisch "
        "einen Lauf beim Gefragten (begrenzt). get_task auf die Oberaufgabe zeigt Teilaufgaben und Austausch."
        " "
        "complexity (simple|normal|complex) stuft den Bereich ein; ohne Angabe gilt er als complex, "
        "Teilaufgaben brauchen dann complex und Agenten mit mindestens `review`."
    )
    async def create_team_task(
        title: str,
        description: str = "",
        category: str = "research",
        risk_level: str = "low",
        complexity: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "title": title,
            "description": description,
            "category": category,
            "risk_level": risk_level,
        }
        if complexity is not None:
            body["complexity"] = complexity
        result: dict[str, Any] = await call("POST", "/api/orchestrator/team-tasks", body)
        return result

    @server.tool(description="Installierte lokale Modelle (Ollama) mit Größe und Parametern.")
    async def list_local_models() -> dict[str, Any]:
        return {"models": await call("GET", "/api/adapters/ollama/models")}

    @server.tool(
        description="Legt ein lokales Modell (Ollama) als Agenten an. capabilities z. B. research, "
        "documentation, log_analysis. system_prompt beschreibt die Rolle. Prüft danach die Verbindung."
    )
    async def create_local_agent(
        name: str, model: str, capabilities: list[str] | None = None, system_prompt: str | None = None
    ) -> dict[str, Any]:
        agent = await call(
            "POST",
            "/api/orchestrator/agents",
            {
                "name": name,
                "model": model,
                "capabilities": capabilities or [],
                "system_prompt": system_prompt,
            },
        )
        checked = await call("POST", f"/api/agents/{agent['id']}/health", {})
        return _agent_view(checked)

    @server.tool(
        description="Delegiert eine Aufgabe an einen Agenten (Name oder ID) und startet den Lauf. "
        "wait_seconds (0–600): so lange auf das Ergebnis warten; danach mit get_task nachsehen. "
        "category: research, documentation, log_analysis, programming, debugging, architecture, testing, "
        "automation, other. Bei Agenten, die in einem Ordner arbeiten, project angeben. Für gesperrte "
        "Kategorien (siehe status → freigaben) wird die Delegation abgelehnt. Pflicht: risk_level (low, "
        "medium, high, critical) und complexity (simple, normal, complex) – hohes/kritisches Risiko oder "
        "complex verlangt mindestens Stufe review, sonst wird abgelehnt. parent: task_id einer "
        "Oberaufgabe aus create_team_task – dann sehen sich die Agenten als Team und können einander "
        "Fragen stellen."
    )
    async def delegate_task(
        agent: str,
        title: str,
        description: str,
        risk_level: str,
        complexity: str,
        category: str = "research",
        reason: str = "Von Claude Code delegiert",
        project: str | None = None,
        wait_seconds: int = 120,
        parent: str | None = None,
    ) -> dict[str, Any]:
        data = await call(
            "POST",
            "/api/orchestrator/tasks",
            {
                "agent": agent,
                "title": title,
                "description": description,
                "category": category,
                "risk_level": risk_level,
                "complexity": complexity,
                "reason": reason,
                "project": project,
                "start": True,
                "parent": parent,
            },
        )
        return await _wait(data["task_id"], max(0, min(600, wait_seconds)), data)

    async def _wait(task_id: str, seconds: int, data: dict[str, Any]) -> dict[str, Any]:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            run = data.get("last_run") or {}
            if run and run.get("status") not in {"queued", "running"}:
                break
            await asyncio.sleep(1.0)
            data = await call("GET", f"/api/orchestrator/tasks/{task_id}")
        run = data.get("last_run") or {}
        if run.get("status") in {"queued", "running"}:
            data["hint"] = "Lauf noch nicht fertig – später mit get_task nachsehen."
        return data

    @server.tool(description="Status, Ergebnis, letzter Lauf und letzte Nachrichten einer Aufgabe.")
    async def get_task(task_id: str, wait_seconds: int = 0) -> dict[str, Any]:
        data = await call("GET", f"/api/orchestrator/tasks/{task_id}")
        return await _wait(task_id, max(0, min(600, wait_seconds)), data) if wait_seconds else data

    @server.tool(
        description="Sendet eine Nachricht zu einer Aufgabe – an einen Agenten (to_agent) oder ans Team. "
        "Der Agent erhält sie beim nächsten Lauf (start_run)."
    )
    async def send_message(task_id: str, content: str, to_agent: str | None = None) -> dict[str, Any]:
        msg = await call(
            "POST", f"/api/orchestrator/tasks/{task_id}/messages", {"content": content, "to_agent": to_agent}
        )
        return {"task_id": task_id, "message_id": msg["id"], "status": msg["status"]}

    @server.tool(description="Startet einen weiteren Lauf einer Aufgabe (z. B. nach einer Nachricht).")
    async def start_run(task_id: str, wait_seconds: int = 120) -> dict[str, Any]:
        data = await call("POST", f"/api/orchestrator/tasks/{task_id}/runs", {})
        return await _wait(task_id, max(0, min(600, wait_seconds)), data)

    @server.tool(
        description="Prüft das Ergebnis einer Aufgabe im Status in_review. accepted=true schließt über "
        "das Qualitätsgate ab (gate_reasons nennt Hindernisse), false schickt sie in Nacharbeit. "
        "notes: Begründung."
    )
    async def review_task(task_id: str, accepted: bool, notes: str) -> dict[str, Any]:
        result: dict[str, Any] = await call(
            "POST", f"/api/orchestrator/tasks/{task_id}/review", {"accepted": accepted, "notes": notes}
        )
        return result

    @server.tool(
        description="Fragt beim Benutzer eine Freigabe an: action=worktree.merge übernimmt die Änderungen "
        "aus dem Git-Worktree der Aufgabe in das Projekt (nur bei erfolgreich abgeschlossener Aufgabe), "
        "action=worktree.discard verwirft sie. Entscheiden kann nur der Benutzer im Command Center."
    )
    async def request_approval(task_id: str, action: str, reason: str) -> dict[str, Any]:
        result: dict[str, Any] = await call(
            "POST", f"/api/orchestrator/tasks/{task_id}/approvals", {"action": action, "reason": reason}
        )
        return {
            "approval_id": result["id"],
            "status": result["status"],
            "hint": "Wartet auf die Entscheidung des Benutzers im Command Center.",
        }

    return server


def run_stdio() -> None:
    build_server().run("stdio")
