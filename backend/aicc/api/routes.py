"""REST- und WebSocket-Endpunkte."""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import sys
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Header, Query, Request, Response, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.orm import Session

from aicc import __version__
from aicc.adapters import registry
from aicc.adapters.base import AdapterConfigError
from aicc.db import current_revision
from aicc.domain import session_state
from aicc.domain.enums import ActorKind, ObservedStatus, ProjectStatus, TaskCategory, TaskStatus
from aicc.domain.paths import path_key
from aicc.models import (
    ClaudeProfile,
    Event,
    ObservedAgent,
    ObservedDelegation,
    ObservedSession,
    ObservedToolCall,
    Project,
    ProjectPath,
    Run,
    Task,
    TaskWorktree,
    utcnow,
)
from aicc.runner.manager import RunManager
from aicc.schemas import (
    ActionResultRead,
    AdapterTypeRead,
    AgentCreate,
    AgentRead,
    AgentUpdate,
    ApprovalCreate,
    ApprovalDecision,
    ApprovalRead,
    AssignmentCreate,
    AssignmentRead,
    BenchmarkStart,
    CheckCreate,
    CheckRead,
    CheckReport,
    ClaudeAccountsRead,
    ClaudeProfileCreate,
    ClaudeProfileRead,
    DelegateRequest,
    DiffRead,
    EventRead,
    GateRead,
    HealthRead,
    LaunchRequest,
    LevelUpdate,
    MessageRead,
    ObservedAgentRead,
    ObservedDelegationRead,
    ObservedSessionDetail,
    ObservedSessionRead,
    ObservedToolCallRead,
    OllamaModelRead,
    OrchestratorAgentCreate,
    OrchestratorMessageCreate,
    ProjectCreate,
    ProjectPathCreate,
    ProjectRead,
    ProjectUpdate,
    ReviewRequest,
    RouteRequest,
    RoutingDecisionRead,
    RunLog,
    RunRead,
    SessionStateRead,
    TaskCreate,
    TaskDetail,
    TaskRead,
    TaskResultSubmit,
    TaskTransition,
    TaskUpdate,
    TeamTaskCreate,
    UsageOverviewRead,
    UsageSummaryRow,
    UserMessageCreate,
    WorktreeRead,
)
from aicc.services import (
    agents,
    approvals,
    attempts,
    benchmark,
    claude_accounts,
    events,
    load,
    messages,
    observe,
    orchestrator,
    policy,
    projects,
    tasks,
    telemetry,
    usage,
    worktrees,
)
from aicc.services.errors import (
    ConflictError,
    NotFoundError,
    UnauthorizedError,
    UnavailableError,
    ValidationFailedError,
)
from aicc.services.events import EventHub, event_to_dict

router = APIRouter(prefix="/api")
ws_router = APIRouter()


def get_session(request: Request) -> Iterator[Session]:
    session: Session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()


SessionDep = Annotated[Session, Depends(get_session)]


def get_runner(request: Request) -> RunManager:
    runner: RunManager = request.app.state.runner
    return runner


RunnerDep = Annotated[RunManager, Depends(get_runner)]


def _task_read(session: Session, task: Task) -> TaskRead:
    return TaskRead.model_validate(task).model_copy(
        update={"depends_on": tasks.dependencies_of(session, task.id)}
    )


def _task_detail(session: Session, task: Task) -> TaskDetail:
    base = _task_read(session, task)
    return TaskDetail(
        **base.model_dump(),
        assignments=[AssignmentRead.model_validate(a) for a in tasks.assignments_of(session, task.id)],
        checks=[CheckRead.model_validate(c) for c in task.checks],
        attempts=task.attempts,
        round_attempts=attempts.round_attempts(session, task.id),
        max_run_attempts=attempts.MAX_RUN_ATTEMPTS,
    )


# ------------------------------------------------------------------ System
@router.get("/health", response_model=HealthRead)
def health(request: Request) -> HealthRead:
    hub: EventHub = request.app.state.hub
    return HealthRead(
        status="ok",
        version=__version__,
        schema_revision=current_revision(request.app.state.engine),
        websocket_subscribers=hub.subscriber_count,
        desktop=getattr(request.app.state, "shutdown", None) is not None,
    )


@router.post("/system/shutdown", response_model=ActionResultRead, status_code=202)
def shutdown(request: Request, session: SessionDep) -> ActionResultRead:
    """Beendet das Command Center (nur in der Desktop-App). Laufende Läufe werden abgebrochen."""
    stop = getattr(request.app.state, "shutdown", None)
    if stop is None:
        raise ConflictError("Beenden geht nur in der Desktop-App – sonst das Konsolenfenster schließen.")
    running = request.app.state.runner.active_count()
    events.record(session, "system.shutdown", actor_kind=ActorKind.USER, data={"active_runs": running})
    session.commit()
    stop()
    note = f" {running} laufende(r) Lauf/Läufe werden abgebrochen." if running else ""
    return ActionResultRead(message="Command Center wird beendet." + note)


