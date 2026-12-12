"""Ereignisprotokoll und Live-Verteilung.

Ereignisse werden in derselben Transaktion wie die fachliche Änderung gespeichert.
Erst nach erfolgreichem Commit werden sie an WebSocket-Abonnenten verteilt – so
sieht die Oberfläche nie Ereignisse, die durch einen Rollback nicht stattgefunden haben.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
from typing import Any

from sqlalchemy import event as sa_event
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from aicc.domain.enums import ActorKind
from aicc.models import Event

log = logging.getLogger(__name__)

_PENDING_KEY = "aicc_pending_events"


def event_to_dict(ev: Event) -> dict[str, Any]:
    return {
        "id": ev.id,
        "created_at": ev.created_at.isoformat(),
        "type": ev.type,
        "actor_kind": ev.actor_kind.value,
        "actor_id": ev.actor_id,
        "task_id": ev.task_id,
        "agent_id": ev.agent_id,
        "data": ev.data,
    }


class EventHub:
    """Verteilt gespeicherte Ereignisse an verbundene WebSocket-Clients.

    Thread-sicher: `publish` darf aus Worker-Threads (synchrone Endpunkte) aufgerufen werden.
    """

    def __init__(self, queue_size: int = 1000) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._lock = threading.Lock()
        self._queue_size = queue_size

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._queue_size)
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers.discard(q)

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def publish(self, payload: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        with self._lock:
            subscribers = list(self._subscribers)
        for q in subscribers:
            loop.call_soon_threadsafe(self._offer, q, payload)

    @staticmethod
    def _offer(q: asyncio.Queue[dict[str, Any]], payload: dict[str, Any]) -> None:
        try:
            q.put_nowait(payload)
        except asyncio.QueueFull:
            # Langsamer Client: Er erhält ein Signal und lädt verpasste Ereignisse per REST nach.
            with contextlib.suppress(asyncio.QueueEmpty):
                q.get_nowait()
            q.put_nowait({"type": "stream.overflow", "data": {"hint": "GET /api/events?after_id=…"}})


def install_publish_hooks(factory: sessionmaker[Session], hub: EventHub) -> None:
    """Verteilt Ereignisse nach Commit; verwirft sie bei Rollback."""

    @sa_event.listens_for(factory, "after_flush")
    def _collect(session: Session, _ctx: Any) -> None:
        pending = session.info.setdefault(_PENDING_KEY, [])
        for obj in session.new:
            if isinstance(obj, Event):
                pending.append(event_to_dict(obj))

    @sa_event.listens_for(factory, "after_commit")
    def _publish(session: Session) -> None:
        for payload in session.info.pop(_PENDING_KEY, []):
            try:
                hub.publish(payload)
            except Exception:  # Verteilung darf die fachliche Operation nie scheitern lassen
                log.exception("Ereignis konnte nicht verteilt werden", extra={"event_id": payload.get("id")})

    @sa_event.listens_for(factory, "after_rollback")
    def _discard(session: Session) -> None:
        session.info.pop(_PENDING_KEY, None)


def record(
    session: Session,
    type_: str,
    *,
    actor_kind: ActorKind,
    actor_id: str | None = None,
    task_id: str | None = None,
    agent_id: str | None = None,
    data: dict[str, Any] | None = None,
) -> Event:
    ev = Event(
        type=type_,
        actor_kind=actor_kind,
        actor_id=actor_id,
        task_id=task_id,
        agent_id=agent_id,
        data=data or {},
    )
    session.add(ev)
    return ev


def list_events(
    session: Session,
    *,
    after_id: int | None = None,
    task_id: str | None = None,
    agent_id: str | None = None,
    limit: int = 200,
    newest: bool = False,
) -> list[Event]:
    """Aufsteigend nach ID; `newest` behält bei Überlänge die neuesten statt der ältesten."""
    stmt = select(Event).order_by(Event.id.desc() if newest else Event.id)
    if after_id is not None:
        stmt = stmt.where(Event.id > after_id)
    if task_id is not None:
        stmt = stmt.where(Event.task_id == task_id)
    if agent_id is not None:
        stmt = stmt.where(Event.agent_id == agent_id)
    found = list(session.scalars(stmt.limit(limit)))
    return found[::-1] if newest else found
