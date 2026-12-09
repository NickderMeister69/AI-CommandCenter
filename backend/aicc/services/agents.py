"""Agentenregister."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from aicc.adapters import registry
from aicc.adapters.base import AdapterConfigError
from aicc.domain.enums import ACTIVE_RUN_STATES, ActorKind, AgentStatus, TaskStatus
from aicc.domain.secrets_guard import ensure_no_secret_in_mapping
from aicc.models import (
    Agent,
    ClaudeProfile,
    Message,
    ObservedSession,
    Run,
    Task,
    TaskAssignment,
    UsageRecord,
)
from aicc.schemas import AgentCreate, AgentRead, AgentUpdate
from aicc.services import events
from aicc.services.errors import ConflictError, NotFoundError, ValidationFailedError

log = logging.getLogger(__name__)

_ACTIVE_TASK_STATES = (TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED, TaskStatus.IN_REVIEW)

# Bekannte Berechtigungen (siehe docs/03-architektur.md, Berechtigungsmodell).
KNOWN_PERMISSIONS = frozenset(
    {
        "fs.read",
        "fs.write",
        "fs.create",
        "fs.delete",
        "exec.tests",
        "exec.shell",
        "git.read",
        "git.commit",
        "git.push",
        "git.destructive",
        "net.access",
        "project.cross",
    }
)


def _offline_reason(adapter_type: str) -> str:
    info = registry.get_type(adapter_type)
    if info is None:
        return "Unbekannter Adaptertyp."
    if not info.implemented:
        return f"Adapter „{info.display_name}“ ist noch nicht implementiert – keine Verbindung möglich."
    return "Verbindung noch nicht geprüft."


def to_read(session: Session, agent: Agent) -> AgentRead:
    info = registry.get_type(agent.adapter_type)
    current = session.scalar(
        select(Task.id)
        .where(Task.responsible_agent_id == agent.id, Task.status.in_(_ACTIVE_TASK_STATES))
        .order_by(Task.updated_at.desc())
        .limit(1)
    )
    data = AgentRead.model_validate(agent)
    return data.model_copy(
        update={"adapter_implemented": bool(info and info.implemented), "current_task_id": current}
    )


def _validate(payload: AgentCreate | AgentUpdate, adapter_type: str) -> None:
    if payload.permissions is not None:
        unknown = sorted(set(payload.permissions) - KNOWN_PERMISSIONS)
        if unknown:
            raise ValidationFailedError(f"Unbekannte Berechtigungen: {', '.join(unknown)}")
    try:
        ensure_no_secret_in_mapping("config", payload.config)
    except ValueError as exc:
        raise ValidationFailedError(str(exc)) from exc
    impl = registry.implementation(adapter_type)
    if impl is not None and payload.config is not None:
        try:
            impl.validate_config(payload.config)
        except AdapterConfigError as exc:
            raise ValidationFailedError(str(exc)) from exc


def create(session: Session, payload: AgentCreate, *, actor: ActorKind = ActorKind.USER) -> Agent:
    if registry.get_type(payload.adapter_type) is None:
        known = ", ".join(i.type_name for i in registry.catalog())
        raise ValidationFailedError(f"Unbekannter Adaptertyp „{payload.adapter_type}“. Bekannt: {known}")
    _validate(payload, payload.adapter_type)
    agent = Agent(
        name=payload.name,
        provider=payload.provider,
        model=payload.model,
        adapter_type=payload.adapter_type,
        kind=payload.kind,
        capabilities=sorted(set(payload.capabilities)),
        permissions=sorted(set(payload.permissions)),
        config=payload.config,
        enabled=True,
        status=AgentStatus.OFFLINE,
        status_reason=_offline_reason(payload.adapter_type),
    )
    session.add(agent)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError(f"Ein Agent mit dem Namen „{payload.name}“ existiert bereits.") from exc
    events.record(
        session,
        "agent.registered",
        actor_kind=actor,
        agent_id=agent.id,
        data={"name": agent.name, "adapter_type": agent.adapter_type, "permissions": agent.permissions},
    )
    session.commit()
    return agent


def get(session: Session, agent_id: str) -> Agent:
    agent = session.get(Agent, agent_id)
    if agent is None:
        raise NotFoundError(f"Agent {agent_id} nicht gefunden.")
    return agent


def list_all(session: Session) -> list[Agent]:
    return list(session.scalars(select(Agent).order_by(Agent.name)))


def update(session: Session, agent_id: str, payload: AgentUpdate) -> Agent:
    agent = get(session, agent_id)
    _validate(payload, agent.adapter_type)
    changes = payload.model_dump(exclude_unset=True)
    before_permissions = list(agent.permissions)
    for key, value in changes.items():
        if key in {"capabilities", "permissions"} and value is not None:
            value = sorted(set(value))
        setattr(agent, key, value)
    data: dict[str, object] = {"fields": sorted(changes)}
    if "permissions" in changes:
        data["permissions_before"] = before_permissions
        data["permissions_after"] = agent.permissions
    events.record(session, "agent.updated", actor_kind=ActorKind.USER, agent_id=agent.id, data=data)
    session.commit()
    return agent


def set_enabled(session: Session, agent_id: str, enabled: bool) -> Agent:
    agent = get(session, agent_id)
    if agent.enabled == enabled:
        return agent
    if not enabled:
        active = session.scalar(
            select(Run.id).where(Run.agent_id == agent.id, Run.status.in_(ACTIVE_RUN_STATES))
        )
        if active is not None:
            raise ConflictError("Der Agent arbeitet gerade – bitte zuerst den Lauf abbrechen.")
    agent.enabled = enabled
    if not enabled:
        agent.status = AgentStatus.STOPPED
        agent.status_reason = "Vom Benutzer deaktiviert."
    else:
        agent.status = AgentStatus.OFFLINE
        agent.status_reason = _offline_reason(agent.adapter_type)
    events.record(
        session,
        "agent.enabled" if enabled else "agent.disabled",
        actor_kind=ActorKind.USER,
        agent_id=agent.id,
    )
    session.commit()
    return agent


def delete(session: Session, agent_id: str) -> str:
    """Löscht einen Agenten ohne Verlauf. Agenten mit Aufgaben, Läufen, Nachrichten oder Verbrauchsdaten
    bleiben zur Nachvollziehbarkeit erhalten und können nur deaktiviert werden."""
    agent = get(session, agent_id)
    counts = {
        "Aufgabe(n)": select(func.count()).select_from(Task).where(Task.responsible_agent_id == agent.id),
        "Zuweisung(en)": select(func.count())
        .select_from(TaskAssignment)
        .where(TaskAssignment.agent_id == agent.id),
        "Lauf/Läufe": select(func.count()).select_from(Run).where(Run.agent_id == agent.id),
        "Nachricht(en)": select(func.count())
        .select_from(Message)
        .where(or_(Message.sender_agent_id == agent.id, Message.recipient_agent_id == agent.id)),
        "Verbrauchseintrag/-einträge": select(func.count())
        .select_from(UsageRecord)
        .where(UsageRecord.agent_id == agent.id),
    }
    history = [f"{n} {label}" for label, query in counts.items() if (n := session.scalar(query) or 0)]
    if history:
        raise ConflictError(
            f"Agent „{agent.name}“ hat bereits Verlauf und bleibt zur Nachvollziehbarkeit erhalten – "
            "bitte stattdessen deaktivieren.",
            details=history,
        )
    name = agent.name
    events.record(
        session,
        "agent.deleted",
        actor_kind=ActorKind.USER,
        agent_id=agent.id,
        data={"name": name, "adapter_type": agent.adapter_type, "model": agent.model},
    )
    session.delete(agent)
    session.commit()
    return name


def reset_runtime_status_on_startup(session: Session) -> int:
    """Nach einem Neustart ist keine Verbindung zu einem Agenten belegt.

    Statt einen alten Status („bereit“, „beschäftigt“) weiter anzuzeigen, werden alle
    aktivierten Agenten auf „offline“ gesetzt. Adapter melden sich anschließend selbst.
    """
    changed = 0
    for agent in session.scalars(select(Agent).where(Agent.enabled.is_(True))):
        if agent.status is not AgentStatus.OFFLINE:
            previous = agent.status
            agent.status = AgentStatus.OFFLINE
            agent.status_reason = "Backend neu gestartet – Verbindung noch nicht wiederhergestellt."
            events.record(
                session,
                "agent.status_reset",
                actor_kind=ActorKind.SYSTEM,
                agent_id=agent.id,
                data={"previous": previous.value},
            )
            changed += 1
    session.commit()
    return changed


def effective_config(session: Session, agent: Agent) -> dict[str, Any]:
    """Konfiguration für den Adapter. Bei ``follow_account`` (Claude Code) wird ``config_dir`` auf das Konto
    der zuletzt aktiven beobachteten Claude-Code-Sitzung gesetzt – so arbeitet der Agent mit dem Konto,
    mit dem der Benutzer gerade arbeitet. Ohne bekannte Sitzung/Profil bleibt die gespeicherte
    Konfiguration."""
    config = dict(agent.config)
    if agent.adapter_type != "claude_code" or not config.get("follow_account"):
        return config
    label = session.scalar(
        select(ObservedSession.account_label)
        .where(ObservedSession.source == "claude_code", ObservedSession.account_label != "")
        .order_by(ObservedSession.last_event_at.desc())
        .limit(1)
    )
    profile = session.scalar(select(ClaudeProfile).where(ClaudeProfile.label == label)) if label else None
    if profile is None:
        return config
    if profile.config_dir:
        config["config_dir"] = profile.config_dir
    else:
        # shortcut: Standardordner = CLAUDE_CONFIG_DIR des Backend-Prozesses; ist beim Start ein anderes
        # Standardkonto gesetzt, gilt jenes – erst ändern, wenn das Standardkonto per Variable genutzt wird.
        config.pop("config_dir", None)
    return config


def recheck_unready(session: Session) -> int:
    """Prüft alle aktivierten Agenten mit Status offline/Fehler – so sind sie nach einem Neustart ohne
    Klick wieder bereit, sobald Ollama bzw. Claude Code erreichbar ist.
    Gibt die Zahl bereiter Agenten zurück."""
    ids = list(
        session.scalars(
            select(Agent.id).where(
                Agent.enabled.is_(True), Agent.status.in_([AgentStatus.OFFLINE, AgentStatus.ERROR])
            )
        )
    )
    ready = 0
    for agent_id in ids:
        try:
            agent = check_health(session, agent_id, actor=ActorKind.SYSTEM)
        except Exception:  # ein defekter Agent darf die Prüfung der anderen nicht verhindern
            session.rollback()
            log.warning(
                "Automatische Agentenprüfung fehlgeschlagen", extra={"agent_id": agent_id}, exc_info=True
            )
            continue
        ready += agent.status is AgentStatus.READY
    return ready


def check_health(session: Session, agent_id: str, actor: ActorKind = ActorKind.USER) -> Agent:
    """Prüft über den Adapter, ob der Agent erreichbar ist, und setzt den Status entsprechend."""
    agent = get(session, agent_id)
    previous = agent.status
    if not agent.enabled:
        raise ConflictError(f"Agent „{agent.name}“ ist deaktiviert.")
    if agent.status is AgentStatus.BUSY:
        raise ConflictError("Agent arbeitet gerade – Prüfung nach dem Lauf möglich.")
    try:
        adapter = registry.instantiate(agent.adapter_type, effective_config(session, agent))
    except LookupError as exc:
        raise ConflictError(str(exc)) from exc
    except AdapterConfigError as exc:
        agent.status = AgentStatus.ERROR
        agent.status_reason = f"Ungültige Konfiguration: {exc}"
        session.commit()
        raise ValidationFailedError(str(exc)) from exc
    result = adapter.health()
    agent.status = AgentStatus.READY if result.reachable else AgentStatus.ERROR
    agent.status_reason = result.detail
    # Automatische Prüfungen nur bei Statuswechsel protokollieren, sonst füllt die Schleife das Log.
    if actor is ActorKind.USER or agent.status is not previous:
        events.record(
            session,
            "agent.health_checked",
            actor_kind=actor,
            agent_id=agent.id,
            data={"reachable": result.reachable, "detail": result.detail, "version": result.version},
        )
    session.commit()
    return agent