@router.get("/adapters/ollama/models", response_model=list[OllamaModelRead])
def ollama_models(base_url: str | None = None) -> list[OllamaModelRead]:
    """Installierte lokale Modelle laut Ollama (`GET /api/tags`)."""
    from aicc.adapters import ollama

    try:
        models = ollama.list_models(base_url)
    except AdapterConfigError as exc:
        raise ValidationFailedError(str(exc)) from exc
    except (OSError, ValueError) as exc:
        raise UnavailableError(
            f"Ollama ist nicht erreichbar ({exc}). Läuft „ollama serve“ bzw. die Ollama-App?"
        ) from exc
    return [OllamaModelRead.model_validate(m) for m in models]


@router.get("/adapters", response_model=list[AdapterTypeRead])
def list_adapters() -> list[AdapterTypeRead]:
    result = []
    for i in registry.catalog():
        impl = registry.implementation(i.type_name)
        result.append(
            AdapterTypeRead(
                type_name=i.type_name,
                display_name=i.display_name,
                implemented=i.implemented,
                interface=i.interface,
                note=i.note,
                capabilities=asdict(i.capabilities),
                config_help=i.config_help,
                required_permission=impl.required_permission if impl is not None else None,
            )
        )
    return result


# ------------------------------------------------------------------ Agenten
@router.get("/agents", response_model=list[AgentRead])
def list_agents(session: SessionDep) -> list[AgentRead]:
    return [agents.to_read(session, a) for a in agents.list_all(session)]


@router.post("/agents", response_model=AgentRead, status_code=201)
def create_agent(payload: AgentCreate, session: SessionDep) -> AgentRead:
    return agents.to_read(session, agents.create(session, payload))


@router.get("/agents/{agent_id}", response_model=AgentRead)
def get_agent(agent_id: str, session: SessionDep) -> AgentRead:
    return agents.to_read(session, agents.get(session, agent_id))


@router.patch("/agents/{agent_id}", response_model=AgentRead)
def update_agent(agent_id: str, payload: AgentUpdate, session: SessionDep) -> AgentRead:
    return agents.to_read(session, agents.update(session, agent_id, payload))


@router.delete("/agents/{agent_id}", response_model=ActionResultRead)
def delete_agent(agent_id: str, session: SessionDep) -> ActionResultRead:
    """Löscht einen Agenten ohne Verlauf; mit Verlauf 409 (dann deaktivieren)."""
    name = agents.delete(session, agent_id)
    return ActionResultRead(message=f"Agent „{name}“ gelöscht.")


@router.post("/agents/{agent_id}/enable", response_model=AgentRead)
def enable_agent(agent_id: str, session: SessionDep) -> AgentRead:
    return agents.to_read(session, agents.set_enabled(session, agent_id, True))


@router.post("/agents/{agent_id}/disable", response_model=AgentRead)
def disable_agent(agent_id: str, session: SessionDep) -> AgentRead:
    return agents.to_read(session, agents.set_enabled(session, agent_id, False))


@router.post("/agents/{agent_id}/health", response_model=AgentRead)
def check_agent_health(agent_id: str, session: SessionDep) -> AgentRead:
    return agents.to_read(session, agents.check_health(session, agent_id))


# ------------------------------------------------------------------ Benchmark & Freigabestufen
@router.get("/benchmark/tasks")
def list_benchmark_tasks(request: Request) -> list[dict[str, Any]]:
    root = Path(request.app.state.settings.benchmarks_dir)
    return [b.summary() for b in benchmark.load_all(root)]


@router.post("/benchmark/runs", status_code=202)
def start_benchmark(
    payload: BenchmarkStart, request: Request, session: SessionDep, runner: RunnerDep
) -> dict[str, Any]:
    rows = benchmark.start(
        session,
        runner,
        Path(request.app.state.settings.benchmarks_dir),
        Path(request.app.state.settings.benchmark_work_dir),
        agent_id=payload.agent_id,
        benchmark_ids=payload.benchmark_ids,
        category=payload.category,
        repeat=payload.repeat,
    )
    return {"queued": len(rows)}


@router.get("/benchmark/runs")
def list_benchmark_runs(session: SessionDep, runner: RunnerDep) -> list[dict[str, Any]]:
    benchmark.advance(session, runner)
    return benchmark.recent_runs(session)


@router.get("/benchmark/profiles")
def benchmark_profiles(session: SessionDep) -> list[dict[str, Any]]:
    return benchmark.profiles(session)


@router.put("/agents/{agent_id}/levels/{category}", response_model=ActionResultRead)
def set_agent_level(
    agent_id: str, category: TaskCategory, payload: LevelUpdate, session: SessionDep
) -> ActionResultRead:
    row = benchmark.set_level(session, agent_id, category, payload.level, payload.reason)
    return ActionResultRead(message=f"Stufe für {category.value} auf {row.level.value} gesetzt.")


@router.delete("/agents/{agent_id}/levels/{category}", response_model=ActionResultRead)
def reset_agent_level(agent_id: str, category: TaskCategory, session: SessionDep) -> ActionResultRead:
    level = benchmark.reset_level(session, agent_id, category)
    return ActionResultRead(message=f"Festlegung aufgehoben – automatisch ermittelt: {level.value}.")


