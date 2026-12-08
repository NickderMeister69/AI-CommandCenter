"""Nachrichten im Aufgabenkontext.

`post_user_message` ist der einzige über die API erreichbare Weg. `record_agent_message`
ist für Adapter reserviert: Nur ein Adapter, der eine echte Ausgabe eines Agenten
empfangen hat, darf eine Nachricht mit Absender „agent“ anlegen.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from aicc.domain.enums import ActorKind, MessageStatus, MessageType, RecipientKind
from aicc.domain.secrets_guard import SecretDetectedError, ensure_no_secret
from aicc.models import Agent, Message, TaskAssignment
from aicc.schemas import UserMessageCreate
from aicc.services import events, tasks
from aicc.services.errors import NotFoundError, ValidationFailedError


def _validate_recipient(session: Session, task_id: str, kind: RecipientKind, agent_id: str | None) -> None:
    if kind is RecipientKind.AGENT:
        if agent_id is None:
            raise ValidationFailedError("Für Empfänger „agent“ ist recipient_agent_id erforderlich.")
        if session.get(Agent, agent_id) is None:
            raise NotFoundError(f"Agent {agent_id} nicht gefunden.")
        assigned = session.scalar(
            select(TaskAssignment.id).where(
                TaskAssignment.task_id == task_id,
                TaskAssignment.agent_id == agent_id,
                TaskAssignment.ended_at.is_(None),
            )
        )
        if assigned is None:
            raise ValidationFailedError("Der Empfänger ist dieser Aufgabe nicht zugewiesen.")
    elif agent_id is not None:
        raise ValidationFailedError("recipient_agent_id ist nur bei Empfänger „agent“ zulässig.")


def _validate_content(content: str, artifacts: list[str]) -> None:
    try:
        ensure_no_secret("content", content)
        for i, a in enumerate(artifacts):
            ensure_no_secret(f"artifacts[{i}]", a)
    except SecretDetectedError as exc:
        raise ValidationFailedError(str(exc)) from exc


def _store(session: Session, msg: Message, *, commit: bool = True) -> Message:
    session.add(msg)
    session.flush()
    events.record(
        session,
        "message.stored",
        actor_kind=msg.sender_kind,
        actor_id=msg.sender_agent_id,
        task_id=msg.task_id,
        agent_id=msg.sender_agent_id or msg.recipient_agent_id,
        data={
            "message_id": msg.id,
            "type": msg.message_type.value,
            "recipient_kind": msg.recipient_kind.value,
            "recipient_agent_id": msg.recipient_agent_id,
        },
    )
    if commit:
        session.commit()
    return msg


def post_user_message(session: Session, task_id: str, payload: UserMessageCreate) -> Message:
    tasks.get(session, task_id)
    _validate_recipient(session, task_id, payload.recipient_kind, payload.recipient_agent_id)
    _validate_content(payload.content, payload.artifacts)
    if payload.reply_to_id is not None:
        parent = session.get(Message, payload.reply_to_id)
        if parent is None or parent.task_id != task_id:
            raise ValidationFailedError("reply_to_id verweist auf keine Nachricht dieser Aufgabe.")
    msg = Message(
        task_id=task_id,
        sender_kind=ActorKind.USER,
        recipient_kind=payload.recipient_kind,
        recipient_agent_id=payload.recipient_agent_id,
        message_type=payload.message_type,
        content=payload.content,
        artifacts=payload.artifacts,
        reply_to_id=payload.reply_to_id,
        # Ohne implementierten Adapter wird nichts zugestellt – ehrlich als „gespeichert“ markiert.
        status=MessageStatus.STORED,
    )
    return _store(session, msg)


def record_agent_message(
    session: Session,
    *,
    task_id: str,
    sender_agent_id: str,
    recipient_kind: RecipientKind,
    recipient_agent_id: str | None,
    message_type: MessageType,
    content: str,
    artifacts: list[str] | None = None,
    commit: bool = True,
) -> Message:
    """Nur für Adapter: speichert eine tatsächlich vom Agenten erzeugte Nachricht."""
    tasks.get(session, task_id)
    if session.get(Agent, sender_agent_id) is None:
        raise NotFoundError(f"Agent {sender_agent_id} nicht gefunden.")
    _validate_recipient(session, task_id, recipient_kind, recipient_agent_id)
    _validate_content(content, artifacts or [])
    msg = Message(
        task_id=task_id,
        sender_kind=ActorKind.AGENT,
        sender_agent_id=sender_agent_id,
        recipient_kind=recipient_kind,
        recipient_agent_id=recipient_agent_id,
        message_type=message_type,
        content=content,
        artifacts=artifacts or [],
        status=MessageStatus.STORED,
    )
    return _store(session, msg, commit=commit)


def record_orchestrator_message(
    session: Session,
    *,
    task_id: str,
    orchestrator_id: str,
    recipient_kind: RecipientKind,
    recipient_agent_id: str | None,
    message_type: MessageType,
    content: str,
) -> Message:
    """Nur für den Orchestrator-Zugang: Nachricht, die Claude Code tatsächlich gesendet hat."""
    tasks.get(session, task_id)
    _validate_recipient(session, task_id, recipient_kind, recipient_agent_id)
    _validate_content(content, [])
    msg = Message(
        task_id=task_id,
        sender_kind=ActorKind.ORCHESTRATOR,
        recipient_kind=recipient_kind,
        recipient_agent_id=recipient_agent_id,
        message_type=message_type,
        content=content,
        artifacts=[],
        # Zugestellt wird beim nächsten Lauf des Empfängers (Kontext der Aufgabe).
        status=MessageStatus.STORED,
    )
    return _store(session, msg)


def list_for_task(session: Session, task_id: str, *, limit: int = 500) -> list[Message]:
    tasks.get(session, task_id)
    stmt = (
        select(Message)
        .where(Message.task_id == task_id)
        .order_by(Message.created_at, Message.id)
        .limit(limit)
    )
    return list(session.scalars(stmt))
