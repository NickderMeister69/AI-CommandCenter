"""ORM-Modelle. Änderungen hier erfordern eine neue Migration in migrations/versions.

Der Test tests/test_migrations.py stellt sicher, dass Modelle und Migrationen übereinstimmen.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    inspect,
    text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship, validates
from sqlalchemy.types import TypeDecorator

from aicc.db import Base
from aicc.domain.enums import (
    ActorKind,
    AgentKind,
    AgentStatus,
    ApprovalAction,
    ApprovalStatus,
    AssignmentRole,
    BenchmarkStatus,
    CheckKind,
    CheckStatus,
    FailureKind,
    LevelSource,
    MeasurementQuality,
    MessageStatus,
    MessageType,
    ObservedStatus,
    ObservedToolStatus,
    ProjectStatus,
    RecipientKind,
    ReleaseLevel,
    RiskLevel,
    RunStatus,
    TaskCategory,
    TaskComplexity,
    TaskPriority,
    TaskStatus,
    WorktreeStatus,
)
from aicc.domain.paths import path_key


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return str(uuid.uuid4())


def _enum(cls: type[Any], name: str) -> Enum:
    # Werte (nicht Namen) speichern; native_enum=False -> VARCHAR + CHECK, portabel.
    return Enum(
        cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


class TZDateTime(TypeDecorator[datetime]):
    """Zeitstempel immer in UTC; SQLite liefert sonst zeitzonenlose Werte zurück."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Zeitstempel ohne Zeitzone werden nicht gespeichert.")
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


class Agent(Base):
    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    provider: Mapped[str] = mapped_column(String(100))
    model: Mapped[str | None] = mapped_column(String(200))
    adapter_type: Mapped[str] = mapped_column(String(50))
    kind: Mapped[AgentKind] = mapped_column(_enum(AgentKind, "agent_kind"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[AgentStatus] = mapped_column(
        _enum(AgentStatus, "agent_status"), default=AgentStatus.OFFLINE
    )
    status_reason: Mapped[str | None] = mapped_column(Text)
    capabilities: Mapped[list[str]] = mapped_column(JSON, default=list)
    permissions: Mapped[list[str]] = mapped_column(JSON, default=list)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, onupdate=utcnow)
    last_activity_at: Mapped[datetime | None] = mapped_column(TZDateTime())


class Project(Base):
    """Arbeitsbereich: Ordner, in dem Agenten arbeiten und Prüfungen laufen."""

    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    path: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    # Liste von {name, kind, command: [..], required, timeout_seconds}
    check_commands: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    # Schreibende Agenten arbeiten in einem eigenen Git-Worktree je Aufgabe (falls Git-Repository)
    use_worktrees: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    # Archiviert: keine neuen Aufgaben/Läufe (Ausnahme: Benchmark), ordnet keine Sitzungen zu (ADR 0029)
    status: Mapped[ProjectStatus] = mapped_column(
        _enum(ProjectStatus, "project_status"), default=ProjectStatus.ACTIVE, server_default="active"
    )
    repo_url: Mapped[str | None] = mapped_column(Text)  # nur Anzeige; keine Zugangsdaten
    # Arbeitsprojekt des Benchmarks: beim Anlegen gesetzt, nie über die API änderbar, nie reaktivierbar
    benchmark: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, onupdate=utcnow)

    # `path` bleibt der primäre Pfad; der primäre Eintrag hier wird beim Flush nachgezogen.
    paths: Mapped[list[ProjectPath]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        order_by=lambda: (ProjectPath.is_primary.desc(), ProjectPath.id),
    )


