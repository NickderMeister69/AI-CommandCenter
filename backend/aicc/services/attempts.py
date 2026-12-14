"""Arbeitsrunden, Versuchs- und Review-Limits (ADR 0028).

Alles wird aus dem unveränderlichen Ereignisprotokoll abgeleitet – keine eigenen Zähler, keine Migration.
Rücksetzpunkte sind Ereignis-IDs (streng steigend); nur der jeweils letzte zählt, daher erzeugen mehrfach
ausgelöste Ereignisse keine zusätzlichen Runden.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import Session

from aicc.domain.enums import ActorKind, FailureKind, RunStatus, TaskStatus
from aicc.models import BenchmarkRun, Event, Run

MAX_RUN_ATTEMPTS = 3  # Runner-Versuche je Arbeitsrunde
MAX_REVIEW_REJECTIONS = 3  # Review-Ablehnungen je Aufgabe (seit der letzten Neuplanung)

# Nur diese Klassen sind Agentenfehler: der 3. davon in einer Runde setzt die Aufgabe auf FAILED.
AGENT_FAILURES = frozenset({FailureKind.EXIT_NONZERO, FailureKind.TIMED_OUT})
# Automatisch wiederholt wird nur eine Zeitüberschreitung (weitere Bedingungen im Runner).
AUTO_RETRIABLE = frozenset({FailureKind.TIMED_OUT})
# Abbruch und Unterbrechung verbrauchen kein Rundenbudget (von Menschen bzw. Neustarts ausgelöst).
_NOT_COUNTED = (RunStatus.CANCELLED, RunStatus.INTERRUPTED)


def _status_change(frm: TaskStatus, to: TaskStatus) -> ColumnElement[bool]:
    return and_(
        Event.type == "task.status_changed",
        Event.data["from"].as_string() == frm.value,
        Event.data["to"].as_string() == to.value,
    )


def _last_event_id(session: Session, task_id: str, condition: ColumnElement[bool]) -> int:
    return session.scalar(select(func.max(Event.id)).where(Event.task_id == task_id, condition)) or 0


def round_start(session: Session, task_id: str) -> int:
    """Ereignis-ID des letzten Rücksetzpunkts (0 = Runde seit Anlage der Aufgabe)."""
    return _last_event_id(
        session,
        task_id,
        or_(
            _status_change(TaskStatus.IN_REVIEW, TaskStatus.IN_PROGRESS),
            _status_change(TaskStatus.FAILED, TaskStatus.PLANNED),
        ),
    )


def round_attempts(session: Session, task_id: str) -> int:
    """Gestartete Läufe der aktuellen Runde, ohne abgebrochene und unterbrochene (je Lauf einmal)."""
    since = round_start(session, task_id)
    return (
        session.scalar(
            select(func.count(func.distinct(Run.id)))
            .join(Event, Event.data["run_id"].as_string() == Run.id)
            .where(
                Run.task_id == task_id,
                Run.status.not_in(_NOT_COUNTED),
                Event.task_id == task_id,
                Event.type == "run.started",
                Event.id > since,
            )
        )
        or 0
    )


def review_rejections(session: Session, task_id: str) -> int:
    """Review-Ablehnungen seit der letzten Neuplanung: in_review → in_progress durch Benutzer/Orchestrator.

    Übergänge durch SYSTEM (Teamnachrichten) sind keine Ablehnung.
    """
    since = _last_event_id(session, task_id, _status_change(TaskStatus.FAILED, TaskStatus.PLANNED))
    return (
        session.scalar(
            select(func.count(Event.id)).where(
                Event.task_id == task_id,
                _status_change(TaskStatus.IN_REVIEW, TaskStatus.IN_PROGRESS),
                Event.actor_kind != ActorKind.SYSTEM,
                Event.id > since,
            )
        )
        or 0
    )


def is_benchmark_task(session: Session, task_id: str) -> bool:
    return session.scalar(select(BenchmarkRun.id).where(BenchmarkRun.task_id == task_id).limit(1)) is not None
