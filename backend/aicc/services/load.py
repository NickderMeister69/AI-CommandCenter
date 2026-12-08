"""Auslastung und Durchsatz je Agent – nur aus gemessenen Zeiten und Tokenzahlen.

- Auslastung: Anteil der letzten 60 Minuten, in dem der Agent gearbeitet hat (Überlappungen zählen einmal).
  Command-Center-Agenten: Läufe. Claude Code: API-Aufrufe und Werkzeugaufrufe (Dauern laut Claude Code).
- Tokens je Sekunde: Ausgabe-Tokens geteilt durch die gemessene Dauer. Bei Command-Center-Agenten ist das die
  gesamte Laufzeit (inkl. Laden des Modells), bei Claude Code die Dauer der API-Aufrufe.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from aicc.domain.enums import ACTIVE_RUN_STATES, MeasurementQuality, ObservedStatus, RunStatus
from aicc.models import (
    ObservedAgent,
    ObservedApiRequest,
    ObservedSession,
    ObservedToolCall,
    Run,
    UsageRecord,
    utcnow,
)

WINDOW = timedelta(minutes=60)
OBSERVED_SINCE = timedelta(hours=24)

Interval = tuple[datetime, datetime]


def busy_share(intervals: list[Interval], start: datetime, end: datetime) -> float:
    """Anteil von [start, end], der von mindestens einem Intervall abgedeckt ist."""
    clipped = sorted((max(a, start), min(b, end)) for a, b in intervals if b > start and a < end)
    covered = timedelta()
    cur: Interval | None = None
    for a, b in clipped:
        if cur and a <= cur[1]:
            cur = (cur[0], max(cur[1], b))
        else:
            if cur:
                covered += cur[1] - cur[0]
            cur = (a, b)
    if cur:
        covered += cur[1] - cur[0]
    return round(covered / (end - start), 3)


def _rate(tokens: int, ms: int) -> float | None:
    return round(tokens / (ms / 1000), 1) if ms > 0 else None


def _aware(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=utcnow().tzinfo)


def agent_stats(session: Session) -> dict[str, dict[str, Any]]:
    now = utcnow()
    since = now - WINDOW
    busy: dict[str, list[Interval]] = defaultdict(list)
    runs: dict[str, dict[str, int]] = defaultdict(
        lambda: {"runs": 0, "succeeded": 0, "failed": 0, "active": 0}
    )
    current: dict[str, datetime] = {}
    for run in session.scalars(select(Run)):
        r = runs[run.agent_id]
        r["runs"] += 1
        if run.status is RunStatus.SUCCEEDED:
            r["succeeded"] += 1
        elif run.status in ACTIVE_RUN_STATES:
            r["active"] += 1
        else:
            r["failed"] += 1
        if run.started_at:
            start = _aware(run.started_at)
            end = _aware(run.ended_at) if run.ended_at else now
            busy[run.agent_id].append((start, end))
            if run.ended_at is None and run.status in ACTIVE_RUN_STATES:
                current[run.agent_id] = start

    usage: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "input": 0,
            "output": 0,
            "measured": 0,
            "ms": 0,
            "cost": 0.0,
            "currency": None,
            "recent_out": 0,
            "recent_ms": 0,
        }
    )
    for rec in session.scalars(select(UsageRecord)):
        u = usage[rec.agent_id]
        if rec.tokens_quality is not MeasurementQuality.UNAVAILABLE:
            u["input"] += rec.input_tokens or 0
            u["output"] += rec.output_tokens or 0
            u["measured"] += 1
            if rec.duration_ms:
                u["ms"] += rec.duration_ms
                if _aware(rec.created_at) >= since:
                    u["recent_out"] += rec.output_tokens or 0
                    u["recent_ms"] += rec.duration_ms
        if rec.cost is not None:
            u["cost"] += rec.cost
            u["currency"] = rec.currency

    result: dict[str, dict[str, Any]] = {}
    for agent_id in set(runs) | set(usage):
        u = usage[agent_id]
        result[agent_id] = {
            **runs[agent_id],
            "load": busy_share(busy[agent_id], since, now),
            "working_since": current[agent_id].isoformat() if agent_id in current else None,
            "input_tokens": u["input"],
            "output_tokens": u["output"],
            "tokens_measured_runs": u["measured"],
            "tokens_per_s": _rate(u["output"], u["ms"]),
            "tokens_per_s_recent": _rate(u["recent_out"], u["recent_ms"]),
            "cost": round(u["cost"], 4) if u["currency"] else None,
            "currency": u["currency"],
        }
    return result


def observed_stats(session: Session) -> dict[str, dict[str, Any]]:
    """Schlüssel: „<Sitzung>:<Agent>“ (Haupt-Agent = „main“) für Sitzungen der letzten 24 Stunden."""
    now = utcnow()
    since = now - WINDOW
    recent_sessions = select(ObservedSession.id).where(
        (ObservedSession.last_event_at >= now - OBSERVED_SINCE)
        | (ObservedSession.status != ObservedStatus.ENDED)
    )
    busy: dict[str, list[Interval]] = defaultdict(list)
    gen: dict[str, dict[str, int]] = defaultdict(
        lambda: {"out": 0, "ms": 0, "recent_out": 0, "recent_ms": 0, "n": 0}
    )
    for req in session.scalars(
        select(ObservedApiRequest).where(ObservedApiRequest.session_id.in_(recent_sessions))
    ):
        key = f"{req.session_id}:{req.agent_id}"
        g = gen[key]
        g["n"] += 1
        end = _aware(req.occurred_at)
        if req.duration_ms:
            g["out"] += req.output_tokens
            g["ms"] += req.duration_ms
            busy[key].append((end - timedelta(milliseconds=req.duration_ms), end))
            if end >= since:
                g["recent_out"] += req.output_tokens
                g["recent_ms"] += req.duration_ms
    for call in session.scalars(
        select(ObservedToolCall).where(
            ObservedToolCall.session_id.in_(recent_sessions), ObservedToolCall.started_at >= since
        )
    ):
        start = _aware(call.started_at)
        end = _aware(call.ended_at) if call.ended_at else now
        busy[f"{call.session_id}:{call.agent_id}"].append((start, end))

    result: dict[str, dict[str, Any]] = {}
    for agent in session.scalars(select(ObservedAgent).where(ObservedAgent.session_id.in_(recent_sessions))):
        key = f"{agent.session_id}:{agent.agent_id}"
        g = gen[key]
        result[key] = {
            "load": busy_share(busy[key], since, now),
            "tokens_per_s": _rate(g["out"], g["ms"]),
            "tokens_per_s_recent": _rate(g["recent_out"], g["recent_ms"]),
            "api_seconds": round(g["ms"] / 1000, 1),
        }
    return result
