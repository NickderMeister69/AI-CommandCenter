"""Freigaben kritischer Aktionen (Projektanweisung §15).

Anfragen dürfen Benutzer und Orchestrator (Claude Code über den MCP-Server). Entscheiden darf nur der
Benutzer – die Entscheidungs-Route gibt es ausschließlich in der Benutzer-API, nicht im Orchestrator-Zugang.
Die Aktion läuft erst, wenn freigegeben wird; scheitert sie, bleibt der Grund an der Freigabe stehen.
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from aicc.domain.enums import ActorKind, ApprovalAction, ApprovalStatus
from aicc.models import Approval, utcnow
from aicc.services import events, tasks, worktrees
from aicc.services.errors import ConflictError, NotFoundError, ValidationFailedError

LABELS = {
    ApprovalAction.WORKTREE_MERGE: "Änderungen in den Projektstand übernehmen (Git-Merge)",
    ApprovalAction.WORKTREE_DISCARD: "Worktree und Branch verwerfen",
}

_EXECUTORS: dict[ApprovalAction, Callable[[Session, str], str]] = {
    ApprovalAction.WORKTREE_MERGE: worktrees.merge,
    ApprovalAction.WORKTREE_DISCARD: worktrees.discard,
}


def _precheck(session: Session, task_id: str, action: ApprovalAction) -> None:
    if worktrees.active(session, task_id) is None:
        raise ConflictError("Für diese Aufgabe gibt es keinen aktiven Worktree.")
    if action is ApprovalAction.WORKTREE_MERGE:
        task = tasks.get(session, task_id)
        if task.status.value != "succeeded":
            raise ConflictError(
                "Übernehmen kann erst angefragt werden, wenn die Aufgabe erfolgreich abgeschlossen ist "
                f"(aktuell: {task.status.value})."
            )


def request(
    session: Session,
    *,
    task_id: str,
    action: ApprovalAction,
    reason: str,
    actor: ActorKind,
    actor_id: str | None = None,
) -> Approval:
    if len(reason.strip()) < 3:
        raise ValidationFailedError("Bitte kurz begründen, warum die Aktion nötig ist.")
    tasks.get(session, task_id)
    _precheck(session, task_id, action)
    pending = session.scalar(
        select(Approval).where(
            Approval.task_id == task_id, Approval.action == action, Approval.status == ApprovalStatus.PENDING
        )
    )
    if pending is not None:
        return pending
    approval = Approval(
        task_id=task_id,
        action=action,
        requested_by_kind=actor,
        requested_by_id=actor_id,
        reason=reason.strip()[:2000],
    )
    session.add(approval)
    session.flush()
    events.record(
        session,
        "approval.requested",
        actor_kind=actor,
        actor_id=actor_id,
        task_id=task_id,
        data={
            "approval_id": approval.id,
            "action": action.value,
            "label": LABELS[action],
            "reason": approval.reason,
        },
    )
    session.commit()
    return approval


def get(session: Session, approval_id: str) -> Approval:
    approval = session.get(Approval, approval_id)
    if approval is None:
        raise NotFoundError(f"Freigabe {approval_id} nicht gefunden.")
    return approval


def decide(session: Session, approval_id: str, *, approve: bool, note: str | None) -> Approval:
    """Entscheidung des Benutzers. Bei Freigabe wird die Aktion sofort ausgeführt."""
    approval = get(session, approval_id)
    if approval.status is not ApprovalStatus.PENDING:
        raise ConflictError(f"Über diese Freigabe wurde bereits entschieden ({approval.status.value}).")
    approval.decided_at = utcnow()
    approval.decision_note = (note or "").strip()[:2000] or None
    if not approve:
        approval.status = ApprovalStatus.REJECTED
        approval.result = "Abgelehnt – nichts wurde verändert."
    else:
        try:
            _precheck(session, approval.task_id, approval.action)
            approval.result = _EXECUTORS[approval.action](session, approval.task_id)
            approval.status = ApprovalStatus.APPROVED
        except ConflictError as exc:
            approval.status = ApprovalStatus.FAILED
            approval.result = exc.message + (f" ({', '.join(exc.details)})" if exc.details else "")
        except worktrees.GitError as exc:
            approval.status = ApprovalStatus.FAILED
            approval.result = str(exc)
    events.record(
        session,
        "approval.decided",
        actor_kind=ActorKind.USER,
        task_id=approval.task_id,
        data={
            "approval_id": approval.id,
            "action": approval.action.value,
            "status": approval.status.value,
            "result": approval.result,
        },
    )
    session.commit()
    return approval


def list_for(session: Session, *, task_id: str | None = None, pending_only: bool = False) -> list[Approval]:
    stmt = select(Approval).order_by(Approval.created_at.desc())
    if task_id:
        stmt = stmt.where(Approval.task_id == task_id)
    if pending_only:
        stmt = stmt.where(Approval.status == ApprovalStatus.PENDING)
    return list(session.scalars(stmt.limit(200)))