class ProjectPath(Base):
    """Ordner eines Projekts; genau einer ist primär (= projects.path). Schlüssel global eindeutig."""

    __tablename__ = "project_paths"
    __table_args__ = (
        Index("uq_project_paths_primary", "project_id", unique=True, sqlite_where=text("is_primary = 1")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    path: Mapped[str] = mapped_column(Text)
    path_key: Mapped[str] = mapped_column(Text, unique=True)  # domain.paths.path_key(path)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)

    project: Mapped[Project] = relationship(back_populates="paths")


@event.listens_for(Session, "before_flush")
def _sync_primary_path(session: Session, _ctx: object, _instances: object) -> None:
    """Hält projects.path und den primären project_paths-Eintrag synchron – für jeden Schreiber."""
    for obj in [*session.new, *session.dirty]:
        if not isinstance(obj, Project) or obj in session.deleted:
            continue
        if obj not in session.new and not inspect(obj).attrs.path.history.has_changes():
            continue
        key = path_key(obj.path)
        primary = next((p for p in obj.paths if p.is_primary), None)
        if primary is None:
            obj.paths.append(ProjectPath(path=obj.path, path_key=key, is_primary=True))
        elif primary.path != obj.path:
            primary.path, primary.path_key = obj.path, key


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint("progress IS NULL OR (progress >= 0 AND progress <= 100)", name="progress_range"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[TaskCategory] = mapped_column(_enum(TaskCategory, "task_category"))
    risk_level: Mapped[RiskLevel] = mapped_column(_enum(RiskLevel, "risk_level"), default=RiskLevel.MEDIUM)
    # None = nicht eingestuft (Altbestand vor Migration 0014); gilt bei Freigaben als COMPLEX (ADR 0031).
    complexity: Mapped[TaskComplexity | None] = mapped_column(_enum(TaskComplexity, "task_complexity"))
    priority: Mapped[TaskPriority] = mapped_column(
        _enum(TaskPriority, "task_priority"), default=TaskPriority.NORMAL
    )
    status: Mapped[TaskStatus] = mapped_column(_enum(TaskStatus, "task_status"), default=TaskStatus.NEW)
    status_reason: Mapped[str | None] = mapped_column(Text)
    created_by_kind: Mapped[ActorKind] = mapped_column(_enum(ActorKind, "actor_kind"))
    created_by_id: Mapped[str | None] = mapped_column(String(36))
    responsible_agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id", ondelete="RESTRICT"))
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id", ondelete="RESTRICT"))
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), index=True)
    # None = Fortschritt unbekannt (kein Agent liefert Fortschrittsdaten). Nie raten.
    progress: Mapped[int | None] = mapped_column(Integer)
    result: Mapped[str | None] = mapped_column(Text)
    # Gestartete Ausführungsversuche (QUEUED → RUNNING im Runner, ADR 0026). Nur das System schreibt ihn –
    # atomar per SQL, ohne `version` zu erhöhen. Kein Nachweis eines Fehlschlags.
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, onupdate=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    completed_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    version: Mapped[int] = mapped_column(Integer, default=1)

    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012 - SQLAlchemy-Konvention

    responsible_agent: Mapped[Agent | None] = relationship(foreign_keys=[responsible_agent_id])
    project: Mapped[Project | None] = relationship()
    checks: Mapped[list[QualityCheck]] = relationship(back_populates="task", order_by="QualityCheck.id")


class TaskDependency(Base):
    __tablename__ = "task_dependencies"
    __table_args__ = (CheckConstraint("task_id <> depends_on_id", name="no_self_dependency"),)

    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
    depends_on_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="RESTRICT"), primary_key=True)


