"""Beobachtung von Claude-Code-Sitzungen über HTTP-Hooks.

Claude Code schickt bei konfigurierten Ereignissen das Hook-Eingabe-JSON per POST
(dokumentiert unter https://code.claude.com/docs/en/hooks). Dieses Modul verdichtet die Ereignisse
zu Sitzung → Agenten (Haupt-Agent + Subagenten) → Werkzeugaufrufe.

Grundsätze:
- **Datensparsam:** Gespeichert werden Abläufe, keine vollständigen Inhalte. Werkzeugausgaben
  (`tool_response`) und Dateiinhalte werden nie gespeichert. Texte (Eingaben, Antworten, Befehle)
  nur bei Erfassungsstufe „full“ – gekürzt und auf Secrets bereinigt.
- **Ehrlich:** Nur was Claude Code meldet, wird angezeigt. Dauer stammt aus `duration_ms` des Hooks
  (vom Anbieter gemeldet). Tokens liefern Hooks nicht – die kommen über OpenTelemetry
  (siehe services/telemetry.py) und werden über die session_id verknüpft.
- **Robust:** Ereignisse können in beliebiger Reihenfolge oder unvollständig ankommen (z. B. Hooks
  während einer laufenden Sitzung installiert). Fehlende Einträge werden angelegt, nichts wird erraten.
"""

from __future__ import annotations

import hmac
import json
import os
import re
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from aicc.domain.enums import ActorKind, CaptureLevel, ObservedStatus, ObservedToolStatus
from aicc.domain.paths import is_inside, path_key
from aicc.domain.secrets_guard import redact
from aicc.domain.session_state import STALE_AFTER as STALE_AFTER
from aicc.models import (
    ObservedAgent,
    ObservedApiRequest,
    ObservedDelegation,
    ObservedSession,
    ObservedToolCall,
    ObservedUsageDay,
    RoutingDecision,
    Task,
    utcnow,
)
from aicc.services import events, procwatch
from aicc.services.errors import ValidationFailedError

MAIN_AGENT = "main"
# Vom Backend erkannte Enden (kein SessionEnd erhalten). Meldet sich die Sitzung doch wieder, lebt sie weiter.
AUTO_END_REASONS = frozenset({"process_exited", "heartbeat_timeout"})
# SessionEnd mit unklarem Grund („other“) kommt auch mitten in laufenden Sitzungen (ADR 0024): folgt neue
# Aktivität derselben session_id, wird die Sitzung fortgesetzt. Andere Gründe (clear, logout) sind endgültig.
RESUMABLE_END_REASONS = frozenset({"other"})
# Nur Ereignisse, die neue Arbeit anzeigen – verspätete Abschlussmeldungen (Stop, PostToolUse, …) nicht.
_ACTIVITY_EVENTS = frozenset({"UserPromptSubmit", "PreToolUse", "SubagentStart", "PermissionRequest"})
_TEXT_LIMIT = 500
_SUMMARY_LIMIT = 300
_ACCOUNT_RE = re.compile(r"^[\w .\-]{1,50}$", re.UNICODE)


# ------------------------------------------------------------------ Token
def load_or_create_token(path: str) -> str:
    """Liest das Hook-Token; legt beim ersten Start ein zufälliges an (nur für diesen Benutzer lesbar)."""
    file = Path(path)
    if file.is_file():
        token = file.read_text(encoding="utf-8").strip()
        if len(token) >= 32:
            return token
    file.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    file.write_text(token, encoding="utf-8")
    if os.name == "posix":
        os.chmod(file, 0o600)
    return token


def token_matches(expected: str, given: str | None) -> bool:
    return bool(given) and hmac.compare_digest(expected.encode(), (given or "").encode())


def normalize_account(label: str | None) -> str:
    label = (label or "").strip()
    if not label:
        return ""
    if not _ACCOUNT_RE.match(label):
        raise ValidationFailedError(
            "Ungültige Kontobezeichnung (1–50 Zeichen: Buchstaben, Ziffern, Leerzeichen, . _ -)."
        )
    return label


def normalize_capture(value: str | None) -> CaptureLevel:
    try:
        return CaptureLevel((value or CaptureLevel.METADATA.value).strip().lower())
    except ValueError as exc:
        raise ValidationFailedError("X-AICC-Capture muss „full“ oder „metadata“ sein.") from exc


# ------------------------------------------------------------------ Texte
def _clip(text: Any, limit: int = _TEXT_LIMIT) -> str | None:
    if text is None:
        return None
    value = redact(str(text)).strip()
    if not value:
        return None
    return value if len(value) <= limit else value[: limit - 1] + "…"


