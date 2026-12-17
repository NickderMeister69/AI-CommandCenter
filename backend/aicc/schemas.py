"""API-Schemas (Pydantic). Getrennt von den ORM-Modellen, damit die API stabil bleibt."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from aicc.domain.enums import (
    ActorKind,
    AgentKind,
    AgentStatus,
    ApprovalAction,
    ApprovalStatus,
    AssignmentRole,
    CheckKind,
    CheckStatus,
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
)

_Name = Field(min_length=1, max_length=100)


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------ Agenten
class AgentCreate(BaseModel):
    name: str = _Name
    provider: str = Field(min_length=1, max_length=100)
    model: str | None = Field(default=None, max_length=200)
    adapter_type: str = Field(min_length=1, max_length=50)
    kind: AgentKind
    capabilities: list[str] = Field(default_factory=list)
    permissions: list[str] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)


class AgentUpdate(BaseModel):
    provider: str | None = Field(default=None, min_length=1, max_length=100)
    model: str | None = Field(default=None, max_length=200)
    capabilities: list[str] | None = None
    permissions: list[str] | None = None
    config: dict[str, Any] | None = None


class AgentRead(ORMModel):
    id: str
    name: str
    provider: str
    model: str | None
    adapter_type: str
    adapter_implemented: bool = False
    kind: AgentKind
    enabled: bool
    status: AgentStatus
    status_reason: str | None
    capabilities: list[str]
    permissions: list[str]
    config: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    last_activity_at: datetime | None
    current_task_id: str | None = None


class AdapterTypeRead(BaseModel):
    type_name: str
    display_name: str
    implemented: bool
    interface: str
    note: str
    capabilities: dict[str, bool]
    config_help: str = ""
    # Berechtigung, die ein Agent dieses Typs zum Ausführen braucht (None = keine, z. B. lokales Modell)
    required_permission: str | None = None


# ------------------------------------------------------------------ Projekte
class CheckDefinition(BaseModel):
    """Ein deterministischer Prüfbefehl, den das System selbst ausführt (z. B. pytest)."""

    name: str = Field(min_length=1, max_length=100)
    kind: CheckKind
    command: list[str] = Field(min_length=1, description="Programm und Argumente, ohne Shell")
    required: bool = True
    timeout_seconds: int = Field(default=900, ge=5, le=7200)


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    path: str = Field(min_length=1, max_length=1000)
    description: str = Field(default="", max_length=10_000)
    check_commands: list[CheckDefinition] = Field(default_factory=list)
    use_worktrees: bool = True
    repo_url: str | None = Field(default=None, max_length=1000)


class ProjectUpdate(BaseModel):
    path: str | None = Field(default=None, min_length=1, max_length=1000)
    description: str | None = Field(default=None, max_length=10_000)
    check_commands: list[CheckDefinition] | None = None
    use_worktrees: bool | None = None
    repo_url: str | None = Field(default=None, max_length=1000)  # leer oder null = entfernen


class ProjectPathCreate(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


class ProjectPathRead(ORMModel):
    id: int
    path: str
    is_primary: bool
    created_at: datetime


class ProjectRead(ORMModel):
    id: str
    name: str
    path: str  # primärer Arbeitsordner (rückwärtskompatibel); alle Ordner in `paths`
    description: str
    check_commands: list[CheckDefinition]
    use_worktrees: bool = True
    status: ProjectStatus
    repo_url: str | None
    paths: list[ProjectPathRead]
    created_at: datetime
    updated_at: datetime
    benchmark: bool  # Arbeitsprojekt des Benchmarks: nur lesbar, lässt sich nicht reaktivieren


# ------------------------------------------------------------------ Worktrees und Freigaben
class WorktreeChange(BaseModel):
    path: str
    state: str


class WorktreeRead(BaseModel):
    branch: str
    path: str
    workdir: str
    base_commit: str
    status: str
    created_at: datetime
    closed_at: datetime | None
    uncommitted: list[WorktreeChange]
    commits: list[str]
    diffstat: str
    target_branch: str | None
    problem: str | None


class DiffRead(BaseModel):
    text: str


class ApprovalCreate(BaseModel):
    action: ApprovalAction
    reason: str = Field(min_length=3, max_length=2000)


class ApprovalDecision(BaseModel):
    approve: bool
    note: str | None = Field(default=None, max_length=2000)


class ApprovalRead(ORMModel):
    id: str
    task_id: str
    action: ApprovalAction
    status: ApprovalStatus
    requested_by_kind: ActorKind
    requested_by_id: str | None
    reason: str
    decision_note: str | None
    result: str | None
    created_at: datetime
    decided_at: datetime | None


# ------------------------------------------------------------------ Läufe
class RunRead(ORMModel):
    id: str
    task_id: str
    agent_id: str
    status: RunStatus
    started_by_kind: ActorKind
    working_directory: str
    command: list[str]
    pid: int | None
    exit_code: int | None
    error: str | None
    output_lines: int
    created_at: datetime
    started_at: datetime | None
    ended_at: datetime | None
    failure_kind: str | None = None
    # Aus den Ereignissen run.retry / run.retry_skipped abgeleitet (ADR 0028).
    retry_of: str | None = None
    attempt: int | None = None
    retry_skipped_reason: str | None = None


class RunLog(BaseModel):
    run_id: str
    lines: list[str]
    total_lines: int
    truncated: bool


# ------------------------------------------------------------------ Aufgaben
class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=50_000)
    category: TaskCategory
    risk_level: RiskLevel = RiskLevel.MEDIUM
    # None = nicht eingestuft, gilt bei Freigaben als complex (ADR 0031); kein Standardwert „normal“.
    complexity: TaskComplexity | None = None
    priority: TaskPriority = TaskPriority.NORMAL
    parent_id: str | None = None
    project_id: str | None = None
    depends_on: list[str] = Field(default_factory=list)


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=50_000)
    category: TaskCategory | None = None
    risk_level: RiskLevel | None = None
    complexity: TaskComplexity | None = None
    priority: TaskPriority | None = None
    progress: int | None = Field(default=None, ge=0, le=100)
    project_id: str | None = None
    expected_version: int = Field(description="Optimistische Sperre: aktuelle Version der Aufgabe")


class TaskTransition(BaseModel):
    to: TaskStatus
    reason: str | None = Field(default=None, max_length=2000)
    expected_version: int


class TaskResultSubmit(BaseModel):
    result: str = Field(min_length=1, max_length=200_000)
    expected_version: int


class AssignmentCreate(BaseModel):
    agent_id: str
    role: AssignmentRole = AssignmentRole.RESPONSIBLE
    reason: str = Field(min_length=3, max_length=2000, description="Warum dieser Agent? Pflichtangabe.")


class AssignmentRead(ORMModel):
    id: int
    task_id: str
    agent_id: str
    role: AssignmentRole
    assigned_by_kind: ActorKind
    assigned_by_id: str | None
    reason: str
    created_at: datetime
    ended_at: datetime | None


class TaskRead(ORMModel):
    id: str
    title: str
    description: str
    category: TaskCategory
    risk_level: RiskLevel
    complexity: TaskComplexity | None
    priority: TaskPriority
    status: TaskStatus
    status_reason: str | None
    created_by_kind: ActorKind
    created_by_id: str | None
    responsible_agent_id: str | None
    parent_id: str | None
    project_id: str | None
    progress: int | None
    result: str | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    version: int
    depends_on: list[str] = Field(default_factory=list)


class TaskDetail(TaskRead):
    assignments: list[AssignmentRead] = Field(default_factory=list)
    checks: list[CheckRead] = Field(default_factory=list)
    attempts: int = 0
    round_attempts: int = 0
    max_run_attempts: int = 0


class RoutingDecisionRead(ORMModel):
    id: str
    session_id: str | None
    agent_id: str | None
    category: str
    risk_level: str
    complexity: str
    parts: int
    open_questions: int
    decision: str
    reason: str
    required_level: str
    model_hint: str
    escalation_reasons: list[str]
    agent: str | None
    created_at: datetime


class GateRead(BaseModel):
    passed: bool
    reasons: list[str]


# ------------------------------------------------------------------ Prüfungen
class CheckCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: CheckKind
    required: bool = True


class CheckReport(BaseModel):
    status: CheckStatus
    details: str | None = Field(default=None, max_length=50_000)


class CheckRead(ORMModel):
    id: int
    task_id: str
    name: str
    kind: CheckKind
    required: bool
    status: CheckStatus
    details: str | None
    reported_by_kind: ActorKind | None
    reported_by_id: str | None
    created_at: datetime
    completed_at: datetime | None


# ------------------------------------------------------------------ Nachrichten
class UserMessageCreate(BaseModel):
    """Über die API kann ausschließlich der Benutzer Nachrichten verfassen.

    Agenten- und Orchestrator-Nachrichten entstehen nur über Adapter. So kann keine
    simulierte Agentenkommunikation als echte erscheinen.
    """

    recipient_kind: RecipientKind
    recipient_agent_id: str | None = None
    message_type: MessageType = MessageType.INSTRUCTION
    content: str = Field(min_length=1, max_length=100_000)
    artifacts: list[str] = Field(default_factory=list)
    reply_to_id: str | None = None


class MessageRead(ORMModel):
    id: str
    task_id: str
    sender_kind: ActorKind
    sender_agent_id: str | None
    recipient_kind: RecipientKind
    recipient_agent_id: str | None
    message_type: MessageType
    content: str
    artifacts: list[str]
    status: MessageStatus
    reply_to_id: str | None
    created_at: datetime


# ------------------------------------------------------------------ Ereignisse & Verbrauch
class EventRead(ORMModel):
    id: int
    created_at: datetime
    type: str
    actor_kind: ActorKind
    actor_id: str | None
    task_id: str | None
    agent_id: str | None
    data: dict[str, Any]


class UsageValue(BaseModel):
    """Aggregierter Wert. `quality` ist die schwächste Herkunft der eingeflossenen Werte;
    `missing_records` zählt Datensätze ohne Wert – die Summe ist dann unvollständig."""

    value: float | None
    quality: MeasurementQuality
    missing_records: int = 0


class UsageSummaryRow(BaseModel):
    agent_id: str
    records: int
    input_tokens: UsageValue
    output_tokens: UsageValue
    cost: UsageValue
    currency: str | None
    duration_ms: UsageValue


class HealthRead(BaseModel):
    status: str
    version: str
    schema_revision: str | None
    websocket_subscribers: int
    desktop: bool = False  # läuft als Desktop-App (dann gibt es „Beenden“)


# ------------------------------------------------------------------ Beobachtete Sitzungen
class ObservedAgentRead(ORMModel):
    agent_id: str
    agent_type: str
    status: ObservedStatus
    tool_count: int
    current_tool: str | None
    last_message: str | None
    started_at: datetime
    last_event_at: datetime
    ended_at: datetime | None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    cost_usd_micros: int = 0
    api_request_count: int = 0


class ObservedToolCallRead(ORMModel):
    id: int
    agent_id: str
    tool_use_id: str
    tool_name: str
    summary: str | None
    status: ObservedToolStatus
    error: str | None
    duration_ms: int | None
    started_at: datetime
    ended_at: datetime | None


class ObservedDelegationRead(ORMModel):
    agent_id: str
    task_id: str
    created_at: datetime


class SessionStateRead(BaseModel):
    """Abgeleiteter Zustand (ADR 0025): measured = durch Ereignis belegt, estimated = gefolgert."""

    phase: Literal["exists", "active", "request", "inference", "ended", "stale"]
    basis: Literal["measured", "estimated"]
    reason: str


class ObservedSessionRead(ORMModel):
    id: str
    source: str
    account_label: str
    capture: str
    cwd: str | None
    model: str | None
    permission_mode: str | None
    title: str | None
    status: ObservedStatus
    status_detail: str | None
    last_prompt: str | None
    last_message: str | None
    end_reason: str | None
    prompt_count: int
    tool_count: int
    error_count: int
    started_at: datetime
    last_event_at: datetime
    ended_at: datetime | None
    account_email: str | None = None
    claude_version: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    cost_usd_micros: int = 0
    api_request_count: int = 0
    api_error_count: int = 0
    last_usage_at: datetime | None = None
    # Aufgaben, die diese Sitzung über den MCP-Server delegiert bzw. bearbeitet hat
    delegations: list[ObservedDelegationRead] = Field(default_factory=list)
    agents: list[ObservedAgentRead] = Field(default_factory=list)
    # Abgeleitet bei der Abfrage, nicht gespeichert (ADR 0025)
    state: SessionStateRead | None = None
    project: str | None = None  # Projekt, in dessen Ordner die Sitzung läuft; None = nicht zugeordnet
    project_id: str | None = None


# ------------------------------------------------------------------ Verbrauch (OpenTelemetry)
class UsageTotalsRead(BaseModel):
    """Tokens: vom Anbieter gemeldet (Claude Code). Kosten: geschätzt (laut Claude-Code-Doku)."""

    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_creation_tokens: int
    total_tokens: int
    cost_usd_micros: int
    cost_complete: bool
    api_request_count: int


class ModelUsageRead(UsageTotalsRead):
    model: str | None


class AccountUsageRead(UsageTotalsRead):
    account_label: str
    account_email: str | None


class DayUsageRead(UsageTotalsRead):
    day: str


class ObservedApiRequestRead(ORMModel):
    id: int
    agent_id: str
    model: str | None
    query_source: str | None
    agent_name: str | None
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_creation_tokens: int
    cost_usd_micros: int | None
    duration_ms: int | None
    occurred_at: datetime


class SessionUsageRead(BaseModel):
    total: UsageTotalsRead
    by_model: list[ModelUsageRead]
    recent: list[ObservedApiRequestRead]


class ObservedSessionDetail(ObservedSessionRead):
    tool_calls: list[ObservedToolCallRead] = Field(default_factory=list)
    usage: SessionUsageRead | None = None


class UsageOverviewRead(BaseModel):
    days: int
    since: datetime
    total: UsageTotalsRead
    today: UsageTotalsRead
    by_account: list[AccountUsageRead]
    by_model: list[ModelUsageRead]
    by_day: list[DayUsageRead]


# ------------------------------------------------------------------ Claude-Code-Konten
class ClaudeProfileCreate(BaseModel):
    label: str = Field(min_length=1, max_length=50)
    config_dir: str | None = Field(default=None, max_length=1000)
    capture: str = Field(default="metadata", pattern="^(full|metadata)$")


class AuthStatusRead(BaseModel):
    state: str  # logged_in | logged_out | unknown | unavailable
    auth_method: str | None
    email: str | None
    organization: str | None
    login_expires_at: str | None
    config_directory: str | None
    detail: str | None


class IntegrationRead(BaseModel):
    hooks: bool
    telemetry: bool
    account_matches: bool
    mcp: bool = False  # MCP-Server „aicc“ eingetragen (Claude Code kann Agenten steuern)
    problem: str | None


class ProfileActivityRead(BaseModel):
    active_sessions: int
    open_sessions: int
    last_seen_email: str | None
    last_activity_at: datetime | None
    total_tokens: int
    cost_usd_micros: int


class ClaudeProfileRead(BaseModel):
    id: int
    label: str
    config_dir: str | None
    effective_dir: str
    capture: str
    is_default: bool
    auth: AuthStatusRead
    integration: IntegrationRead
    activity: ProfileActivityRead


class ClaudeAccountsRead(BaseModel):
    profiles: list[ClaudeProfileRead]
    default_profile_id: int | None
    default_config_dir: str | None  # Wert von CLAUDE_CONFIG_DIR (None = Standardordner)
    claude_available: bool
    can_switch: bool  # Umschalten/Starten nur unter Windows


class LaunchRequest(BaseModel):
    cwd: str | None = Field(default=None, max_length=1000)


class BenchmarkStart(BaseModel):
    agent_id: str
    benchmark_ids: list[str] | None = None
    category: TaskCategory | None = None
    repeat: int = Field(default=1, ge=1, le=20)


class LevelUpdate(BaseModel):
    level: ReleaseLevel
    reason: str = Field(min_length=3, max_length=500)


class ActionResultRead(BaseModel):
    message: str


TaskDetail.model_rebuild()


class OllamaModelRead(BaseModel):
    name: str
    size_bytes: int | None
    family: str | None
    parameter_size: str | None
    quantization: str | None


# ------------------------------------------------------------------ Orchestrator-Zugang (Claude Code)
class OrchestratorAgentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=200)
    capabilities: list[str] = Field(default_factory=list)
    system_prompt: str | None = Field(default=None, max_length=8000)


class DelegateRequest(BaseModel):
    agent: str = Field(min_length=1, max_length=200, description="ID oder Name des Agenten")
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=50_000)
    category: TaskCategory = TaskCategory.RESEARCH
    # Pflicht, ohne Standardwert: fehlende Angaben dürfen nicht still als „niedrig/normal“ gelten (ADR 0031).
    risk_level: RiskLevel
    complexity: Literal["simple", "normal", "complex"]
    reason: str = Field(default="Von Claude Code delegiert", min_length=3, max_length=2000)
    project: str | None = Field(default=None, max_length=200)
    start: bool = True
    parent: str | None = Field(default=None, max_length=36, description="Oberaufgabe (gemeinsamer Bereich)")


class TeamTaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=50_000)
    category: TaskCategory = TaskCategory.RESEARCH
    risk_level: RiskLevel = RiskLevel.LOW
    complexity: TaskComplexity | None = None  # None = nicht eingestuft = complex für alle Teilaufgaben


class RouteRequest(BaseModel):
    category: TaskCategory
    risk_level: RiskLevel = RiskLevel.LOW
    complexity: Literal["simple", "normal", "complex"] = "normal"
    parts: int = Field(default=1, ge=1, le=20, description="Anzahl unabhängiger Teilaufgaben")
    open_questions: list[str] = Field(default_factory=list, max_length=20)


class OrchestratorMessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=50_000)
    to_agent: str | None = Field(default=None, max_length=200)
    message_type: MessageType = MessageType.INSTRUCTION


class ReviewRequest(BaseModel):
    accepted: bool
    notes: str = Field(min_length=3, max_length=10_000)