class TaskAssignment(Base):
    """Wer wurde wann, von wem und warum einer Aufgabe zugewiesen."""

    __tablename__ = "task_assignments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id", ondelete="RESTRICT"), index=True)
    role: Mapped[AssignmentRole] = mapped_column(_enum(AssignmentRole, "assignment_role"))
    assigned_by_kind: Mapped[ActorKind] = mapped_column(_enum(ActorKind, "actor_kind"))
    assigned_by_id: Mapped[str | None] = mapped_column(String(36))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(TZDateTime())


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint(
            "(sender_kind = 'agent') = (sender_agent_id IS NOT NULL)", name="sender_agent_consistent"
        ),
        CheckConstraint(
            "(recipient_kind = 'agent') = (recipient_agent_id IS NOT NULL)", name="recipient_agent_consistent"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    sender_kind: Mapped[ActorKind] = mapped_column(_enum(ActorKind, "actor_kind"))
    sender_agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id", ondelete="RESTRICT"))
    recipient_kind: Mapped[RecipientKind] = mapped_column(_enum(RecipientKind, "recipient_kind"))
    recipient_agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id", ondelete="RESTRICT"))
    message_type: Mapped[MessageType] = mapped_column(_enum(MessageType, "message_type"))
    content: Mapped[str] = mapped_column(Text)
    artifacts: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[MessageStatus] = mapped_column(
        _enum(MessageStatus, "message_status"), default=MessageStatus.STORED
    )
    reply_to_id: Mapped[str | None] = mapped_column(ForeignKey("messages.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, index=True)


class Event(Base):
    """Append-only-Ereignisprotokoll. Wird nie aktualisiert oder gelöscht."""

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, index=True)
    type: Mapped[str] = mapped_column(String(64), index=True)
    actor_kind: Mapped[ActorKind] = mapped_column(_enum(ActorKind, "actor_kind"))
    actor_id: Mapped[str | None] = mapped_column(String(36))
    task_id: Mapped[str | None] = mapped_column(String(36), index=True)
    agent_id: Mapped[str | None] = mapped_column(String(36), index=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class QualityCheck(Base):
    __tablename__ = "quality_checks"
    __table_args__ = (UniqueConstraint("task_id", "name", name="uq_quality_checks_task_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[CheckKind] = mapped_column(_enum(CheckKind, "check_kind"))
    required: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[CheckStatus] = mapped_column(
        _enum(CheckStatus, "check_status"), default=CheckStatus.PENDING
    )
    details: Mapped[str | None] = mapped_column(Text)
    # Wer hat das Ergebnis eingetragen? user / system / agent – nachvollziehbar, nicht verschleiert.
    reported_by_kind: Mapped[ActorKind | None] = mapped_column(_enum(ActorKind, "actor_kind"))
    reported_by_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(TZDateTime())

    task: Mapped[Task] = relationship(back_populates="checks")


class Run(Base):
    """Ein Ausführungsversuch eines Agenten für eine Aufgabe (ein echter Prozess)."""

    __tablename__ = "runs"
    __table_args__ = (
        # Höchstens ein aktiver Lauf je Aufgabe – auch bei gleichzeitigen Starts (ADR 0026).
        # Muss ACTIVE_RUN_STATES entsprechen (geprüft in test_migrations.py).
        Index(
            "uq_runs_task_id_active",
            "task_id",
            unique=True,
            sqlite_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id", ondelete="RESTRICT"), index=True)
    status: Mapped[RunStatus] = mapped_column(_enum(RunStatus, "run_status"), default=RunStatus.QUEUED)
    started_by_kind: Mapped[ActorKind] = mapped_column(_enum(ActorKind, "actor_kind"))
    working_directory: Mapped[str] = mapped_column(Text)
    command: Mapped[list[str]] = mapped_column(JSON, default=list)
    pid: Mapped[int | None] = mapped_column(Integer)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    log_path: Mapped[str | None] = mapped_column(Text)
    output_lines: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    ended_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    # Art des Fehlschlags (FailureKind); None = kein Fehlschlag oder unbekannt (Altdaten). Bewusst String
    # statt Enum-Spalte: Werteliste wächst mit R7 ohne Migration, geprüft zentral in _check_failure_kind.
    failure_kind: Mapped[str | None] = mapped_column(String(32))

    @validates("failure_kind")
    def _check_failure_kind(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return FailureKind(value).value
        except ValueError:
            raise ValueError(f"Unbekannte Fehlerart für einen Lauf: {value!r}") from None


_Q = MeasurementQuality


class UsageRecord(Base):
    """Verbrauch eines Agentenlaufs. Jeder Wert trägt seine Herkunft (MeasurementQuality)."""

    __tablename__ = "usage_records"
    __table_args__ = (
        CheckConstraint(
            "(input_tokens IS NULL) = (tokens_quality = 'unavailable')", name="input_tokens_quality"
        ),
        CheckConstraint(
            "(output_tokens IS NULL) = (tokens_quality = 'unavailable')", name="output_tokens_quality"
        ),
        CheckConstraint("(cost IS NULL) = (cost_quality = 'unavailable')", name="cost_quality"),
        CheckConstraint(
            "(duration_ms IS NULL) = (duration_quality = 'unavailable')", name="duration_quality"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id", ondelete="RESTRICT"), index=True)
    model: Mapped[str | None] = mapped_column(String(200))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    tokens_quality: Mapped[MeasurementQuality] = mapped_column(_enum(_Q, "tokens_quality_enum"))
    cost: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str | None] = mapped_column(String(3))
    cost_quality: Mapped[MeasurementQuality] = mapped_column(_enum(_Q, "cost_quality_enum"))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    duration_quality: Mapped[MeasurementQuality] = mapped_column(_enum(_Q, "duration_quality_enum"))
    source: Mapped[str] = mapped_column(String(100))  # z. B. Adaptername
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)


# ---------------------------------------------------------------------------------------------
# Beobachtete Sitzungen: Claude Code meldet über HTTP-Hooks, was in einer normal (außerhalb des
# Command Centers) gestarteten Sitzung passiert. Das Command Center steuert diese Sitzungen nicht.
# ---------------------------------------------------------------------------------------------


class ObservedSession(Base):
    __tablename__ = "observed_sessions"

    id: Mapped[str] = mapped_column(String(100), primary_key=True)  # session_id von Claude Code
    source: Mapped[str] = mapped_column(String(50), default="claude_code")
    account_label: Mapped[str] = mapped_column(String(50), default="")  # aus der Hook-Installation
    capture: Mapped[str] = mapped_column(String(20), default="metadata")
    cwd: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(200))
    permission_mode: Mapped[str | None] = mapped_column(String(50))
    title: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[ObservedStatus] = mapped_column(_enum(ObservedStatus, "observed_status"))
    status_detail: Mapped[str | None] = mapped_column(Text)
    last_prompt: Mapped[str | None] = mapped_column(Text)
    last_message: Mapped[str | None] = mapped_column(Text)
    end_reason: Mapped[str | None] = mapped_column(String(50))
    prompt_count: Mapped[int] = mapped_column(Integer, default=0)
    tool_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    last_event_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, index=True)
    ended_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    # Lokaler Claude-Code-Prozess (aus der Hook-Verbindung ermittelt, ADR 0022): erkennt geschlossene Fenster.
    # Startzeit als Windows-FILETIME, damit eine wiederverwendete PID nicht als „lebt noch“ gilt.
    process_id: Mapped[int | None] = mapped_column(Integer)
    process_started: Mapped[int | None] = mapped_column(BigInteger)
    # Angemeldetes Konto laut Telemetrie-Attribut user.email (nur bei OAuth-Anmeldung vorhanden)
    account_email: Mapped[str | None] = mapped_column(String(320))
    claude_version: Mapped[str | None] = mapped_column(String(50))
    # Verbrauch laut OpenTelemetry-Ereignis api_request von Claude Code (vom Anbieter gemeldet;
    # Kosten laut Dokumentation geschätzt). Summen der Einträge in observed_api_requests.
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cache_creation_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_usd_micros: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    api_request_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    api_error_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_usage_at: Mapped[datetime | None] = mapped_column(TZDateTime())


class ObservedAgent(Base):
    """Haupt-Agent (agent_id = "main") oder Subagent einer beobachteten Sitzung."""

    __tablename__ = "observed_agents"

    session_id: Mapped[str] = mapped_column(
        ForeignKey("observed_sessions.id", ondelete="CASCADE"), primary_key=True
    )
    agent_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    agent_type: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[ObservedStatus] = mapped_column(_enum(ObservedStatus, "observed_status"))
    tool_count: Mapped[int] = mapped_column(Integer, default=0)
    current_tool: Mapped[str | None] = mapped_column(String(200))
    last_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    last_event_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    # Verbrauch laut OpenTelemetry-Ereignis api_request von Claude Code (vom Anbieter gemeldet;
    # Kosten laut Dokumentation geschätzt). Summen der Einträge in observed_api_requests.
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cache_creation_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_usd_micros: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    api_request_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class ObservedToolCall(Base):
    __tablename__ = "observed_tool_calls"
    __table_args__ = (UniqueConstraint("session_id", "tool_use_id", name="uq_observed_tool_calls_use"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("observed_sessions.id", ondelete="CASCADE"), index=True
    )
    agent_id: Mapped[str] = mapped_column(String(100), default="main")
    tool_use_id: Mapped[str] = mapped_column(String(200))
    tool_name: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str | None] = mapped_column(Text)  # z. B. Dateipfad, gekürzter Befehl
    status: Mapped[ObservedToolStatus] = mapped_column(_enum(ObservedToolStatus, "observed_tool_status"))
    error: Mapped[str | None] = mapped_column(Text)
    # Dauer laut Claude Code (Hook-Feld duration_ms) → „vom Anbieter gemeldet“
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, index=True)
    ended_at: Mapped[datetime | None] = mapped_column(TZDateTime())


class ObservedApiRequest(Base):
    """Ein API-Aufruf von Claude Code (OpenTelemetry-Ereignis claude_code.api_request)."""

    __tablename__ = "observed_api_requests"
    __table_args__ = (UniqueConstraint("session_id", "dedupe_key", name="uq_observed_api_requests_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("observed_sessions.id", ondelete="CASCADE"), index=True
    )
    agent_id: Mapped[str] = mapped_column(String(100), default="main")
    # client_request_id bzw. request_id – verhindert Doppelzählung bei wiederholtem Export
    dedupe_key: Mapped[str] = mapped_column(String(200))
    model: Mapped[str | None] = mapped_column(String(200))
    query_source: Mapped[str | None] = mapped_column(String(100))
    agent_name: Mapped[str | None] = mapped_column(String(200))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_creation_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd_micros: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    occurred_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, index=True)


class ObservedUsageDay(Base):
    """Tagessumme je Konto und Modell; bleibt erhalten, wenn die Sitzungen gelöscht sind (ADR 0023).

    Fehlende Angaben stehen als "" im Schlüssel, damit je Kombination nur eine Zeile entsteht.
    """

    __tablename__ = "observed_usage_daily"

    day: Mapped[str] = mapped_column(String(10), primary_key=True)  # UTC, JJJJ-MM-TT
    account_label: Mapped[str] = mapped_column(String(200), primary_key=True)
    account_email: Mapped[str] = mapped_column(String(320), primary_key=True)
    model: Mapped[str] = mapped_column(String(200), primary_key=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_creation_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd_micros: Mapped[int] = mapped_column(Integer, default=0)
    api_request_count: Mapped[int] = mapped_column(Integer, default=0)
    cost_complete: Mapped[bool] = mapped_column(Boolean, default=True)


class ClaudeProfile(Base):
    """Ein Claude-Code-Konto als eigener Konfigurationsordner (CLAUDE_CONFIG_DIR).

    `config_dir = None` steht für den Standardordner (~/.claude). Die Anmeldung selbst verwaltet
    ausschließlich Claude Code; das Command Center liest nur `claude auth status`.
    """

    __tablename__ = "claude_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    label: Mapped[str] = mapped_column(String(50), unique=True)
    config_dir: Mapped[str | None] = mapped_column(Text)
    capture: Mapped[str] = mapped_column(String(20), default="metadata")
    # MCP-Server des Command Centers in diesem Konto eingetragen (laut letzter Einrichtung)
    mcp_registered: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)


class ObservedDelegation(Base):
    """Claude Code hat über den MCP-Server eine Aufgabe delegiert (aus Hook-Meldung der eigenen Werkzeuge)."""

    __tablename__ = "observed_delegations"
    __table_args__ = (UniqueConstraint("session_id", "task_id", name="uq_observed_delegations"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("observed_sessions.id", ondelete="CASCADE"), index=True
    )
    agent_id: Mapped[str] = mapped_column(String(100), default="main")  # Haupt-Agent oder Subagent
    task_id: Mapped[str] = mapped_column(String(36), index=True)  # bewusst ohne FK (Aufgabe kann fehlen)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)


class RoutingDecision(Base):
    """Empfehlung von route_task (ADR 0030): was empfohlen wurde und warum, je Sitzung nachvollziehbar.

    session_id/agent_id setzt die Hook-Meldung nach; bewusst ohne FK, damit die Entscheidung das Aufräumen
    alter Sitzungen überdauert. Offene Fragen werden nur gezählt (freier Text des Aufrufers).
    """

    __tablename__ = "routing_decisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    session_id: Mapped[str | None] = mapped_column(String(100), index=True)
    agent_id: Mapped[str | None] = mapped_column(String(100))  # Haupt-Agent oder Subagent
    category: Mapped[str] = mapped_column(String(50))
    risk_level: Mapped[str] = mapped_column(String(20))
    complexity: Mapped[str] = mapped_column(String(20))
    parts: Mapped[int] = mapped_column(Integer)
    open_questions: Mapped[int] = mapped_column(Integer, default=0)
    decision: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(Text)
    required_level: Mapped[str] = mapped_column(String(20))
    model_hint: Mapped[str] = mapped_column(String(20))
    escalation_reasons: Mapped[list[str]] = mapped_column(JSON, default=list)
    agent: Mapped[str | None] = mapped_column(String(200))  # empfohlener Agent bei delegate
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, index=True)


class TaskWorktree(Base):
    """Isolierter Git-Arbeitsbereich einer Aufgabe (eigener Branch, eigener Ordner)."""

    __tablename__ = "task_worktrees"

    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    repo_root: Mapped[str] = mapped_column(Text)  # oberster Ordner des Repositorys
    path: Mapped[str] = mapped_column(Text)  # Ordner des Worktrees
    subdir: Mapped[str] = mapped_column(Text, default="")  # Projektordner relativ zum Repository
    branch: Mapped[str] = mapped_column(String(200))
    base_commit: Mapped[str] = mapped_column(String(64))
    status: Mapped[WorktreeStatus] = mapped_column(
        _enum(WorktreeStatus, "worktree_status"), default=WorktreeStatus.ACTIVE
    )
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(TZDateTime())


class Approval(Base):
    """Freigabe einer kritischen Aktion. Entscheiden darf nur der Benutzer."""

    __tablename__ = "approvals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    action: Mapped[ApprovalAction] = mapped_column(_enum(ApprovalAction, "approval_action"))
    status: Mapped[ApprovalStatus] = mapped_column(
        _enum(ApprovalStatus, "approval_status"), default=ApprovalStatus.PENDING, index=True
    )
    requested_by_kind: Mapped[ActorKind] = mapped_column(_enum(ActorKind, "actor_kind"))
    requested_by_id: Mapped[str | None] = mapped_column(String(100))
    reason: Mapped[str] = mapped_column(Text)
    decision_note: Mapped[str | None] = mapped_column(Text)
    result: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(TZDateTime())


class BenchmarkRun(Base):
    """Ein Benchmark-Durchgang: feste Aufgabe aus `benchmarks/`, als echte Aufgabe mit echtem Lauf."""

    __tablename__ = "benchmark_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    benchmark_id: Mapped[str] = mapped_column(String(200), index=True)  # <kategorie>/<id>
    category: Mapped[TaskCategory] = mapped_column(_enum(TaskCategory, "task_category"))
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id", ondelete="RESTRICT"), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    # Prüfsumme von Prompt und Lösungsschlüssel: Ergebnisse verschiedener Fassungen bleiben unterscheidbar.
    fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[BenchmarkStatus] = mapped_column(
        _enum(BenchmarkStatus, "benchmark_status"), default=BenchmarkStatus.PENDING, index=True
    )
    score: Mapped[float | None] = mapped_column(Float)  # erfüllte / geforderte Punkte, gemessen
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    evaluated_at: Mapped[datetime | None] = mapped_column(TZDateTime())


class AgentCategoryLevel(Base):
    """Aktuelle Freigabestufe je Agent × Kategorie. Fehlt eine Zeile, gilt der Startwert."""

    __tablename__ = "agent_category_levels"

    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    category: Mapped[TaskCategory] = mapped_column(_enum(TaskCategory, "task_category"), primary_key=True)
    level: Mapped[ReleaseLevel] = mapped_column(_enum(ReleaseLevel, "release_level"))
    source: Mapped[LevelSource] = mapped_column(_enum(LevelSource, "level_source"))
    reason: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, onupdate=utcnow)
