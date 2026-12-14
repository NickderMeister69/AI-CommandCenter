"""Projekte: Arbeitsordner, weitere Pfade, Status (aktiv/archiviert) und Prüfbefehle (ADR 0029)."""

from __future__ import annotations

import os
import re
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from aicc.domain.enums import ACTIVE_RUN_STATES, ActorKind, ProjectStatus
from aicc.domain.paths import path_key
from aicc.domain.secrets_guard import SecretDetectedError, ensure_no_secret
from aicc.models import Project, ProjectPath, Run, Task
from aicc.schemas import CheckDefinition, ProjectCreate, ProjectPathCreate, ProjectUpdate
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


def _ensure_free(session: Session, key: str, project: Project | None) -> None:
    """Ein Ordner gehört höchstens einem Projekt – auch einem archivierten (Schlüssel `path_key`)."""
    owner = session.scalar(select(ProjectPath).where(ProjectPath.path_key == key))
    if owner is None or (project is not None and owner.project_id == project.id):
        return
    raise ConflictError(f"Der Ordner gehört schon zum Projekt „{owner.project.name}“.")


_SCP_LIKE = re.compile(r"^[\w.-]+@[\w.-]+:[^/]")  # git@host:pfad


def _validate_repo_url(url: str | None) -> str | None:
    url = (url or "").strip()
    if not url:
        return None
    try:
        ensure_no_secret("repo_url", url)
    except SecretDetectedError as exc:
        raise ValidationFailedError(str(exc)) from exc
    parts = urlsplit(url)
    if parts.scheme in {"http", "https"}:
        if parts.username or parts.password:
            raise ValidationFailedError("Die Repository-Adresse darf keine Zugangsdaten enthalten.")
    elif parts.scheme not in {"ssh", "git"} and not _SCP_LIKE.match(url):
        raise ValidationFailedError("Repository-Adresse: https://…, ssh://… oder git@host:pfad.")
    return url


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


def _flush(session: Session, conflict: str) -> None:
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        if "path_key" in str(exc.orig):  # Wettlauf zweier Anfragen um denselben Ordner
            raise ConflictError("Der Ordner gehört schon zu einem anderen Projekt.") from exc
        raise ConflictError(conflict) from exc


def create(session: Session, payload: ProjectCreate) -> Project:
    path = _validate_path(payload.path)
    _ensure_free(session, path_key(path), None)
    project = Project(
        name=payload.name,
        path=path,
        description=payload.description,
        check_commands=_validate_checks(payload.check_commands),
        use_worktrees=payload.use_worktrees,
        repo_url=_validate_repo_url(payload.repo_url),
    )
    session.add(project)  # primärer project_paths-Eintrag entsteht beim Flush (models._sync_primary_path)
    _flush(session, f"Ein Projekt mit dem Namen „{payload.name}“ existiert bereits.")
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


def list_all(session: Session, status: ProjectStatus | None = None) -> list[Project]:
    stmt = select(Project).order_by(Project.name)
    if status is not None:
        stmt = stmt.where(Project.status == status)
    return list(session.scalars(stmt))


def ensure_active(project: Project) -> None:
    """Archivierte Projekte bekommen keine neuen Aufgaben oder Läufe (Ausnahme nur im Aufrufer)."""
    if project.status is ProjectStatus.ARCHIVED:
        raise ConflictError(f"Projekt „{project.name}“ ist archiviert – zuerst reaktivieren.")


def update(session: Session, project_id: str, payload: ProjectUpdate) -> Project:
    project = get(session, project_id)
    changes = payload.model_dump(exclude_unset=True)
    if "path" in changes and changes["path"] is not None:
        path = _validate_path(changes["path"])
        key = path_key(path)
        _ensure_free(session, key, project)
        # War der Ordner schon ein weiterer Pfad dieses Projekts, wird er jetzt der primäre.
        for extra in [p for p in project.paths if not p.is_primary and p.path_key == key]:
            project.paths.remove(extra)
        session.flush()
        project.path = path
    if "repo_url" in changes:
        project.repo_url = _validate_repo_url(changes["repo_url"])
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
    _flush(session, "Projekt konnte nicht gespeichert werden.")
    session.commit()
    return project


def add_path(session: Session, project_id: str, payload: ProjectPathCreate) -> ProjectPath:
    project = get(session, project_id)
    path = _validate_path(payload.path)
    key = path_key(path)
    if any(p.path_key == key for p in project.paths):
        raise ConflictError("Der Ordner ist bei diesem Projekt schon eingetragen.")
    _ensure_free(session, key, project)
    entry = ProjectPath(path=path, path_key=key, is_primary=False)
    project.paths.append(entry)
    _flush(session, "Der Ordner gehört schon zu einem anderen Projekt.")
    events.record(
        session,
        "project.path_added",
        actor_kind=ActorKind.USER,
        data={"project_id": project.id, "path_id": entry.id},
    )
    session.commit()
    return entry


def remove_path(session: Session, project_id: str, path_id: int) -> None:
    project = get(session, project_id)
    entry = next((p for p in project.paths if p.id == path_id), None)
    if entry is None:
        raise NotFoundError(f"Pfad {path_id} gehört nicht zum Projekt.")
    if entry.is_primary:  # deckt auch „letzter Pfad“ ab: es gibt immer genau einen primären
        raise ConflictError("Der primäre Arbeitsordner kann nicht entfernt werden – stattdessen ändern.")
    project.paths.remove(entry)
    events.record(
        session,
        "project.path_removed",
        actor_kind=ActorKind.USER,
        data={"project_id": project.id, "path_id": path_id},
    )
    session.commit()


def archive(session: Session, project_id: str, *, actor_kind: ActorKind = ActorKind.USER) -> Project:
    project = get(session, project_id)
    if project.status is ProjectStatus.ARCHIVED:
        return project
    active = list(
        session.scalars(
            select(Run.id)
            .join(Task, Run.task_id == Task.id)
            .where(Task.project_id == project.id, Run.status.in_(ACTIVE_RUN_STATES))
        )
    )
    if active:
        raise ConflictError(
            "Projekt hat laufende Läufe – erst abwarten oder abbrechen.",
            details=[f"Lauf {r}" for r in active],
        )
    project.status = ProjectStatus.ARCHIVED
    events.record(session, "project.archived", actor_kind=actor_kind, data={"project_id": project.id})
    session.commit()
    return project


def reactivate(session: Session, project_id: str) -> Project:
    project = get(session, project_id)
    if project.status is ProjectStatus.ACTIVE:
        return project
    # Arbeitsprojekte des Benchmarks bleiben archiviert, sonst wären sie normale Startziele (P3-7).
    if project.benchmark:
        raise ConflictError("Arbeitsprojekte des Benchmarks lassen sich nicht reaktivieren.")
    project.status = ProjectStatus.ACTIVE
    events.record(session, "project.reactivated", actor_kind=ActorKind.USER, data={"project_id": project.id})
    session.commit()
    return project
