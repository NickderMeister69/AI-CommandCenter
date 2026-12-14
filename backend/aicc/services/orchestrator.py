"""Claude Code als Orchestrator: Aufgaben delegieren, Nachrichten senden, Ergebnisse prüfen.

Diese Funktionen werden ausschließlich über den Orchestrator-Zugang (`/api/orchestrator/…`,
geschützt durch das lokale Token) bzw. den MCP-Server des Command Centers aufgerufen. Jede Aktion
wird mit dem Absender „Orchestrator (Claude Code)“ protokolliert – es sind echte Aktionen von Claude
Code, keine simulierte Kommunikation.

Grenzen (bewusst):
- Claude Code darf nur **lokale Modelle** (Ollama) als Agenten anlegen. Agenten, die Programme
  ausführen (CLI), legt nur der Benutzer in der Oberfläche an.
- Ein Lauf schließt eine Aufgabe nie selbst ab; abgeschlossen wird über das Qualitätsgate.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from aicc.domain.enums import (
    ActorKind,
    AgentKind,
    CheckKind,
    CheckStatus,
    MessageStatus,
    MessageType,
    RecipientKind,
    RiskLevel,
    TaskCategory,
    TaskComplexity,
    TaskStatus,
)
from aicc.models import Agent, Approval, Message, Project, QualityCheck, Run, Task, TaskWorktree
from aicc.runner.manager import RunManager
from aicc.schemas import AgentCreate, AssignmentCreate, CheckReport, TaskCreate, TaskTransition
from aicc.services import agents, attempts, benchmark, messages, release, tasks, team
from aicc.services.errors import ConflictError, NotFoundError, ValidationFailedError

ORCHESTRATOR_ID = "claude-code"
REVIEW_CHECK = "Review (Claude Code)"
ORCH = ActorKind.ORCHESTRATOR


def find_agent(session: Session, ref: str) -> Agent:
    """Agent über ID oder Namen (ohne Groß-/Kleinschreibung)."""
    agent = session.get(Agent, ref)
    if agent is None:
        for candidate in session.scalars(select(Agent)):
            if candidate.name.casefold() == ref.strip().casefold():
                return candidate
        raise NotFoundError(f"Agent „{ref}“ nicht gefunden.")
    return agent


def find_project(session: Session, ref: str | None) -> Project | None:
    if not ref:
        return None
    project = session.get(Project, ref)
    if project is not None:
        return project
    for candidate in session.scalars(select(Project)):
        if candidate.name.casefold() == ref.strip().casefold():
            return candidate
    raise NotFoundError(f"Projekt „{ref}“ nicht gefunden.")


def create_local_agent(
    session: Session,
    *,
    name: str,
    model: str,
    capabilities: list[str],
    system_prompt: str | None,
    base_url: str | None = None,
) -> Agent:
    config: dict[str, Any] = {"model": model}
    if system_prompt:
        config["system_prompt"] = system_prompt
    if base_url:
        config["base_url"] = base_url
    agent = agents.create(
        session,
        AgentCreate(
            name=name,
            provider="Ollama",
            model=model,
            adapter_type="ollama",
            kind=AgentKind.LOCAL,
            capabilities=capabilities,
            permissions=[],
            config=config,
        ),
        actor=ORCH,
    )
    return agent


def delegate(
    session: Session,
    runner: RunManager,
    *,
    agent_ref: str,
    title: str,
    description: str,
    category: TaskCategory,
    risk_level: RiskLevel,
    complexity: release.Complexity,
    reason: str,
    project_ref: str | None,
    start: bool,
    parent_id: str | None = None,
) -> tuple[Task, Run | None]:
    agent = find_agent(session, agent_ref)
    # Vor dem Anlegen prüfen: eine abgelehnte Delegation hinterlässt keine Aufgabe (ADR 0031).
    release.ensure_not_weaker_than_parent(session, parent_id, risk_level, complexity)
    release.ensure_delegation(session, agent, category, risk_level, complexity)
    project = find_project(session, project_ref)
    task = tasks.create(
        session,
        TaskCreate(
            title=title,
            description=description,
            category=category,
            risk_level=risk_level,
            complexity=TaskComplexity(complexity),
            project_id=project.id if project else None,
            parent_id=parent_id,
        ),
        actor_kind=ORCH,
    )
    task = tasks.assign(session, task.id, AssignmentCreate(agent_id=agent.id, reason=reason), actor=ORCH)
    run = runner.start_run(session, task.id, actor=ORCH) if start else None
    session.refresh(task)
    return task, run


def create_team_task(
    session: Session,
    *,
    title: str,
    description: str,
    category: TaskCategory,
    risk_level: RiskLevel,
    complexity: TaskComplexity | None = None,
) -> Task:
    """Gemeinsamer Aufgabenbereich (ADR 0019): Teilaufgaben darunter per delegate(parent_id=…).

    Teilaufgaben dürfen nicht unter Risiko und Komplexität des Bereichs liegen; ohne Einstufung (None) gilt
    der Bereich als complex, seine Teilaufgaben brauchen dann complex und mindestens `review`."""
    return tasks.create(
        session,
        TaskCreate(
            title=title,
            description=description,
            category=category,
            risk_level=risk_level,
            complexity=complexity,
        ),
        actor_kind=ORCH,
    )


def send_message(
    session: Session,
    *,
    task_id: str,
    content: str,
    to_agent_ref: str | None,
    message_type: MessageType,
) -> Message:
    task = tasks.get(session, task_id)
    if to_agent_ref:
        recipient_kind, recipient_id = RecipientKind.AGENT, find_agent(session, to_agent_ref).id
    else:
        recipient_kind, recipient_id = RecipientKind.TEAM, None
    return messages.record_orchestrator_message(
        session,
        task_id=task.id,
        orchestrator_id=ORCHESTRATOR_ID,
        recipient_kind=recipient_kind,
        recipient_agent_id=recipient_id,
        message_type=message_type,
        content=content,
    )


def review(session: Session, *, task_id: str, accepted: bool, notes: str) -> tuple[Task, list[str]]:
    """Ergebnis prüfen: legt die Prüfung „Review (Claude Code)“ an bzw. meldet sie.

    Angenommen → Versuch, die Aufgabe über das Qualitätsgate abzuschließen (Gründe, falls es blockiert).
    Abgelehnt → zurück in Bearbeitung (Nacharbeit) mit Begründung.
    """
    if len(notes.strip()) < 3:
        raise ValidationFailedError("Bitte eine kurze Begründung für das Review angeben.")
    task = tasks.get(session, task_id)
    if task.status is not TaskStatus.IN_REVIEW:
        raise ConflictError(f"Review nur im Status „in Prüfung“ möglich (aktuell: {task.status.value}).")
    check = session.scalar(
        select(QualityCheck).where(QualityCheck.task_id == task.id, QualityCheck.name == REVIEW_CHECK)
    )
    if check is None:
        check = QualityCheck(task_id=task.id, name=REVIEW_CHECK, kind=CheckKind.REVIEW, required=True)
        session.add(check)
        session.flush()
    tasks.report_check(
        session,
        check.id,
        CheckReport(status=CheckStatus.PASSED if accepted else CheckStatus.FAILED, details=notes),
        actor=ORCH,
        actor_id=ORCHESTRATOR_ID,
    )
    session.refresh(task)
    reasons: list[str] = []
    target = TaskStatus.SUCCEEDED if accepted else TaskStatus.IN_PROGRESS
    reason = f"Review Claude Code: {notes}"
    if not accepted and attempts.review_rejections(session, task.id) >= attempts.MAX_REVIEW_REJECTIONS - 1:
        # Dritte Ablehnung: keine weitere Nacharbeitsrunde (ADR 0028, Punkt 3).
        target = TaskStatus.FAILED
        limit = attempts.MAX_REVIEW_REJECTIONS
        reason = f"Review-Limit {limit}/{limit} erreicht: {notes}"
    try:
        task = tasks.transition(
            session,
            task.id,
            TaskTransition(to=target, reason=reason, expected_version=task.version),
            actor=ORCH,
        )
    except ConflictError as exc:
        session.rollback()
        reasons = [exc.message, *exc.details]
        task = tasks.get(session, task_id)
    if task.status is TaskStatus.SUCCEEDED and task.responsible_agent_id:
        # Korrekturquote fließt sofort in die Stufe ein, nicht erst beim nächsten Benchmark.
        benchmark.refresh_level(session, task.responsible_agent_id, task.category)
    return task, reasons


def summary(session: Session, task: Task) -> dict[str, Any]:
    """Kompakte Sicht auf eine Aufgabe für Claude Code (ohne komplette Verläufe)."""
    run = session.scalar(select(Run).where(Run.task_id == task.id).order_by(Run.created_at.desc()))
    msgs = list(
        session.scalars(
            select(Message).where(Message.task_id == task.id).order_by(Message.created_at.desc()).limit(10)
        )
    )
    agent = session.get(Agent, task.responsible_agent_id) if task.responsible_agent_id else None
    return {
        "task_id": task.id,
        "title": task.title,
        "status": task.status.value,
        "status_reason": task.status_reason,
        "complexity": task.complexity.value if task.complexity else None,
        "agent": agent.name if agent else None,
        "result": (task.result or "")[-6000:] or None,
        "last_run": None
        if run is None
        else {"run_id": run.id, "status": run.status.value, "error": run.error, "lines": run.output_lines},
        "worktree": _worktree_view(session, task.id),
        "approvals": [
            {"id": a.id, "action": a.action.value, "status": a.status.value, "result": a.result}
            for a in session.scalars(
                select(Approval)
                .where(Approval.task_id == task.id)
                .order_by(Approval.created_at.desc())
                .limit(5)
            )
        ],
        "subtasks": [
            {
                "task_id": c.id,
                "title": c.title,
                "status": c.status.value,
                "agent": _agent_name(session, c.responsible_agent_id),
            }
            for c in session.scalars(select(Task).where(Task.parent_id == task.id).order_by(Task.created_at))
        ],
        "messages": [
            {
                "from": team.sender_label(session, m),
                "to": _agent_name(session, m.recipient_agent_id) or m.recipient_kind.value,
                "type": m.message_type.value,
                "content": m.content[:1500],
                "status": m.status.value if isinstance(m.status, MessageStatus) else str(m.status),
            }
            for m in reversed(msgs)
        ],
    }


def _agent_name(session: Session, agent_id: str | None) -> str | None:
    agent = session.get(Agent, agent_id) if agent_id else None
    return agent.name if agent else None


def _worktree_view(session: Session, task_id: str) -> dict[str, Any] | None:
    wt = session.get(TaskWorktree, task_id)
    if wt is None:
        return None
    return {"branch": wt.branch, "status": wt.status.value, "path": wt.path}