# ------------------------------------------------------------------ Projekte
@router.get("/projects", response_model=list[ProjectRead])
def list_projects(session: SessionDep, status: ProjectStatus | None = None) -> list[ProjectRead]:
    return [ProjectRead.model_validate(p) for p in projects.list_all(session, status)]


@router.post("/projects", response_model=ProjectRead, status_code=201)
def create_project(payload: ProjectCreate, session: SessionDep) -> ProjectRead:
    return ProjectRead.model_validate(projects.create(session, payload))


@router.get("/projects/{project_id}", response_model=ProjectRead)
def get_project(project_id: str, session: SessionDep) -> ProjectRead:
    return ProjectRead.model_validate(projects.get(session, project_id))


@router.patch("/projects/{project_id}", response_model=ProjectRead)
def update_project(project_id: str, payload: ProjectUpdate, session: SessionDep) -> ProjectRead:
    return ProjectRead.model_validate(projects.update(session, project_id, payload))


@router.post("/projects/{project_id}/paths", response_model=ProjectRead, status_code=201)
def add_project_path(project_id: str, payload: ProjectPathCreate, session: SessionDep) -> ProjectRead:
    projects.add_path(session, project_id, payload)
    return ProjectRead.model_validate(projects.get(session, project_id))


@router.delete("/projects/{project_id}/paths/{path_id}", response_model=ProjectRead)
def remove_project_path(project_id: str, path_id: int, session: SessionDep) -> ProjectRead:
    projects.remove_path(session, project_id, path_id)
    return ProjectRead.model_validate(projects.get(session, project_id))


@router.post("/projects/{project_id}/archive", response_model=ProjectRead)
def archive_project(project_id: str, session: SessionDep) -> ProjectRead:
    return ProjectRead.model_validate(projects.archive(session, project_id))


@router.post("/projects/{project_id}/reactivate", response_model=ProjectRead)
def reactivate_project(project_id: str, session: SessionDep) -> ProjectRead:
    return ProjectRead.model_validate(projects.reactivate(session, project_id))


# ------------------------------------------------------------------ Aufgaben
@router.get("/tasks", response_model=list[TaskRead])
def list_tasks(
    session: SessionDep,
    status: TaskStatus | None = None,
    agent_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
    include_benchmark: bool = False,
) -> list[TaskRead]:
    return [
        _task_read(session, t)
        for t in tasks.list_tasks(
            session, status=status, agent_id=agent_id, limit=limit, include_benchmark=include_benchmark
        )
    ]


@router.post("/tasks", response_model=TaskDetail, status_code=201)
def create_task(payload: TaskCreate, session: SessionDep) -> TaskDetail:
    return _task_detail(session, tasks.create(session, payload))


@router.get("/tasks/{task_id}", response_model=TaskDetail)
def get_task(task_id: str, session: SessionDep) -> TaskDetail:
    return _task_detail(session, tasks.get(session, task_id))


@router.patch("/tasks/{task_id}", response_model=TaskDetail)
def update_task(task_id: str, payload: TaskUpdate, session: SessionDep) -> TaskDetail:
    return _task_detail(session, tasks.update(session, task_id, payload))


@router.post("/tasks/{task_id}/transition", response_model=TaskDetail)
def transition_task(task_id: str, payload: TaskTransition, session: SessionDep) -> TaskDetail:
    return _task_detail(session, tasks.transition(session, task_id, payload))


@router.post("/tasks/{task_id}/assignments", response_model=TaskDetail, status_code=201)
def assign_task(task_id: str, payload: AssignmentCreate, session: SessionDep) -> TaskDetail:
    return _task_detail(session, tasks.assign(session, task_id, payload))


@router.post("/tasks/{task_id}/result", response_model=TaskDetail)
def submit_result(task_id: str, payload: TaskResultSubmit, session: SessionDep) -> TaskDetail:
    return _task_detail(session, tasks.submit_result(session, task_id, payload))


@router.get("/tasks/{task_id}/gate", response_model=GateRead)
def get_gate(task_id: str, session: SessionDep) -> GateRead:
    result = tasks.evaluate(session, tasks.get(session, task_id))
    return GateRead(passed=result.passed, reasons=result.reasons)


@router.post("/tasks/{task_id}/checks", response_model=CheckRead, status_code=201)
def add_check(task_id: str, payload: CheckCreate, session: SessionDep) -> CheckRead:
    return CheckRead.model_validate(tasks.add_check(session, task_id, payload))


@router.post("/checks/{check_id}/report", response_model=CheckRead)
def report_check(check_id: int, payload: CheckReport, session: SessionDep) -> CheckRead:
    return CheckRead.model_validate(tasks.report_check(session, check_id, payload))


@router.post("/tasks/{task_id}/checks/run", response_model=list[CheckRead], status_code=202)
def run_checks(task_id: str, session: SessionDep, runner: RunnerDep) -> list[CheckRead]:
    """Führt die Prüfbefehle des Projekts aus (im Hintergrund); Ergebnisse kommen per Ereignis."""
    return [CheckRead.model_validate(c) for c in runner.run_checks(session, task_id)]