def tool_summary(tool_name: str, tool_input: Any, capture: CaptureLevel) -> str | None:
    """Kurzbeschreibung eines Werkzeugaufrufs. Bei „metadata“ nur unkritische Angaben."""
    if not isinstance(tool_input, dict):
        return None
    full = capture is CaptureLevel.FULL
    get = tool_input.get
    if tool_name == "Bash":
        command = str(get("command") or "")
        if full:
            return _clip(command, _SUMMARY_LIMIT)
        first = command.strip().split(maxsplit=1)
        return f"{first[0]} …" if first else None
    if tool_name in {"Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "NotebookRead"}:
        return _clip(get("file_path") or get("notebook_path"), _SUMMARY_LIMIT)
    if tool_name in {"Glob", "Grep", "LS"}:
        parts = [get("pattern") if full else None, get("path")]
        return _clip(" in ".join(str(p) for p in parts if p), _SUMMARY_LIMIT)
    if tool_name == "WebFetch":
        url = str(get("url") or "")
        return _clip(url if full else urlparse(url).netloc, _SUMMARY_LIMIT)
    if tool_name == "WebSearch":
        return _clip(get("query"), _SUMMARY_LIMIT) if full else None
    if tool_name in {"Agent", "Task"}:
        kind = get("subagent_type") or "Subagent"
        if full and get("description"):
            return _clip(f"{kind}: {get('description')}", _SUMMARY_LIMIT)
        return _clip(kind, _SUMMARY_LIMIT)
    return None


# ------------------------------------------------------------------ Verarbeitung
def _session(db: Session, payload: dict[str, Any], account: str, capture: CaptureLevel) -> ObservedSession:
    sid = str(payload["session_id"])
    obs = db.get(ObservedSession, sid)
    now = utcnow()
    if obs is None:
        obs = ObservedSession(
            id=sid,
            account_label=account,
            capture=capture.value,
            status=ObservedStatus.IDLE,
            started_at=now,
            last_event_at=now,
        )
        db.add(obs)
    obs.last_event_at = now
    if account:
        obs.account_label = account
    obs.capture = capture.value
    if payload.get("cwd"):
        obs.cwd = str(payload["cwd"])[:1000]
    if payload.get("permission_mode"):
        obs.permission_mode = str(payload["permission_mode"])[:50]
    if payload.get("session_title"):
        obs.title = _clip(payload["session_title"], 300)
    return obs


def _agent(db: Session, obs: ObservedSession, payload: dict[str, Any]) -> ObservedAgent:
    agent_id = str(payload.get("agent_id") or MAIN_AGENT)
    agent = db.get(ObservedAgent, (obs.id, agent_id))
    now = utcnow()
    if agent is None:
        agent = ObservedAgent(
            session_id=obs.id,
            agent_id=agent_id,
            agent_type=str(
                payload.get("agent_type") or ("Haupt-Agent" if agent_id == MAIN_AGENT else "Subagent")
            )[:200],
            status=ObservedStatus.ACTIVE,
            started_at=now,
            last_event_at=now,
        )
        db.add(agent)
    elif payload.get("agent_type"):
        agent.agent_type = str(payload["agent_type"])[:200]
    agent.last_event_at = now
    return agent


def _tool_call(
    db: Session, obs: ObservedSession, agent: ObservedAgent, payload: dict[str, Any], capture: CaptureLevel
) -> ObservedToolCall | None:
    use_id = payload.get("tool_use_id")
    if not use_id:
        return None
    call = db.scalar(
        select(ObservedToolCall).where(
            ObservedToolCall.session_id == obs.id, ObservedToolCall.tool_use_id == str(use_id)
        )
    )
    if call is None:
        tool_name = str(payload.get("tool_name") or "?")[:200]
        call = ObservedToolCall(
            session_id=obs.id,
            agent_id=agent.agent_id,
            tool_use_id=str(use_id)[:200],
            tool_name=tool_name,
            summary=tool_summary(tool_name, payload.get("tool_input"), capture),
            status=ObservedToolStatus.RUNNING,
            started_at=utcnow(),
        )
        db.add(call)
        obs.tool_count += 1
        agent.tool_count += 1
    return call


def _finish_tool(
    call: ObservedToolCall, agent: ObservedAgent, payload: dict[str, Any], ok: bool, capture: CaptureLevel
) -> None:
    call.status = ObservedToolStatus.SUCCEEDED if ok else ObservedToolStatus.FAILED
    call.ended_at = utcnow()
    duration = payload.get("duration_ms")
    if isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration >= 0:
        call.duration_ms = int(duration)
    if not ok:
        if payload.get("is_interrupt"):
            call.error = "vom Benutzer unterbrochen"
        elif capture is CaptureLevel.FULL:
            call.error = _clip(payload.get("error"))
        else:
            call.error = "fehlgeschlagen"
    if agent.current_tool == call.tool_name:
        agent.current_tool = None


# Werkzeuge des eigenen MCP-Servers („aicc“), die sich auf eine Aufgabe beziehen
_MCP_TASK_TOOLS = re.compile(
    r"^mcp__aicc__(delegate_task|get_task|send_message|start_run|review_task|request_approval)$"
)
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
# auch in eingebettetem JSON-Text ({"text": "{\\"task_id\\": …}"}) – daher optionale Backslashes
_TASK_ID_IN_RESPONSE = re.compile(r'\\?"task_id\\?"\s*:\s*\\?"(' + _UUID + ")")


def _task_id_of(payload: dict[str, Any]) -> str | None:
    """Liest die Aufgaben-ID aus Eingabe oder Antwort eines eigenen MCP-Werkzeugs.

    Von der Antwort wird nur dieses eine Feld gelesen; gespeichert wird sie nicht.
    """
    tool_input = payload.get("tool_input")
    if isinstance(tool_input, dict) and isinstance(tool_input.get("task_id"), str):
        return str(tool_input["task_id"])[:36]
    match = _TASK_ID_IN_RESPONSE.search(json.dumps(payload.get("tool_response"), default=str))
    return match.group(1) if match else None


def _note_delegation(
    db: Session, obs: ObservedSession, agent: ObservedAgent, payload: dict[str, Any]
) -> str | None:
    """Merkt sich, dass diese Sitzung über den MCP-Server an einer Aufgabe arbeitet.

    Daraus entsteht die Linie Sitzung → Agent im Agentennetz.
    """
    if not _MCP_TASK_TOOLS.match(str(payload.get("tool_name") or "")):
        return None
    task_id = _task_id_of(payload)
    if task_id is None or db.get(Task, task_id) is None:  # nur echte Aufgaben dieses Command Centers
        return None
    exists = db.scalar(
        select(ObservedDelegation.id).where(
            ObservedDelegation.session_id == obs.id, ObservedDelegation.task_id == task_id
        )
    )
    if exists is None:
        db.add(ObservedDelegation(session_id=obs.id, agent_id=agent.agent_id, task_id=task_id))
        db.flush()
    return task_id


_ROUTING_ID_IN_RESPONSE = re.compile(r'\\?"routing_id\\?"\s*:\s*\\?"(' + _UUID + ")")


def _note_routing(db: Session, obs: ObservedSession, agent: ObservedAgent, payload: dict[str, Any]) -> None:
    """Ordnet eine gespeicherte route_task-Empfehlung der Sitzung und dem Agenten zu (ADR 0030)."""
    if payload.get("tool_name") != "mcp__aicc__route_task":
        return
    match = _ROUTING_ID_IN_RESPONSE.search(json.dumps(payload.get("tool_response"), default=str))
    row = db.get(RoutingDecision, match.group(1)) if match else None
    if row is not None and row.session_id is None:  # nur einmal zuordnen
        row.session_id = obs.id
        row.agent_id = agent.agent_id


def _remember_process(obs: ObservedSession, peer: tuple[int, int]) -> None:
    """Merkt sich den Claude-Code-Prozess, der den Hook geschickt hat (lokal über die TCP-Tabelle)."""
    pid = procwatch.connection_owner(*peer)
    if pid == os.getpid():
        pid = None
    try:
        started = procwatch.process_started(pid) if pid else None
    except PermissionError:
        started = None
    obs.process_id = pid
    obs.process_started = started


def ingest(
    db: Session,
    payload: dict[str, Any],
    *,
    account: str,
    capture: CaptureLevel,
    peer: tuple[int, int] | None = None,
) -> str:
    """Verarbeitet ein Hook-Ereignis. Gibt den Ereignisnamen zurück.
    peer = (Port des Absenders, eigener Port) der Hook-Verbindung, um den Claude-Code-Prozess zu finden."""
    event = payload.get("hook_event_name")
    if not isinstance(event, str) or not payload.get("session_id"):
        raise ValidationFailedError("hook_event_name und session_id sind erforderlich.")
    full = capture is CaptureLevel.FULL
    reason = str(payload.get("reason") or "other")[:50]
    if event == "SessionEnd" and db.get(ObservedSession, str(payload["session_id"])) is None:
        # Ende einer nie gesehenen Sitzung: nur protokollieren, keine sofort beendete Geister-Sitzung anlegen.
        events.record(
            db,
            "observed.SessionEnd",
            actor_kind=ActorKind.AGENT,
            data={
                "observed_session_id": str(payload["session_id"]),
                "reason": reason,
                "without_session": True,
                "account": account,
            },
        )
        db.commit()
        return event
    obs = _session(db, payload, account, capture)
    reopened_after: str | None = None
    if obs.status is ObservedStatus.ENDED and (
        (obs.end_reason in AUTO_END_REASONS and event != "SessionEnd")
        or (obs.end_reason in RESUMABLE_END_REASONS and _is_activity(event, payload))
    ):
        # Als verloren erkannt oder mit unklarem Grund beendet, meldet sich aber wieder: lebt weiter
        reopened_after = obs.end_reason
        obs.status, obs.ended_at, obs.end_reason = ObservedStatus.IDLE, None, None
        obs.process_id = None  # ggf. neuer Prozess: beim nächsten Hook neu ermitteln
    # Regulär beendet: verspätete Ereignisse werden aufgezeichnet, öffnen die Sitzung aber nicht wieder
    closed = obs.status is ObservedStatus.ENDED and event != "SessionStart"
    if peer is not None and (event == "SessionStart" or obs.process_id is None):
        _remember_process(obs, peer)
    stray = payload.get("agent_id")
    if event == "SubagentStop" and stray and db.get(ObservedAgent, (obs.id, str(stray))) is None:
        # Stopp ohne Start und ohne Werkzeugaufruf: interner Helfer von Claude Code (z. B. am Antwortende),
        # kein Worker – nur protokollieren, keinen Knoten anlegen.
        events.record(
            db,
            "observed.SubagentStop",
            actor_kind=ActorKind.AGENT,
            data={"observed_session_id": obs.id, "observed_agent_id": str(stray), "without_start": True},
        )
        db.commit()
        return event
    agent = _agent(db, obs, payload)
    main = agent if agent.agent_id == MAIN_AGENT else _agent(db, obs, {})
    detail: dict[str, Any] = {}

    if event == "SessionStart":
        obs.status = ObservedStatus.IDLE
        obs.ended_at = None
        obs.end_reason = None
        if payload.get("model"):
            obs.model = str(payload["model"])[:200]
        obs.status_detail = f"Sitzung gestartet ({payload.get('source', 'startup')})"
        main.status = ObservedStatus.IDLE
    elif event == "UserPromptSubmit":
        obs.prompt_count += 1
        obs.status = ObservedStatus.ACTIVE
        obs.status_detail = "verarbeitet Eingabe"
        main.status = ObservedStatus.ACTIVE
        if full:
            obs.last_prompt = _clip(payload.get("prompt"))
    elif event == "PreToolUse":
        call = _tool_call(db, obs, agent, payload, capture)
        agent.status = ObservedStatus.ACTIVE
        agent.current_tool = str(payload.get("tool_name") or "?")[:200]
        obs.status = ObservedStatus.ACTIVE
        obs.status_detail = f"{agent.agent_type}: {agent.current_tool}"
        if call is not None:
            detail = {"tool_name": call.tool_name, "summary": call.summary}
    elif event in {"PostToolUse", "PostToolUseFailure"}:
        call = _tool_call(db, obs, agent, payload, capture)
        if call is not None:
            _finish_tool(call, agent, payload, ok=event == "PostToolUse", capture=capture)
            detail = {
                "tool_name": call.tool_name,
                "status": call.status.value,
                "duration_ms": call.duration_ms,
            }
            if call.status is ObservedToolStatus.FAILED:
                obs.error_count += 1
        if event == "PostToolUse":
            _note_routing(db, obs, agent, payload)
            delegated = _note_delegation(db, obs, agent, payload)
            if delegated is not None:
                detail["task_id"] = delegated
        if obs.status is ObservedStatus.WAITING_USER:
            obs.status = ObservedStatus.ACTIVE
        if agent.status is ObservedStatus.WAITING_USER:
            agent.status = ObservedStatus.ACTIVE
    elif event == "PermissionRequest" or (
        event == "Notification" and payload.get("notification_type") == "permission_prompt"
    ):
        obs.status = ObservedStatus.WAITING_USER
        agent.status = ObservedStatus.WAITING_USER
        obs.status_detail = "wartet auf deine Freigabe"
        if payload.get("tool_name"):
            obs.status_detail += f" ({str(payload['tool_name'])[:100]})"
    elif event == "SubagentStart":
        agent.status = ObservedStatus.ACTIVE
        agent.ended_at = None
        obs.status = ObservedStatus.ACTIVE
        detail = {"agent_type": agent.agent_type}
    elif event == "SubagentStop":
        agent.status = ObservedStatus.ENDED
        agent.current_tool = None
        agent.ended_at = utcnow()
        if full:
            agent.last_message = _clip(payload.get("last_assistant_message"))
        detail = {"agent_type": agent.agent_type}
    elif event == "Stop":
        obs.status = ObservedStatus.IDLE
        obs.status_detail = "Antwort fertig"
        main.status = ObservedStatus.IDLE
        main.current_tool = None
        if full:
            obs.last_message = _clip(payload.get("last_assistant_message"))
    elif event == "StopFailure":
        obs.status = ObservedStatus.ERROR
        obs.error_count += 1
        obs.status_detail = f"API-Fehler: {str(payload.get('error') or 'unbekannt')[:100]}"
        main.status = ObservedStatus.ERROR
    elif event == "SessionEnd":
        _end(db, obs, reason, f"beendet ({reason})")
        detail = {"reason": reason}
    if closed:
        obs.status = ObservedStatus.ENDED
    if reopened_after is not None:
        detail["reopened_after"] = reopened_after

    events.record(
        db,
        f"observed.{event}",
        actor_kind=ActorKind.AGENT,
        data={
            "observed_session_id": obs.id,
            "observed_agent_id": agent.agent_id,
            "agent_type": agent.agent_type,
            "account": obs.account_label,
            **detail,
        },
    )
    db.commit()
    return event


def _is_activity(event: str, payload: dict[str, Any]) -> bool:
    return event in _ACTIVITY_EVENTS or (
        event == "Notification" and payload.get("notification_type") == "permission_prompt"
    )


def _end(db: Session, obs: ObservedSession, reason: str, detail: str) -> None:
    """Schließt die Sitzung ab. Verlauf, Agenten und Werkzeugaufrufe bleiben erhalten."""
    now = utcnow()
    obs.status = ObservedStatus.ENDED
    obs.ended_at = now
    obs.end_reason = reason
    obs.status_detail = detail
    for a in db.scalars(select(ObservedAgent).where(ObservedAgent.session_id == obs.id)):
        a.status = ObservedStatus.ENDED
        a.current_tool = None
        a.ended_at = a.ended_at or now
    for c in db.scalars(
        select(ObservedToolCall).where(
            ObservedToolCall.session_id == obs.id, ObservedToolCall.status == ObservedToolStatus.RUNNING
        )
    ):
        c.status = ObservedToolStatus.UNKNOWN


def end_lost_sessions(db: Session, *, heartbeat_timeout: timedelta) -> int:
    """Beendet offene Sitzungen ohne SessionEnd: Prozess beendet (Fenster geschlossen, Absturz) oder –
    wenn kein Prozess bekannt ist – keine Meldung mehr seit heartbeat_timeout. Gibt die Anzahl zurück."""
    cutoff = utcnow() - heartbeat_timeout
    count = 0
    for obs in list(
        db.scalars(select(ObservedSession).where(ObservedSession.status != ObservedStatus.ENDED))
    ):
        alive = procwatch.is_alive(obs.process_id, obs.process_started) if obs.process_id else None
        if alive:
            continue  # Prozess läuft: auch lange Pausen sind kein Ende
        if alive is False:
            reason = "process_exited"
            detail = "Claude-Code-Prozess beendet (Fenster geschlossen oder abgestürzt)"
        elif obs.last_event_at < cutoff:
            reason = "heartbeat_timeout"
            minutes = int(heartbeat_timeout.total_seconds() // 60)
            detail = f"keine Meldung seit über {minutes} Minuten – vermutlich geschlossen"
        else:
            continue
        _end(db, obs, reason, detail)
        events.record(
            db,
            "observed.SessionLost",
            actor_kind=ActorKind.SYSTEM,
            data={"observed_session_id": obs.id, "account": obs.account_label, "status": reason},
        )
        count += 1
    db.commit()
    return count


def mark_stale_sessions(db: Session, *, idle_after: timedelta = STALE_AFTER) -> int:
    """Nach Neustart: Sitzungen ohne Lebenszeichen nicht mehr als „aktiv“ anzeigen."""
    cutoff = utcnow() - idle_after
    count = 0
    for obs in db.scalars(
        select(ObservedSession).where(
            ObservedSession.status.in_([ObservedStatus.ACTIVE, ObservedStatus.WAITING_USER]),
            ObservedSession.last_event_at < cutoff,
        )
    ):
        obs.status = ObservedStatus.IDLE
        obs.status_detail = "keine Meldung mehr seit über 12 Stunden – Zustand unbekannt"
        count += 1
    db.commit()
    return count


def _keep_daily_usage(db: Session, session_ids: list[str]) -> None:
    """Addiert den Verbrauch der Sitzungen auf die Tagessummen (ADR 0023); ohne Commit."""
    rows = db.execute(
        select(ObservedApiRequest, ObservedSession.account_label, ObservedSession.account_email)
        .join(ObservedSession, ObservedSession.id == ObservedApiRequest.session_id)
        .where(ObservedApiRequest.session_id.in_(session_ids))
    )
    days: dict[tuple[str, str, str, str], ObservedUsageDay] = {}
    for req, label, email in rows.all():
        key = (req.occurred_at.date().isoformat(), label or "", email or "", req.model or "")
        day = days.get(key) or db.get(ObservedUsageDay, key)
        if day is None:
            day = ObservedUsageDay(
                day=key[0],
                account_label=key[1],
                account_email=key[2],
                model=key[3],
                input_tokens=0,
                output_tokens=0,
                cache_read_tokens=0,
                cache_creation_tokens=0,
                cost_usd_micros=0,
                api_request_count=0,
                cost_complete=True,
            )
            db.add(day)
        days[key] = day
        day.input_tokens += req.input_tokens
        day.output_tokens += req.output_tokens
        day.cache_read_tokens += req.cache_read_tokens
        day.cache_creation_tokens += req.cache_creation_tokens
        day.api_request_count += 1
        if req.cost_usd_micros is None:
            day.cost_complete = False
        else:
            day.cost_usd_micros += req.cost_usd_micros


def purge_old(db: Session, retention_days: int) -> int:
    if retention_days <= 0:
        return 0
    cutoff = utcnow() - timedelta(days=retention_days)
    old = list(db.scalars(select(ObservedSession.id).where(ObservedSession.last_event_at < cutoff)))
    if old:
        _keep_daily_usage(db, old)  # gleiche Transaktion wie das Löschen: nichts zählt doppelt
        db.execute(delete(ObservedApiRequest).where(ObservedApiRequest.session_id.in_(old)))
        db.execute(delete(ObservedToolCall).where(ObservedToolCall.session_id.in_(old)))
        db.execute(delete(ObservedAgent).where(ObservedAgent.session_id.in_(old)))
        db.execute(delete(ObservedSession).where(ObservedSession.id.in_(old)))
    db.commit()
    return len(old)


def project_of(cwd: str | None, projects: list[tuple[str, str]]) -> str | None:
    """Name des Projekts (name, path), in dessen Ordner cwd liegt; der tiefste Treffer gewinnt."""
    if not cwd:
        return None
    here = os.path.normcase(os.path.normpath(cwd))
    best: tuple[int, str] | None = None
    for name, path in projects:
        root = os.path.normcase(os.path.normpath(path))
        inside = here == root or here.startswith(root.rstrip(os.sep) + os.sep)
        if inside and (best is None or len(root) > best[0]):
            best = (len(root), name)
    return best[1] if best else None


def match_project(
    cwd: str | None, worktrees: list[tuple[str, str | None]], roots: list[tuple[str, str | None]]
) -> str | None:
    """Projekt-ID für cwd (ADR 0029); Listen aus (path_key, project_id), None = archiviertes Projekt.

    Worktrees zuerst (sie liegen oft außerhalb der Projektordner), dann der tiefste Projektordner.
    Ein Treffer bei einem archivierten Projekt ergibt None: die Sitzung bleibt „nicht zugeordnet“.
    Nur Anzeige – beobachtete Sitzungen bleiben observe-only.
    """
    if not cwd:
        return None
    here = path_key(cwd)
    for candidates in (worktrees, roots):
        best: tuple[int, str | None] | None = None
        for key, project_id in candidates:
            if is_inside(here, key) and (best is None or len(key) > best[0]):
                best = (len(key), project_id)
        if best is not None:
            return best[1]
    return None
