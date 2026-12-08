"""Projekte: Arbeitsordner und Prüfbefehle."""

from __future__ import annotations

import os

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from aicc.domain.enums import ActorKind
from aicc.domain.secrets_guard import SecretDetectedError, ensure_no_secret
from aicc.models import Project
from aicc.schemas import CheckDefinition, ProjectCreate, ProjectUpdate
from aicc.services import events
from aicc.services.errors import ConflictError, NotFoundError, ValidationFailedError


def _validate_path(path: str) -> str:
    if not os.path.isabs(path):
        raise ValidationFailedError(
            "Der Projektpfad muss absolut sein, z. B. C:\\Users\\name\\Projekte\\demo."
        )
    normalized = os.path.normpath(path)
    if not os.path.isdir(normalized):
        raise ValidationFailedError(f"Ordner existiert nicht oder ist nicht erreichbar: {normalized}")
    return normalized


def _validate_checks(checks: list[CheckDefinition]) -> list[dict[str, object]]:
    names = [c.name for c in checks]
    if len(names) != len(set(names)):
        raise ValidationFailedError("Die Namen der Prüfbefehle müssen eindeutig sein.")
    try:
        for c in checks:
            for i, part in enumerate(c.command):
                ensure_no_secret(f"check_commands[{c.name}].command[{i}]", part)
    except SecretDetectedError as exc:
        raise ValidationFailedError(str(exc)) from exc
    return [c.model_dump(mode="json") for c in checks]


def create(session: Session, payload: ProjectCreate) -> Project:
    project = Project(
        name=payload.name,
        path=_validate_path(payload.path),
        description=payload.description,
        check_commands=_validate_checks(payload.check_commands),
        use_worktrees=payload.use_worktrees,
    )
    session.add(project)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError(f"Ein Projekt mit dem Namen „{payload.name}“ existiert bereits.") from exc
    events.record(
        session,
        "project.created",
        actor_kind=ActorKind.USER,
        data={
            "project_id": project.id,
            "name": project.name,
            "checks": [c["name"] for c in project.check_commands],
        },
    )
    session.commit()
    return project


def get(session: Session, project_id: str) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise NotFoundError(f"Projekt {project_id} nicht gefunden.")
    return project


def list_all(session: Session) -> list[Project]:
    return list(session.scalars(select(Project).order_by(Project.name)))


def update(session: Session, project_id: str, payload: ProjectUpdate) -> Project:
    project = get(session, project_id)
    changes = payload.model_dump(exclude_unset=True)
    if "path" in changes and changes["path"] is not None:
        project.path = _validate_path(changes["path"])
    if "description" in changes and changes["description"] is not None:
        project.description = changes["description"]
    if payload.check_commands is not None:
        project.check_commands = _validate_checks(payload.check_commands)
    if payload.use_worktrees is not None:
        project.use_worktrees = payload.use_worktrees
    events.record(
        session,
        "project.updated",
        actor_kind=ActorKind.USER,
        data={"project_id": project.id, "fields": sorted(changes)},
    )
    session.commit()
    return project