# ------------------------------------------------------------------ Worktrees und Freigaben
@router.get("/tasks/{task_id}/worktree", response_model=WorktreeRead | None)
def get_worktree(task_id: str, session: SessionDep) -> WorktreeRead | None:
    tasks.get(session, task_id)
    data = worktrees.summary(session, task_id)
    return WorktreeRead.model_validate(data) if data is not None else None


@router.get("/tasks/{task_id}/worktree/diff", response_model=DiffRead)
def get_worktree_diff(task_id: str, session: SessionDep) -> DiffRead:
    try:
        return DiffRead(text=worktrees.diff(session, task_id))
    except worktrees.GitError as exc:
        raise ConflictError(str(exc)) from exc


@router.post("/tasks/{task_id}/approvals", response_model=ApprovalRead, status_code=201)
def request_approval(task_id: str, body: ApprovalCreate, session: SessionDep) -> ApprovalRead:
    approval = approvals.request(
        session, task_id=task_id, action=body.action, reason=body.reason, actor=ActorKind.USER
    )
    return ApprovalRead.model_validate(approval)


@router.get("/approvals", response_model=list[ApprovalRead])
def list_approvals(
    session: SessionDep, task_id: str | None = None, pending_only: bool = False
) -> list[ApprovalRead]:
    rows = approvals.list_for(session, task_id=task_id, pending_only=pending_only)
    return [ApprovalRead.model_validate(a) for a in rows]


@router.post("/approvals/{approval_id}/decide", response_model=ApprovalRead)
def decide_approval(approval_id: str, body: ApprovalDecision, session: SessionDep) -> ApprovalRead:
    """Nur über die Benutzer-API erreichbar – Claude Code kann Freigaben anfragen, nicht erteilen."""
    approval = approvals.decide(session, approval_id, approve=body.approve, note=body.note)
    return ApprovalRead.model_validate(approval)


# ------------------------------------------------------------------ Läufe
@router.get("/tasks/{task_id}/runs", response_model=list[RunRead])
def list_runs(task_id: str, session: SessionDep) -> list[RunRead]:
    tasks.get(session, task_id)
    rows = session.scalars(select(Run).where(Run.task_id == task_id).order_by(Run.created_at.desc()))
    retries: dict[str, dict[str, Any]] = {}
    skipped: dict[str, str] = {}
    for ev in session.scalars(
        select(Event).where(Event.task_id == task_id, Event.type.in_(("run.retry", "run.retry_skipped")))
    ):
        if ev.type == "run.retry" and ev.data.get("run_id"):
            retries[ev.data["run_id"]] = ev.data
        elif ev.type == "run.retry_skipped" and ev.data.get("retry_of"):
            skipped[ev.data["retry_of"]] = str(ev.data.get("reason") or "")
    result = []
    for r in rows:
        retry = retries.get(r.id, {})
        result.append(
            RunRead.model_validate(r).model_copy(
                update={
                    "retry_of": retry.get("retry_of"),
                    "attempt": retry.get("attempt"),
                    "retry_skipped_reason": skipped.get(r.id),
                }
            )
        )
    return result


@router.post("/tasks/{task_id}/runs", response_model=RunRead, status_code=202)
def start_run(task_id: str, session: SessionDep, runner: RunnerDep) -> RunRead:
    return RunRead.model_validate(runner.start_run(session, task_id))


def _get_run(session: Session, run_id: str) -> Run:
    run = session.get(Run, run_id)
    if run is None:
        raise NotFoundError(f"Lauf {run_id} nicht gefunden.")
    return run


@router.get("/runs/{run_id}", response_model=RunRead)
def get_run(run_id: str, session: SessionDep) -> RunRead:
    return RunRead.model_validate(_get_run(session, run_id))


@router.post("/runs/{run_id}/cancel", response_model=RunRead, status_code=202)
def cancel_run(run_id: str, session: SessionDep, runner: RunnerDep) -> RunRead:
    return RunRead.model_validate(runner.cancel_run(session, run_id))


@router.get("/runs/{run_id}/log", response_model=RunLog)
def run_log(
    run_id: str, session: SessionDep, runner: RunnerDep, tail: Annotated[int, Query(ge=1, le=5000)] = 500
) -> RunLog:
    run = _get_run(session, run_id)
    lines, total = runner.read_log(run, tail)
    return RunLog(run_id=run.id, lines=lines, total_lines=total, truncated=total > len(lines))


# ------------------------------------------------------------------ Nachrichten
@router.get("/tasks/{task_id}/messages", response_model=list[MessageRead])
def list_messages(task_id: str, session: SessionDep) -> list[MessageRead]:
    return [MessageRead.model_validate(m) for m in messages.list_for_task(session, task_id)]


@router.post("/tasks/{task_id}/messages", response_model=MessageRead, status_code=201)
def post_message(task_id: str, payload: UserMessageCreate, session: SessionDep) -> MessageRead:
    return MessageRead.model_validate(messages.post_user_message(session, task_id, payload))


