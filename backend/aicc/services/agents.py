"""Agentenregister."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from aicc.adapters import registry
from aicc.adapters.base import AdapterConfigError
from aicc.domain.enums import ACTIVE_RUN_STATES, ActorKind, AgentStatus, TaskStatus
from aicc.domain.secrets_guard import ensure_no_secret_in_mapping
from aicc.models import Agent, Run, Task
from aicc.schemas import AgentCreate, AgentRead, AgentUpdate
from aicc.services import events
from aicc.services.errors import ConflictError, NotFoundError, ValidationFailedError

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


def check_health(session: Session, agent_id: str) -> Agent:
    """Prüft über den Adapter, ob der Agent erreichbar ist, und setzt den Status entsprechend."""
    agent = get(session, agent_id)
    if not agent.enabled:
        raise ConflictError(f"Agent „{agent.name}“ ist deaktiviert.")
    if agent.status is AgentStatus.BUSY:
        raise ConflictError("Agent arbeitet gerade – Prüfung nach dem Lauf möglich.")
    try:
        adapter = registry.instantiate(agent.adapter_type, agent.config)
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
    events.record(
        session,
        "agent.health_checked",
        actor_kind=ActorKind.USER,
        agent_id=agent.id,
        data={"reachable": result.reachable, "detail": result.detail, "version": result.version},
    )
    session.commit()
    return agent
