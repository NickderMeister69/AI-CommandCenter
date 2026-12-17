"""Agent-zu-Agent-Kommunikation im gemeinsamen Aufgabenbereich (ADR 0019).

Eine Oberaufgabe ist der gemeinsame Bereich; jede Teilaufgabe (``parent_id``) gehört einem Agenten. Agenten
schreiben in ihrer Antwort Zeilen mit festen Markern – das System liest sie nach dem Lauf aus und stellt zu:

- ``FRAGE an <Agent>: …``   → Frage an den Agenten der anderen Teilaufgabe (startet dort einen Lauf)
- ``ANTWORT an <Agent>: …`` → Antwort darauf (startet beim Fragenden einen Lauf)
- ``ERKENNTNIS: …``         → an das ganze Team (in der Oberaufgabe; alle sehen sie im nächsten Lauf)

Alle Nachrichten stammen wörtlich aus der Ausgabe des Agenten (ADR 0004). Automatische Folgeläufe sind je
Oberaufgabe begrenzt (MAX_AUTO_RUNS), damit Agenten sich nicht endlos gegenseitig anstoßen.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from aicc.domain.enums import (
    ACTIVE_RUN_STATES,
    ActorKind,
    MessageStatus,
    MessageType,
    RecipientKind,
    TaskStatus,
)
from aicc.models import Agent, Event, Message, Run, Task, utcnow
from aicc.schemas import TaskTransition
from aicc.services import events, messages, tasks
from aicc.services.errors import ConflictError, ServiceError

if TYPE_CHECKING:  # nur für Typen – der Runner importiert dieses Modul
    from aicc.runner.manager import RunManager

MAX_AUTO_RUNS = 6  # automatische Folgeläufe je Oberaufgabe; danach entscheidet der Orchestrator
MAX_CONTENT = 4000
_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_LEAD = r"^[ \t>*_-]*(?:\*\*)?"  # erlaubt Aufzählungszeichen und Fettdruck vor dem Marker
_MARKER = re.compile(
    _LEAD
    + r"(FRAGE|ANTWORT)\s+an\s+(.+?)(?:\*\*)?\s*:(?:\*\*)?\s*(.*)$|"
    + _LEAD
    + r"(ERKENNTNIS)(?:\*\*)?\s*:(?:\*\*)?\s*(.*)$",
    re.I,
)
_TYPES = {"FRAGE": MessageType.QUESTION, "ANTWORT": MessageType.ANSWER, "ERKENNTNIS": MessageType.FINDING}
_LOCK = threading.Lock()


@dataclass(frozen=True)
class Marker:
    kind: MessageType
    to: str | None  # Agentenname; None = Team
    content: str


def parse(text: str) -> list[Marker]:
    """Marker-Zeilen; der Inhalt reicht bis zur nächsten Leerzeile oder zum nächsten Marker."""
    found: list[Marker] = []
    current: list[str] | None = None
    head: tuple[MessageType, str | None] | None = None

    def flush() -> None:
        if head and current is not None:
            content = "\n".join(current).strip()[:MAX_CONTENT]
            if content:
                found.append(Marker(head[0], head[1], content))

    for line in _THINK.sub("", text or "").splitlines():
        m = _MARKER.match(line)
        if m:
            flush()
            word = (m.group(1) or m.group(4)).upper()
            to = m.group(2).strip().strip("*`„“\"'") if m.group(2) else None
            head, current = (_TYPES[word], to), [m.group(3) if m.group(1) else m.group(5)]
        elif current is not None:
            if line.strip():
                current.append(line)
            else:
                flush()
                head, current = None, None
    flush()
    return found


def members(session: Session, parent_id: str) -> list[tuple[Agent, Task]]:
    """Agenten der Teilaufgaben einer Oberaufgabe (Reihenfolge: Anlage)."""
    rows = session.execute(
        select(Agent, Task)
        .join(Task, Task.responsible_agent_id == Agent.id)
        .where(Task.parent_id == parent_id)
        .order_by(Task.created_at)
    )
    return [(a, t) for a, t in rows]


def briefing(session: Session, task: Task) -> str:
    """Abschnitt für den Aufgabentext: wer noch im Team ist und wie man ihm schreibt."""
    if task.parent_id is None:
        return ""
    parent = session.get(Task, task.parent_id)
    others = [(a, t) for a, t in members(session, task.parent_id) if t.id != task.id]
    if parent is None or not others:
        return ""
    lines = [
        f"## Team (gemeinsame Aufgabe: {parent.title})",
        "Weitere Agenten an dieser Aufgabe:",
        *[f"- {a.name}: {t.title}" for a, t in others],
        "",
        "Du kannst ihnen schreiben – jeweils am Zeilenanfang:",
        "FRAGE an <Name>: …   (die Antwort bekommst du in einem weiteren Lauf)",
        "ANTWORT an <Name>: … (auf eine Frage an dich)",
        "ERKENNTNIS: …        (geht an alle; nur Gesichertes, kurz)",
        "Frag nur, wenn dir für deine Teilaufgabe wirklich etwas fehlt.",
    ]
    return "\n".join(lines)


def context(session: Session, task: Task, agent_id: str) -> list[str]:
    """Team-Nachrichten aus der Oberaufgabe (an alle oder an diesen Agenten)."""
    if task.parent_id is None:
        return []
    rows = session.scalars(
        select(Message)
        .where(Message.task_id == task.parent_id)
        .where(
            (Message.recipient_kind == RecipientKind.TEAM)
            | ((Message.recipient_kind == RecipientKind.AGENT) & (Message.recipient_agent_id == agent_id))
        )
        .order_by(Message.created_at, Message.id)
    )
    return [f"[Team · {sender_label(session, m)}/{m.message_type.value}] {m.content}" for m in rows]


def sender_label(session: Session, m: Message) -> str:
    if m.sender_agent_id:
        agent = session.get(Agent, m.sender_agent_id)
        return agent.name if agent else "Agent"
    return m.sender_kind.value


def extract(session: Session, task: Task, agent_id: str, text: str) -> int:
    """Marker aus der Ausgabe eines Laufs zustellen (ohne Commit). Gibt die Anzahl der Nachrichten zurück."""
    if task.parent_id is None:
        return 0
    team = {a.name.casefold(): (a, t) for a, t in members(session, task.parent_id)}
    stored = 0
    for marker in parse(text):
        if marker.kind is MessageType.FINDING:
            target_task, kind, recipient = task.parent_id, RecipientKind.TEAM, None
        else:
            hit = team.get((marker.to or "").casefold())
            if hit is None or hit[0].id == agent_id:
                target_task, kind, recipient = task.id, RecipientKind.ORCHESTRATOR, None
                marker = Marker(
                    MessageType.NOTE, None, f"(Empfänger „{marker.to}“ nicht im Team) {marker.content}"
                )
            else:
                target_task, kind, recipient = hit[1].id, RecipientKind.AGENT, hit[0].id
        try:
            messages.record_agent_message(
                session,
                task_id=target_task,
                sender_agent_id=agent_id,
                recipient_kind=kind,
                recipient_agent_id=recipient,
                message_type=marker.kind,
                content=marker.content,
                commit=False,
            )
            stored += 1
        except ServiceError:
            continue  # z. B. Geheimnis im Text – wird nicht weitergegeben
    return stored


def _auto_runs(session: Session, parent_id: str) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(Event)
            .where(Event.type == "team.auto_run", Event.task_id == parent_id)
        )
        or 0
    )


TRACKING_EVENT = "team.delivery_tracking"


def ensure_delivery_tracking(session: Session) -> None:
    """Hält fest, ab wann Nachrichten einen Zustellstatus haben (einmalig, beim ersten Lauf/`advance`).

    Übergangslogik ohne Datenmigration (ADR 0004): Nachrichten *vor* diesem Zeitpunkt wurden nie auf
    „delivered“ gesetzt; für sie gilt weiter die alte Zeitregel (späterer Lauf ⇒ zugestellt). Der Zeitpunkt
    ist der erste Lauf bzw. `advance` mit dieser Logik – also zwangsläufig nach dem Deployment (bewusst
    nicht beim Start, damit dort keine Ereignisse entstehen). Der Aufrufer committet mit seiner Transaktion.
    Die
    Übergangsregel läuft von selbst aus, weil `advance` nur Nachrichten der letzten 2 Tage betrachtet.
    """
    if session.scalar(select(Event.id).where(Event.type == TRACKING_EVENT).limit(1)) is None:
        events.record(session, TRACKING_EVENT, actor_kind=ActorKind.SYSTEM, data={"adr": "0004"})
        session.flush()


def _tracking_since(session: Session) -> datetime | None:
    return session.scalar(select(func.min(Event.created_at)).where(Event.type == TRACKING_EVENT))


def advance(session: Session, runner: RunManager) -> list[str]:
    """Teilaufgaben mit unbeantworteter Frage/Antwort und freiem Agenten erneut starten (Task-IDs)."""
    started: list[str] = []
    with _LOCK:
        ensure_delivery_tracking(session)
        since = _tracking_since(session)  # None ⇒ alles gilt als Altbestand (alte Zeitregel)
        pending = session.scalars(
            select(Message)
            .join(Task, Task.id == Message.task_id)
            .where(
                Task.parent_id.is_not(None),
                Message.recipient_kind == RecipientKind.AGENT,
                Message.sender_kind == ActorKind.AGENT,
                Message.message_type.in_([MessageType.QUESTION, MessageType.ANSWER]),
                # ältere Fäden entscheidet der Orchestrator
                Message.created_at >= utcnow() - timedelta(days=2),
            )
            .order_by(Message.created_at)
        )
        for msg in pending:
            task = session.get(Task, msg.task_id)
            if task is None or task.id in started or task.parent_id is None:
                continue
            if since is not None and msg.created_at >= since:
                if msg.status is not MessageStatus.STORED:
                    continue  # nachweislich zugestellt (Zustellnachweis des Adapters, ADR 0004)
            else:  # Altbestand ohne Zustellstatus: alte Zeitregel (läuft nach 2 Tagen aus)
                last = session.scalar(select(func.max(Run.created_at)).where(Run.task_id == task.id))
                if last is not None and last >= msg.created_at:
                    continue
            if task.status not in {TaskStatus.IN_REVIEW, TaskStatus.IN_PROGRESS, TaskStatus.ASSIGNED}:
                continue
            busy = session.scalar(
                select(Run.id).where(
                    Run.agent_id == msg.recipient_agent_id, Run.status.in_(ACTIVE_RUN_STATES)
                )
            )
            if busy is not None or _auto_runs(session, task.parent_id) >= MAX_AUTO_RUNS:
                continue
            try:
                if task.status is TaskStatus.IN_REVIEW:
                    tasks.transition(
                        session,
                        task.id,
                        TaskTransition(
                            to=TaskStatus.IN_PROGRESS,
                            reason=f"Nachricht von {sender_label(session, msg)} im Team",
                            expected_version=task.version,
                        ),
                        actor=ActorKind.SYSTEM,
                    )
                runner.start_run(session, task.id, actor=ActorKind.SYSTEM)
            except ConflictError:
                session.rollback()
                continue
            events.record(
                session,
                "team.auto_run",
                actor_kind=ActorKind.SYSTEM,
                task_id=task.parent_id,
                agent_id=msg.recipient_agent_id,
                data={"subtask_id": task.id, "message_id": msg.id, "type": msg.message_type.value},
            )
            session.commit()
            started.append(task.id)
    return started