# ------------------------------------------------------------------ Ereignisse & Verbrauch
@router.get("/events", response_model=list[EventRead])
def list_events(
    session: SessionDep,
    after_id: int | None = None,
    task_id: str | None = None,
    agent_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[EventRead]:
    found = events.list_events(session, after_id=after_id, task_id=task_id, agent_id=agent_id, limit=limit)
    return [EventRead.model_validate(e) for e in found]


@router.get("/usage/summary", response_model=list[UsageSummaryRow])
def usage_summary(session: SessionDep) -> list[UsageSummaryRow]:
    return usage.summary_by_agent(session)


# ------------------------------------------------------------------ Beobachtete Claude-Code-Sitzungen
@router.post("/observe/claude-code", status_code=204, response_class=Response)
def observe_claude_code(
    request: Request,
    session: SessionDep,
    payload: Annotated[dict[str, Any], Body()],
    x_aicc_hook_token: Annotated[str | None, Header()] = None,
    x_aicc_account: Annotated[str | None, Header()] = None,
    x_aicc_capture: Annotated[str | None, Header()] = None,
) -> Response:
    """Empfängt Claude-Code-Hook-Ereignisse (HTTP-Hook). Antwortet immer ohne Inhalt (204),
    damit Claude Code nichts in den Kontext übernimmt."""
    if not observe.token_matches(request.app.state.hook_token, x_aicc_hook_token):
        return Response(status_code=401)
    observe.ingest(
        session,
        payload,
        account=observe.normalize_account(x_aicc_account),
        capture=observe.normalize_capture(x_aicc_capture),
        peer=(request.client.port, request.url.port or 0) if request.client else None,
    )
    return Response(status_code=204)


@dataclass(frozen=True)
class _ProjectIndex:
    """Zuordnung beobachteter Sitzungen zu Projekten (ADR 0029); archivierte Projekte ordnen nichts zu."""

    names: dict[str, str]
    worktrees: list[tuple[str, str | None]]
    roots: list[tuple[str, str | None]]

    def match(self, cwd: str | None) -> tuple[str | None, str | None]:
        project_id = observe.match_project(cwd, self.worktrees, self.roots)
        return (self.names[project_id], project_id) if project_id else (None, None)


def _project_paths(session: Session) -> _ProjectIndex:
    active = {p.id: p.name for p in session.scalars(select(Project)) if p.status is ProjectStatus.ACTIVE}
    roots = [
        (pp.path_key, pp.project_id if pp.project_id in active else None)
        for pp in session.scalars(select(ProjectPath))
    ]
    worktrees = [
        (path_key(w.path), w.project_id if w.project_id in active else None)
        for w in session.scalars(select(TaskWorktree))
    ]
    return _ProjectIndex(active, worktrees, roots)


def _observed_read(
    session: Session, obs: ObservedSession, project_paths: _ProjectIndex
) -> ObservedSessionRead:
    agents_rows = list(
        session.scalars(
            select(ObservedAgent).where(ObservedAgent.session_id == obs.id).order_by(ObservedAgent.started_at)
        )
    )
    delegations = session.scalars(
        select(ObservedDelegation)
        .where(ObservedDelegation.session_id == obs.id)
        .order_by(ObservedDelegation.created_at)
    )
    project_name, project_id = project_paths.match(obs.cwd)
    return ObservedSessionRead.model_validate(obs).model_copy(
        update={
            "agents": [ObservedAgentRead.model_validate(a) for a in agents_rows],
            "delegations": [ObservedDelegationRead.model_validate(d) for d in delegations],
            "state": SessionStateRead.model_validate(asdict(_derived_state(obs, agents_rows))),
            "project": project_name,
            "project_id": project_id,
        }
    )


def _derived_state(obs: ObservedSession, agents_rows: list[ObservedAgent]) -> session_state.SessionState:
    open_tool = next(
        (a.current_tool for a in agents_rows if a.current_tool and a.status is not ObservedStatus.ENDED), None
    )
    return session_state.derive(obs.status, obs.last_event_at, obs.end_reason, open_tool, utcnow())


@router.get("/network/stats")
def network_stats(session: SessionDep) -> dict[str, Any]:
    """Auslastung (letzte 60 min) und Tokens je Sekunde – Agenten des Command Centers und Claude Code."""
    return {"agents": load.agent_stats(session), "observed": load.observed_stats(session)}


@router.get("/observe/sessions", response_model=list[ObservedSessionRead])
def list_observed_sessions(
    session: SessionDep,
    active_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ObservedSessionRead]:
    stmt = select(ObservedSession).order_by(ObservedSession.last_event_at.desc()).limit(limit)
    if active_only:
        # „Offen“ = nicht beendet und in den letzten 12 Stunden gemeldet. Ältere Sitzungen ohne
        # SessionEnd (z. B. Fenster geschlossen, nur Telemetrie) gelten nicht mehr als offen.
        stmt = stmt.where(
            ObservedSession.status != ObservedStatus.ENDED,
            ObservedSession.last_event_at >= utcnow() - observe.STALE_AFTER,
        )
    paths = _project_paths(session)
    return [_observed_read(session, o, paths) for o in session.scalars(stmt)]


@router.get("/observe/sessions/{session_id}", response_model=ObservedSessionDetail)
def get_observed_session(
    session_id: str, session: SessionDep, limit: Annotated[int, Query(ge=1, le=2000)] = 300
) -> ObservedSessionDetail:
    obs = session.get(ObservedSession, session_id)
    if obs is None:
        raise NotFoundError(f"Beobachtete Sitzung {session_id} nicht gefunden.")
    calls = list(
        session.scalars(
            select(ObservedToolCall)
            .where(ObservedToolCall.session_id == obs.id)
            .order_by(ObservedToolCall.started_at.desc(), ObservedToolCall.id.desc())
            .limit(limit)
        )
    )
    base = _observed_read(session, obs, _project_paths(session))
    return ObservedSessionDetail.model_validate(
        {
            **base.model_dump(),
            "tool_calls": [ObservedToolCallRead.model_validate(c) for c in calls],
            "usage": telemetry.session_breakdown(session, obs.id),
        }
    )


@router.get("/observe/usage", response_model=UsageOverviewRead)
def observed_usage(session: SessionDep, days: Annotated[int, Query(ge=0, le=90)] = 7) -> UsageOverviewRead:
    return UsageOverviewRead.model_validate(telemetry.usage_overview(session, days=days))


# ------------------------------------------------------------------ OpenTelemetry (OTLP/HTTP, JSON)
_OTLP_MAX_BYTES = 8 * 1024 * 1024


@router.post("/otel/v1/logs")
async def otlp_logs(request: Request) -> Response:
    """Empfängt Ereignis-Exporte von Claude Code (OTEL_EXPORTER_OTLP_PROTOCOL=http/json).

    Antwort laut OTLP: 200 mit leerem ExportLogsServiceResponse. Protobuf wird nicht unterstützt
    (415), damit ein falsch konfigurierter Export auffällt statt still zu verschwinden.
    """
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type != "application/json":
        return Response(
            content=json.dumps({"detail": "Nur OTLP/HTTP mit JSON (http/json) wird unterstützt."}),
            status_code=415,
            media_type="application/json",
        )
    raw = await request.body()
    if request.headers.get("content-encoding", "").lower() == "gzip":
        try:
            raw = gzip.decompress(raw)
        except OSError as exc:
            raise ValidationFailedError("gzip-Inhalt nicht lesbar.") from exc
    if len(raw) > _OTLP_MAX_BYTES:
        return Response(status_code=413)
    try:
        payload = json.loads(raw or b"{}")
    except json.JSONDecodeError as exc:
        raise ValidationFailedError("Kein gültiges JSON.") from exc
    factory = request.app.state.session_factory

    def _ingest() -> None:
        with factory() as db:
            telemetry.ingest_logs(db, payload)

    await asyncio.to_thread(_ingest)
    return Response(content="{}", status_code=200, media_type="application/json")


# ------------------------------------------------------------------ Claude-Code-Konten
def _host(request: Request) -> claude_accounts.ClaudeHost:
    host: claude_accounts.ClaudeHost = request.app.state.claude_host
    return host


def _profile_read(
    request: Request, session: Session, profile: ClaudeProfile, default_id: int | None, *, refresh: bool
) -> ClaudeProfileRead:
    cache: claude_accounts.AuthCache = request.app.state.auth_cache
    auth = cache.get(_host(request), profile.config_dir, refresh=refresh)
    return ClaudeProfileRead.model_validate(
        {
            "id": profile.id,
            "label": profile.label,
            "config_dir": profile.config_dir,
            "effective_dir": claude_accounts.effective_dir(profile),
            "capture": profile.capture,
            "is_default": profile.id == default_id,
            "auth": {k: v for k, v in asdict(auth).items() if k != "checked_at"},
            "integration": claude_accounts.integration_status(profile),
            "activity": claude_accounts.profile_activity(session, profile.label),
        }
    )


def _accounts(request: Request, session: Session, *, refresh: bool = False) -> ClaudeAccountsRead:
    host = _host(request)
    default = claude_accounts.default_profile(session, host)
    default_id = default.id if default else None
    return ClaudeAccountsRead(
        profiles=[
            _profile_read(request, session, p, default_id, refresh=refresh)
            for p in claude_accounts.list_profiles(session)
        ],
        default_profile_id=default_id,
        default_config_dir=host.get_default_config_dir(),
        claude_available=host.claude_path() is not None,
        can_switch=sys.platform == "win32" or bool(getattr(host, "can_switch", False)),
    )


def _audit(session: Session, type_: str, profile: ClaudeProfile, **data: Any) -> None:
    events.record(
        session,
        type_,
        actor_kind=ActorKind.USER,
        data={"profile_id": profile.id, "account": profile.label, **data},
    )
    session.commit()


@router.get("/claude/accounts", response_model=ClaudeAccountsRead)
def claude_accounts_overview(
    request: Request, session: SessionDep, refresh: bool = False
) -> ClaudeAccountsRead:
    if refresh:
        request.app.state.auth_cache.clear()
    return _accounts(request, session, refresh=refresh)


@router.post("/claude/profiles", response_model=ClaudeAccountsRead, status_code=201)
def create_claude_profile(
    request: Request, session: SessionDep, body: ClaudeProfileCreate
) -> ClaudeAccountsRead:
    profile = claude_accounts.create_profile(
        session, label=body.label, config_dir=body.config_dir, capture=body.capture
    )
    _audit(session, "claude.account.created", profile)
    return _accounts(request, session)


@router.delete("/claude/profiles/{profile_id}", response_model=ClaudeAccountsRead)
def delete_claude_profile(request: Request, session: SessionDep, profile_id: int) -> ClaudeAccountsRead:
    profile = claude_accounts.get_profile(session, profile_id)
    _audit(session, "claude.account.deleted", profile)
    claude_accounts.delete_profile(session, profile_id)
    return _accounts(request, session)


@router.post("/claude/profiles/{profile_id}/activate", response_model=ClaudeAccountsRead)
def activate_claude_profile(request: Request, session: SessionDep, profile_id: int) -> ClaudeAccountsRead:
    profile = claude_accounts.activate(session, _host(request), profile_id)
    _audit(session, "claude.account.activated", profile)
    return _accounts(request, session)


@router.post("/claude/profiles/{profile_id}/launch", response_model=ActionResultRead)
def launch_claude_profile(
    request: Request, session: SessionDep, profile_id: int, body: LaunchRequest
) -> ActionResultRead:
    profile = claude_accounts.launch(
        session, _host(request), profile_id, cwd=body.cwd, hook_token=request.app.state.hook_token
    )
    _audit(session, "claude.account.launched", profile, cwd=body.cwd)
    return ActionResultRead(message=f"Claude Code mit Konto „{profile.label}“ in neuem Fenster gestartet.")


@router.post("/claude/profiles/{profile_id}/setup", response_model=ActionResultRead)
def setup_claude_profile(
    request: Request, session: SessionDep, profile_id: int, telemetry_on: bool = True, mcp_on: bool = True
) -> ActionResultRead:
    profile = claude_accounts.get_profile(session, profile_id)
    message = claude_accounts.setup_integration(
        profile,
        port=request.app.state.settings.port,
        hook_token=request.app.state.hook_token,
        telemetry=telemetry_on,
        mcp=mcp_on,
    )
    _audit(session, "claude.account.setup", profile, telemetry=telemetry_on, mcp=profile.mcp_registered)
    return ActionResultRead(message=message + " Claude Code danach neu starten.")


@router.post("/claude/profiles/{profile_id}/teardown", response_model=ActionResultRead)
def teardown_claude_profile(request: Request, session: SessionDep, profile_id: int) -> ActionResultRead:
    profile = claude_accounts.get_profile(session, profile_id)
    message = claude_accounts.remove_integration(profile)
    _audit(session, "claude.account.teardown", profile)
    return ActionResultRead(message=message)


# ------------------------------------------------------------------ WebSocket
WS_BACKLOG = 1000


async def _until_disconnect(websocket: WebSocket) -> None:
    """Liest den Socket bis zur Trennung. Ohne Lesen blieben Client-Trennung und Server-Shutdown unbemerkt."""
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass  # Der Client sendet nichts Fachliches; eingehende Nachrichten werden verworfen.


@ws_router.websocket("/ws/events")
async def events_stream(websocket: WebSocket, after_id: int | None = None) -> None:
    """Live-Ereignisstrom. Mit `after_id` werden verpasste Ereignisse zuerst nachgeliefert."""
    hub: EventHub = websocket.app.state.hub
    await websocket.accept()
    queue = hub.subscribe()  # vor dem Nachladen abonnieren, damit nichts verloren geht
    disconnected = asyncio.create_task(_until_disconnect(websocket))
    next_event: asyncio.Task[dict[str, Any]] | None = None
    try:
        last_sent = after_id or 0
        if after_id is not None:
            session: Session = websocket.app.state.session_factory()
            try:
                found = events.list_events(session, after_id=after_id, limit=WS_BACKLOG, newest=True)
                backlog = [event_to_dict(e) for e in found]
            finally:
                session.close()
            for payload in backlog:
                await websocket.send_json(payload)
                last_sent = max(last_sent, int(payload["id"]))
        await websocket.send_json({"type": "stream.ready", "data": {"last_id": last_sent}})
        while True:
            next_event = asyncio.create_task(queue.get())
            await asyncio.wait({next_event, disconnected}, return_when=asyncio.FIRST_COMPLETED)
            if disconnected.done():
                break  # Client getrennt oder Server fährt herunter – reguläres Ende, kein Fehler
            payload = next_event.result()
            event_id = payload.get("id")
            if isinstance(event_id, int) and event_id <= last_sent:
                continue  # bereits mit dem Backlog gesendet
            await websocket.send_json(payload)
            if isinstance(event_id, int):
                last_sent = event_id
    except WebSocketDisconnect:
        pass  # Trennung während des Sendens: ebenfalls reguläres Ende
    finally:
        hub.unsubscribe(queue)
        pending = [t for t in (next_event, disconnected) if t is not None]
        for task in pending:
            task.cancel()
        # Abschluss abwarten (auch bei eigenem Abbruch), damit keine verwaisten Tasks bleiben
        # wait statt gather: gather ersetzt den eigenen Abbruch durch den der Kind-Tasks, die Kennung geht
        # verloren, an der anyio einen gewollten Abbruch erkennt (CancelledError drang nach außen).
        await asyncio.wait(pending)
        for task in pending:
            if not task.cancelled():
                task.exception()  # abgeholt, sonst meldet asyncio „never retrieved“
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await websocket.close()


# ------------------------------------------------------------------ Orchestrator-Zugang (Claude Code, MCP)
def _orchestrator_auth(
    request: Request, x_aicc_orchestrator_token: Annotated[str | None, Header()] = None
) -> None:
    if not observe.token_matches(request.app.state.hook_token, x_aicc_orchestrator_token):
        raise UnauthorizedError("Orchestrator-Token fehlt oder ist falsch.")


orch = APIRouter(prefix="/api/orchestrator", dependencies=[Depends(_orchestrator_auth)])


@orch.post("/agents", response_model=AgentRead, status_code=201)
def orchestrator_create_agent(body: OrchestratorAgentCreate, session: SessionDep) -> AgentRead:
    agent = orchestrator.create_local_agent(
        session,
        name=body.name,
        model=body.model,
        capabilities=body.capabilities,
        system_prompt=body.system_prompt,
    )
    return agents.to_read(session, agent)


@orch.post("/tasks", status_code=201)
def orchestrator_delegate(body: DelegateRequest, request: Request, session: SessionDep) -> dict[str, Any]:
    task, run = orchestrator.delegate(
        session,
        request.app.state.runner,
        agent_ref=body.agent,
        title=body.title,
        description=body.description,
        category=body.category,
        risk_level=body.risk_level,
        complexity=body.complexity,
        reason=body.reason,
        project_ref=body.project,
        start=body.start,
        parent_id=tasks.get(session, body.parent).id if body.parent else None,
    )
    data = orchestrator.summary(session, task)
    data["run_id"] = run.id if run else None
    return data


@orch.post("/team-tasks", status_code=201)
def orchestrator_team_task(body: TeamTaskCreate, session: SessionDep) -> dict[str, Any]:
    task = orchestrator.create_team_task(
        session,
        title=body.title,
        description=body.description,
        category=body.category,
        risk_level=body.risk_level,
        complexity=body.complexity,
    )
    return orchestrator.summary(session, task)


@orch.post("/route")
def orchestrator_route(body: RouteRequest, session: SessionDep) -> dict[str, Any]:
    result = policy.recommend(
        session,
        category=body.category,
        risk=body.risk_level,
        complexity=body.complexity,
        parts=body.parts,
        open_questions=body.open_questions,
    )
    return policy.record(
        session,
        result,
        category=body.category,
        risk=body.risk_level,
        complexity=body.complexity,
        parts=body.parts,
        open_questions=len(body.open_questions),
    )


@router.get("/routing-decisions", response_model=list[RoutingDecisionRead])
def routing_decisions(
    session: SessionDep,
    session_id: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[dict[str, Any]]:
    # Nur lesend für die Oberfläche; das Hook-Token bleibt beim Orchestrator-Endpunkt.
    return policy.decisions(session, session_id=session_id, limit=limit)


@orch.get("/routing-decisions")
def orchestrator_routing_decisions(
    session: SessionDep,
    session_id: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[dict[str, Any]]:
    return policy.decisions(session, session_id=session_id, limit=limit)


@orch.get("/tasks/{task_id}")
def orchestrator_task(task_id: str, session: SessionDep) -> dict[str, Any]:
    return orchestrator.summary(session, tasks.get(session, task_id))


@orch.post("/tasks/{task_id}/messages", response_model=MessageRead, status_code=201)
def orchestrator_message(task_id: str, body: OrchestratorMessageCreate, session: SessionDep) -> MessageRead:
    msg = orchestrator.send_message(
        session,
        task_id=task_id,
        content=body.content,
        to_agent_ref=body.to_agent,
        message_type=body.message_type,
    )
    return MessageRead.model_validate(msg)


@orch.post("/tasks/{task_id}/review")
def orchestrator_review(task_id: str, body: ReviewRequest, session: SessionDep) -> dict[str, Any]:
    task, reasons = orchestrator.review(session, task_id=task_id, accepted=body.accepted, notes=body.notes)
    data = orchestrator.summary(session, task)
    data["gate_reasons"] = reasons
    return data


@orch.post("/tasks/{task_id}/approvals", response_model=ApprovalRead, status_code=201)
def orchestrator_request_approval(task_id: str, body: ApprovalCreate, session: SessionDep) -> ApprovalRead:
    approval = approvals.request(
        session,
        task_id=task_id,
        action=body.action,
        reason=body.reason,
        actor=ActorKind.ORCHESTRATOR,
        actor_id=orchestrator.ORCHESTRATOR_ID,
    )
    return ApprovalRead.model_validate(approval)


@orch.post("/tasks/{task_id}/runs", status_code=202)
def orchestrator_start_run(task_id: str, request: Request, session: SessionDep) -> dict[str, Any]:
    run = request.app.state.runner.start_run(session, task_id, actor=ActorKind.ORCHESTRATOR)
    data = orchestrator.summary(session, tasks.get(session, task_id))
    data["run_id"] = run.id
    return data
