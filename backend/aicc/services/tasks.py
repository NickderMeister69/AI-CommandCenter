"""Aufgabenverwaltung: Anlage, Zuweisung, Statuswechsel, Ergebnisse, Qualitätsprüfungen."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from aicc.domain.enums import ActorKind, AssignmentRole, CheckStatus, TaskStatus
from aicc.domain.secrets_guard import SecretDetectedError, ensure_no_secret
from aicc.domain.task_state import (
    MIN_REASON_CANCEL_FAILED,
    CheckSnapshot,
    GateResult,
    TransitionError,
    ensure_transition,
    evaluate_gate,
)
from aicc.models import (
    Agent,
    BenchmarkRun,
    Project,
    QualityCheck,
    Task,
    TaskAssignment,
    TaskDependency,
    utcnow,
)
from aicc.schemas import (
    AssignmentCreate,
    CheckCreate,
    CheckReport,
    TaskCreate,
    TaskResultSubmit,
    TaskTransition,
    TaskUpdate,
)
from aicc.services import attempts, events, projects, release
from aicc.services.errors import ConflictError, NotFoundError, ValidationFailedError

S = TaskStatus
_COMPLETION_STATES = {S.SUCCEEDED, S.FAILED, S.CANCELLED}
_REASSIGNABLE = {S.NEW, S.PLANNED, S.WAITING, S.ASSIGNED}


def _guard_secrets(**fields: str | None) -> None:
    try:
        for name, value in fields.items():
            ensure_no_secret(name, value)
    except SecretDetectedError as exc:
        raise ValidationFailedError(str(exc)) from exc


def _check_version(task: Task, expected: int) -> None:
    if task.version != expected:
        raise ConflictError(
            f"Die Aufgabe wurde zwischenzeitlich geändert (erwartet Version {expected}, "
            f"aktuell {task.version}). Bitte neu laden."
        )


def get(session: Session, task_id: str) -> Task:
    task = session.get(Task, task_id)
    if task is None:
        raise NotFoundError(f"Aufgabe {task_id} nicht gefunden.")
    return task


def dependencies_of(session: Session, task_id: str) -> list[str]:
    return list(
        session.scalars(
            select(TaskDependency.depends_on_id)
            .where(TaskDependency.task_id == task_id)
            .order_by(TaskDependency.depends_on_id)
        )
    )


def _open_dependency_count(session: Session, task_id: str) -> int:
    stmt = (
        select(func.count())
        .select_from(TaskDependency)
        .join(Task, Task.id == TaskDependency.depends_on_id)
        .where(TaskDependency.task_id == task_id, Task.status != S.SUCCEEDED)
    )
    return int(session.scalar(stmt) or 0)


def list_tasks(
    session: Session,
    *,
    status: TaskStatus | None = None,
    agent_id: str | None = None,
    limit: int = 500,
    include_benchmark: bool = False,
) -> list[Task]:
    stmt = select(Task).order_by(Task.created_at.desc())
    if not include_benchmark:  # Benchmark-Läufe sind Messungen, keine Arbeit – eigene Seite „Benchmark“
        stmt = stmt.where(Task.id.not_in(select(BenchmarkRun.task_id)))
    if status is not None:
        stmt = stmt.where(Task.status == status)
    if agent_id is not None:
        stmt = stmt.where(Task.responsible_agent_id == agent_id)
    return list(session.scalars(stmt.limit(limit)))


def create(
    session: Session,
    payload: TaskCreate,
    *,
    actor_kind: ActorKind = ActorKind.USER,
    allow_archived_project: bool = False,  # nur der Benchmark (ADR 0029)
) -> Task:
    _guard_secrets(title=payload.title, description=payload.description)
    if payload.parent_id is not None:
        get(session, payload.parent_id)
        release.ensure_not_weaker_than_parent(
            session, payload.parent_id, payload.risk_level, payload.complexity
        )
    if payload.project_id is not None:
        project = session.get(Project, payload.project_id)
        if project is None:
            raise NotFoundError(f"Projekt {payload.project_id} nicht gefunden.")
        if not allow_archived_project:
            projects.ensure_active(project)
    dep_ids = sorted(set(payload.depends_on))
    for dep in dep_ids:
        get(session, dep)

    task = Task(
        title=payload.title,
        description=payload.description,
        category=payload.category,
        risk_level=payload.risk_level,
        complexity=payload.complexity,
        priority=payload.priority,
        parent_id=payload.parent_id,
        project_id=payload.project_id,
        created_by_kind=actor_kind,
        status=S.NEW,
    )
    session.add(task)
    session.flush()
    for dep in dep_ids:
        session.add(TaskDependency(task_id=task.id, depends_on_id=dep))
    events.record(
        session,
        "task.created",
        actor_kind=actor_kind,
        task_id=task.id,
        data={
            "title": task.title,
            "category": task.category.value,
            "risk_level": task.risk_level.value,
            "complexity": task.complexity.value if task.complexity else None,
            "priority": task.priority.value,
            "depends_on": dep_ids,
            "project_id": task.project_id,
        },
    )
    session.commit()
    return task


def update(session: Session, task_id: str, payload: TaskUpdate) -> Task:
    task = get(session, task_id)
    _check_version(task, payload.expected_version)
    if task.status in _COMPLETION_STATES:
        raise ConflictError("Abgeschlossene Aufgaben können nicht mehr bearbeitet werden.")
    changes = payload.model_dump(exclude_unset=True, exclude={"expected_version"})
    _guard_secrets(title=changes.get("title"), description=changes.get("description"))
    if changes.get("project_id") is not None and changes["project_id"] != task.project_id:
        project = session.get(Project, changes["project_id"])
        if project is None:
            raise NotFoundError(f"Projekt {changes['project_id']} nicht gefunden.")
        projects.ensure_active(project)  # in ein archiviertes Projekt nichts Neues verschieben
    if "project_id" in changes and task.status in {S.IN_PROGRESS, S.IN_REVIEW, S.BLOCKED}:
        raise ConflictError("Das Projekt kann während der Bearbeitung nicht gewechselt werden.")
    if changes.get("risk_level") is not None or "complexity" in changes:
        # Werte nach der Änderung; complexity=None setzt auf „nicht eingestuft“ zurück (= complex).
        release.ensure_not_weaker_than_parent(
            session,
            task.parent_id,
            changes.get("risk_level") or task.risk_level,
            changes.get("complexity", task.complexity),
        )
    for key, value in changes.items():
        setattr(task, key, value)
    events.record(
        session, "task.updated", actor_kind=ActorKind.USER, task_id=task.id, data={"fields": sorted(changes)}
    )
    session.commit()
    return task


def apply_status(
    session: Session, task: Task, target: TaskStatus, reason: str | None, actor: ActorKind
) -> None:
    previous = task.status
    task.status = target
    task.status_reason = reason
    now = utcnow()
    if target is S.IN_PROGRESS and task.started_at is None:
        task.started_at = now
    if target in _COMPLETION_STATES and previous not in _COMPLETION_STATES:
        # FAILED → CANCELLED behält den Zeitpunkt des Fehlschlags (Reihenfolge der Herabstufung, ADR 0027).
        task.completed_at = now
    elif previous in _COMPLETION_STATES and target not in _COMPLETION_STATES:
        task.completed_at = None
    events.record(
        session,
        "task.status_changed",
        actor_kind=actor,
        task_id=task.id,
        agent_id=task.responsible_agent_id,
        data={"from": previous.value, "to": target.value, "reason": reason},
    )


def evaluate(session: Session, task: Task) -> GateResult:
    return evaluate_gate(
        risk=release.effective_risk(session, task),  # ganze Oberaufgaben-Kette (ADR 0031, Nachtrag)
        result_text=task.result,
        checks=[CheckSnapshot(c.name, c.required, c.status) for c in task.checks],
        open_dependencies=_open_dependency_count(session, task.id),
    )


def transition(
    session: Session, task_id: str, payload: TaskTransition, *, actor: ActorKind = ActorKind.USER
) -> Task:
    task = get(session, task_id)
    _check_version(task, payload.expected_version)
    _guard_secrets(reason=payload.reason)
    try:
        ensure_transition(task.status, payload.to)
    except TransitionError as exc:
        raise ConflictError(str(exc)) from exc

    if payload.to is S.ASSIGNED and task.responsible_agent_id is None:
        raise ConflictError("Für den Status „zugewiesen“ wird ein verantwortlicher Agent benötigt.")
    if payload.to is S.IN_PROGRESS:
        if task.responsible_agent_id is None:
            raise ConflictError("Ohne verantwortlichen Agenten kann die Bearbeitung nicht beginnen.")
        open_deps = _open_dependency_count(session, task.id)
        if open_deps:
            raise ConflictError(f"{open_deps} Abhängigkeit(en) sind noch nicht erfolgreich abgeschlossen.")
    if payload.to is S.SUCCEEDED:
        gate = evaluate(session, task)
        if not gate.passed:
            events.record(
                session,
                "task.gate_rejected",
                actor_kind=actor,
                task_id=task.id,
                data={"reasons": gate.reasons},
            )
            session.commit()
            raise ConflictError("Qualitätsgate nicht bestanden.", details=gate.reasons)
    if task.status is S.FAILED and payload.to is S.CANCELLED:
        _ensure_failed_may_be_cancelled(session, task, payload.reason)
    # Review-Ablehnung; die dritte beendet die Aufgabe statt einer weiteren Runde (ADR 0028, Punkt 3).
    if (
        task.status is S.IN_REVIEW
        and payload.to is S.IN_PROGRESS
        and actor is not ActorKind.SYSTEM
        and attempts.review_rejections(session, task.id) >= attempts.MAX_REVIEW_REJECTIONS - 1
    ):
        raise ConflictError(
            f"Review-Limit erreicht ({attempts.MAX_REVIEW_REJECTIONS}/{attempts.MAX_REVIEW_REJECTIONS}). "
            "Aufgabe als fehlgeschlagen oder abgebrochen kennzeichnen statt erneut nachzuarbeiten."
        )
    if payload.to in {S.FAILED, S.CANCELLED, S.BLOCKED} and not (payload.reason and payload.reason.strip()):
        raise ValidationFailedError(f"Für den Status „{payload.to.value}“ ist eine Begründung erforderlich.")

    apply_status(session, task, payload.to, payload.reason, actor)
    session.commit()
    return task


def _ensure_failed_may_be_cancelled(session: Session, task: Task, reason: str | None) -> None:
    """FAILED → CANCELLED (ADR 0027): nie für Benchmark-Aufgaben, nur mit Begründung.

    Der Fehlschlag bleibt über das Ereignis failed → cancelled für die Herabstufung erkennbar.
    """
    if session.scalar(select(BenchmarkRun.id).where(BenchmarkRun.task_id == task.id).limit(1)) is not None:
        raise ConflictError(
            "Fehlgeschlagene Benchmark-Aufgaben können nicht abgebrochen werden.",
            details=["Das Benchmark-Ergebnis zählt als Fehlschlag und bleibt unverändert."],
        )
    if len((reason or "").strip()) < MIN_REASON_CANCEL_FAILED:
        raise ValidationFailedError(
            "Für den Abbruch einer fehlgeschlagenen Aufgabe ist eine Begründung mit mindestens "
            f"{MIN_REASON_CANCEL_FAILED} Zeichen erforderlich."
        )


def assign(
    session: Session,
    task_id: str,
    payload: AssignmentCreate,
    *,
    actor: ActorKind = ActorKind.USER,
    benchmark: bool = False,
) -> Task:
    """`benchmark` (intern, nur der Benchmark-Dienst): Benchmark-Aufgaben prüfen gerade gesperrte Agenten
    (ADR 0017) und sind von der Stufenprüfung ausgenommen. Über die API nicht erreichbar."""
    task = get(session, task_id)
    _guard_secrets(reason=payload.reason)
    agent = session.get(Agent, payload.agent_id)
    if agent is None:
        raise NotFoundError(f"Agent {payload.agent_id} nicht gefunden.")
    if not agent.enabled:
        raise ConflictError(f"Agent „{agent.name}“ ist deaktiviert.")
    if task.status in _COMPLETION_STATES:
        raise ConflictError("Abgeschlossene Aufgaben können nicht zugewiesen werden.")

    active = list(
        session.scalars(
            select(TaskAssignment).where(TaskAssignment.task_id == task.id, TaskAssignment.ended_at.is_(None))
        )
    )
    if any(a.agent_id == agent.id and a.role is payload.role for a in active):
        raise ConflictError(
            f"Agent „{agent.name}“ ist dieser Aufgabe bereits als {payload.role.value} zugewiesen."
        )

    if payload.role is AssignmentRole.RESPONSIBLE:
        # Nur der verantwortliche Agent führt Läufe aus; Risiko inklusive Oberaufgaben-Kette.
        if not (benchmark and attempts.is_benchmark_task(session, task.id)):
            release.ensure_task_release(session, agent, task)
        if task.status not in _REASSIGNABLE:
            raise ConflictError(
                "Der verantwortliche Agent kann nur in den Status neu, geplant, wartend oder zugewiesen "
                "gewechselt werden. Aufgabe bitte zuerst pausieren (Status „wartend“)."
            )
        now = utcnow()
        for a in active:
            if a.role is AssignmentRole.RESPONSIBLE:
                a.ended_at = now
        task.responsible_agent_id = agent.id

    assignment = TaskAssignment(
        task_id=task.id,
        agent_id=agent.id,
        role=payload.role,
        assigned_by_kind=actor,
        reason=payload.reason,
    )
    session.add(assignment)
    session.flush()
    events.record(
        session,
        "task.assigned",
        actor_kind=actor,
        task_id=task.id,
        agent_id=agent.id,
        data={
            "role": payload.role.value,
            "reason": payload.reason,
            "agent_name": agent.name,
            "adapter_type": agent.adapter_type,
        },
    )
    if payload.role is AssignmentRole.RESPONSIBLE and task.status is not S.ASSIGNED:
        apply_status(session, task, S.ASSIGNED, f"Zugewiesen an {agent.name}", actor)
    session.commit()
    return task


def assignments_of(session: Session, task_id: str) -> list[TaskAssignment]:
    return list(
        session.scalars(
            select(TaskAssignment).where(TaskAssignment.task_id == task_id).order_by(TaskAssignment.id)
        )
    )


def submit_result(
    session: Session, task_id: str, payload: TaskResultSubmit, *, actor: ActorKind = ActorKind.USER
) -> Task:
    task = get(session, task_id)
    _check_version(task, payload.expected_version)
    _guard_secrets(result=payload.result)
    if task.status not in {S.IN_PROGRESS, S.IN_REVIEW, S.BLOCKED}:
        raise ConflictError("Ergebnisse können nur während der Bearbeitung oder Prüfung eingetragen werden.")
    task.result = payload.result
    events.record(
        session,
        "task.result_submitted",
        actor_kind=actor,
        task_id=task.id,
        agent_id=task.responsible_agent_id,
        data={"length": len(payload.result)},
    )
    session.commit()
    return task


def add_check(session: Session, task_id: str, payload: CheckCreate) -> QualityCheck:
    task = get(session, task_id)
    if task.status in _COMPLETION_STATES:
        raise ConflictError("Für abgeschlossene Aufgaben können keine Prüfungen mehr angelegt werden.")
    check = QualityCheck(task_id=task.id, name=payload.name, kind=payload.kind, required=payload.required)
    session.add(check)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError(f"Eine Prüfung „{payload.name}“ existiert für diese Aufgabe bereits.") from exc
    events.record(
        session,
        "check.created",
        actor_kind=ActorKind.USER,
        task_id=task.id,
        data={"check_id": check.id, "name": check.name, "kind": check.kind.value, "required": check.required},
    )
    session.commit()
    return check


def report_check(
    session: Session,
    check_id: int,
    payload: CheckReport,
    *,
    actor: ActorKind = ActorKind.USER,
    actor_id: str | None = None,
) -> QualityCheck:
    check = session.get(QualityCheck, check_id)
    if check is None:
        raise NotFoundError(f"Prüfung {check_id} nicht gefunden.")
    task = get(session, check.task_id)
    if task.status in _COMPLETION_STATES:
        raise ConflictError("Prüfungen abgeschlossener Aufgaben sind unveränderlich.")
    _guard_secrets(details=payload.details)
    previous = check.status
    check.status = payload.status
    check.details = payload.details
    check.reported_by_kind = actor
    check.reported_by_id = actor_id
    check.completed_at = None if payload.status is CheckStatus.PENDING else utcnow()
    events.record(
        session,
        "check.reported",
        actor_kind=actor,
        actor_id=actor_id,
        task_id=check.task_id,
        data={"check_id": check.id, "name": check.name, "from": previous.value, "to": payload.status.value},
    )
    session.commit()
    return check
