"""Git-Worktree je Aufgabe: schreibende Agenten arbeiten nie direkt im Projektstand.

Ablauf (Projektanweisung §11, ADR 0015):
1. Startet ein Agent mit Schreibrechten einen Lauf in einem Projekt, das ein Git-Repository ist, legt das
   System einen eigenen Branch ``aicc/<titel>-<id>`` und einen eigenen Ordner (``git worktree add``) an.
   Weitere Läufe derselben Aufgabe nutzen denselben Worktree; Projektprüfungen laufen ebenfalls dort.
2. Die Änderungen lassen sich jederzeit ansehen (Status, Diff gegen den Ausgangsstand).
3. Übernehmen (Merge in den aktuellen Branch des Projekts) und Verwerfen sind kritische Aktionen: Sie laufen
   nur nach ausdrücklicher Freigabe durch den Benutzer (``services/approvals.py``). Übernehmen setzt außerdem
   eine erfolgreich abgeschlossene Aufgabe voraus (Qualitätsgate bestanden).

Alle Git-Aufrufe sind feste Argumentlisten ohne Shell. Commits entstehen mit der Git-Identität des Benutzers.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from aicc.config import Settings
from aicc.domain.enums import ActorKind, TaskStatus, WorktreeStatus
from aicc.models import Agent, Project, Task, TaskWorktree, utcnow
from aicc.services import events
from aicc.services.errors import ConflictError, NotFoundError

log = logging.getLogger(__name__)

# Berechtigungen, mit denen ein Agent Dateien im Arbeitsordner verändern kann
WRITE_PERMISSIONS = frozenset({"fs.write", "fs.create", "fs.delete", "exec.shell", "git.commit"})
GIT_TIMEOUT = 120
DIFF_LIMIT = 200_000


class GitError(RuntimeError):
    pass


@dataclass(frozen=True)
class RepoInfo:
    root: str
    subdir: str  # Projektordner relativ zum Repository („“ = oberster Ordner)


def git_available() -> bool:
    return shutil.which("git") is not None


def _git(
    cwd: str, *args: str, check: bool = True, timeout: int = GIT_TIMEOUT
) -> subprocess.CompletedProcess[str]:
    exe = shutil.which("git")
    if exe is None:
        raise GitError("Git wurde nicht gefunden (PATH prüfen).")
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    try:
        result = subprocess.run(  # noqa: S603 - feste Argumentliste, keine Shell
            [exe, "-C", cwd, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError(f"git {args[0]} ist fehlgeschlagen: {exc}") from exc
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        raise GitError(f"git {args[0]}: {' '.join(detail[-3:])[:500]}")
    return result


def repo_info(path: str) -> RepoInfo | None:
    """Liefert das Repository zum Projektordner – oder None, wenn es keins ist."""
    if not git_available() or not os.path.isdir(path):
        return None
    try:
        top = _git(path, "rev-parse", "--show-toplevel").stdout.strip()
    except GitError:
        return None
    root = str(Path(top).resolve())
    rel = os.path.relpath(str(Path(path).resolve()), root)
    return RepoInfo(root=root, subdir="" if rel == "." else rel)


def needs_worktree(agent: Agent, project: Project) -> bool:
    return bool(project.use_worktrees) and bool(WRITE_PERMISSIONS & set(agent.permissions or []))


_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower().translate(_UMLAUTS)).strip("-")
    return slug[:30].strip("-") or "aufgabe"


def active(session: Session, task_id: str) -> TaskWorktree | None:
    wt = session.get(TaskWorktree, task_id)
    return wt if wt is not None and wt.status is WorktreeStatus.ACTIVE else None


def workdir(wt: TaskWorktree) -> str:
    return os.path.join(wt.path, wt.subdir) if wt.subdir else wt.path


def ensure(session: Session, settings: Settings, task: Task, project: Project) -> TaskWorktree | None:
    """Liefert den aktiven Worktree der Aufgabe und legt ihn bei Bedarf an (None = kein Git-Repository)."""
    existing = session.get(TaskWorktree, task.id)
    if existing is not None and existing.status is WorktreeStatus.ACTIVE:
        if not os.path.isdir(existing.path):
            raise ConflictError(
                f"Der Worktree der Aufgabe fehlt ({existing.path}). Bitte verwerfen und neu starten."
            )
        return existing
    if existing is not None:
        done = "übernommen" if existing.status is WorktreeStatus.MERGED else "verworfen"
        raise ConflictError(
            f"Der Worktree dieser Aufgabe wurde bereits {done} – für weitere Änderungen bitte eine neue "
            "Aufgabe anlegen."
        )
    info = repo_info(project.path)
    if info is None:
        return None
    try:
        base = _git(info.root, "rev-parse", "HEAD").stdout.strip()
    except GitError as exc:
        raise ConflictError(
            "Das Repository hat noch keinen Commit – ein Worktree braucht einen Ausgangsstand."
        ) from exc
    branch = f"aicc/{_slug(task.title)}-{task.id[:8]}"
    target = Path(settings.worktrees_dir).resolve() / task.id
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        _git(info.root, "worktree", "add", "-b", branch, str(target), base)
    except GitError as exc:
        raise ConflictError(f"Worktree konnte nicht angelegt werden: {exc}") from exc
    wt = TaskWorktree(
        task_id=task.id,
        project_id=project.id,
        repo_root=info.root,
        path=str(target),
        subdir=info.subdir,
        branch=branch,
        base_commit=base,
    )
    try:
        session.add(wt)
        session.flush()
        events.record(
            session,
            "worktree.created",
            actor_kind=ActorKind.SYSTEM,
            task_id=task.id,
            data={"branch": branch, "path": str(target), "base_commit": base[:12]},
        )
    except BaseException:
        # Ordner und Branch hat eben dieser Aufruf angelegt (P2-1); der Aufrufer rollt die Sitzung zurück.
        remove_unused(wt)
        raise
    return wt


def remove_unused(wt: TaskWorktree) -> None:
    """Entfernt Ordner und Branch eines Worktrees, den ein gescheiterter Startversuch eben erst angelegt hat.

    Nur für Worktrees aus genau diesem Versuch aufrufen (``ensure`` legt den Branch mit ``-b`` neu an, ein
    vorhandener Branch lässt ``worktree add`` scheitern). Fehler werden nur protokolliert, damit der
    ursprüngliche Fehler des Starts sichtbar bleibt.
    """
    for args in (
        ("worktree", "remove", "--force", wt.path),
        ("worktree", "prune"),
        ("branch", "-D", wt.branch),
    ):
        try:
            _git(wt.repo_root, *args)
        except GitError as exc:
            log.warning(
                "Verwaister Worktree konnte nicht vollständig entfernt werden",
                extra={"path": wt.path, "branch": wt.branch, "error": str(exc)},
            )


# ------------------------------------------------------------------ Ansehen
def _changes(wt: TaskWorktree) -> list[dict[str, str]]:
    out = _git(wt.path, "status", "--porcelain=v1", "--untracked-files=all").stdout
    changes = []
    for line in out.splitlines():
        if len(line) < 4:
            continue
        code, name = line[:2], line[3:]
        kind = "neu" if code == "??" or "A" in code else "gelöscht" if "D" in code else "geändert"
        changes.append({"path": name.strip('"'), "state": kind})
    return changes


def summary(session: Session, task_id: str) -> dict[str, Any] | None:
    wt = session.get(TaskWorktree, task_id)
    if wt is None:
        return None
    data: dict[str, Any] = {
        "branch": wt.branch,
        "path": wt.path,
        "workdir": workdir(wt),
        "base_commit": wt.base_commit,
        "status": wt.status.value,
        "created_at": wt.created_at,
        "closed_at": wt.closed_at,
        "uncommitted": [],
        "commits": [],
        "diffstat": "",
        "target_branch": None,
        "problem": None,
    }
    try:
        data["target_branch"] = _git(wt.repo_root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        if wt.status is WorktreeStatus.ACTIVE:
            if not os.path.isdir(wt.path):
                data["problem"] = "Der Worktree-Ordner fehlt."
                return data
            data["uncommitted"] = _changes(wt)
            log_out = _git(wt.path, "log", "--format=%h %s", f"{wt.base_commit}..HEAD").stdout
            data["commits"] = [line for line in log_out.splitlines() if line.strip()][:50]
            data["diffstat"] = _git(wt.path, "diff", "--stat", wt.base_commit).stdout.strip()[-4000:]
    except GitError as exc:
        data["problem"] = str(exc)
    return data


def diff(session: Session, task_id: str) -> str:
    wt = active(session, task_id)
    if wt is None:
        raise NotFoundError("Kein aktiver Worktree für diese Aufgabe.")
    text = _git(wt.path, "diff", wt.base_commit).stdout
    untracked = [c["path"] for c in _changes(wt) if c["state"] == "neu"]
    if untracked:
        text += "\n# Neue, noch nicht erfasste Dateien:\n" + "\n".join(f"#   {p}" for p in untracked)
    return text if len(text) <= DIFF_LIMIT else text[:DIFF_LIMIT] + "\n# … gekürzt"


# ------------------------------------------------------------------ Übernehmen / Verwerfen
def _commit_pending(wt: TaskWorktree, title: str) -> bool:
    if not _changes(wt):
        return False
    _git(wt.path, "add", "-A")
    result = _git(wt.path, "commit", "-m", f"aicc: {title}", check=False)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        if "user.email" in detail or "identity" in detail.lower():
            raise GitError(
                "Git kennt keinen Autor. Bitte einmal git config --global user.name/user.email setzen."
            )
        raise GitError(f"git commit: {detail[-300:]}")
    return True


def _remove(wt: TaskWorktree, *, force: bool) -> None:
    args = ["worktree", "remove"] + (["--force"] if force else []) + [wt.path]
    _git(wt.repo_root, *args)
    _git(wt.repo_root, "branch", "-D" if force else "-d", wt.branch)


def merge(session: Session, task_id: str) -> str:
    """Übernimmt die Änderungen (nur nach Freigabe aufrufen)."""
    wt = active(session, task_id)
    if wt is None:
        raise ConflictError("Kein aktiver Worktree für diese Aufgabe.")
    task = session.get(Task, task_id)
    if task is None or task.status is not TaskStatus.SUCCEEDED:
        raise ConflictError("Übernehmen erst nach erfolgreichem Abschluss der Aufgabe (Qualitätsgate).")
    _commit_pending(wt, task.title)
    if _git(wt.repo_root, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise ConflictError(
            "Der Projektordner hat nicht übernommene Änderungen – bitte erst committen oder zurücksetzen."
        )
    target = _git(wt.repo_root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    ahead = _git(wt.repo_root, "rev-list", "--count", f"{wt.base_commit}..{wt.branch}").stdout.strip()
    if ahead == "0":
        message = "Keine Änderungen zum Übernehmen."
    else:
        result = _git(
            wt.repo_root, "merge", "--no-ff", "-m", f"aicc: {task.title} übernehmen", wt.branch, check=False
        )
        if result.returncode != 0:
            conflicts = _git(
                wt.repo_root, "diff", "--name-only", "--diff-filter=U", check=False
            ).stdout.split()
            _git(wt.repo_root, "merge", "--abort", check=False)
            raise ConflictError(
                "Übernehmen nicht möglich – Konflikte mit dem aktuellen Stand. Nichts wurde verändert.",
                details=conflicts[:50],
            )
        message = f"{ahead} Commit(s) von {wt.branch} in {target} übernommen."
    _remove(wt, force=False)
    wt.status = WorktreeStatus.MERGED
    wt.closed_at = utcnow()
    events.record(
        session,
        "worktree.merged",
        actor_kind=ActorKind.USER,
        task_id=task_id,
        data={"branch": wt.branch, "target": target, "commits": int(ahead or 0)},
    )
    return message


def discard(session: Session, task_id: str) -> str:
    """Verwirft Worktree und Branch (nur nach Freigabe aufrufen)."""
    wt = active(session, task_id)
    if wt is None:
        raise ConflictError("Kein aktiver Worktree für diese Aufgabe.")
    if os.path.isdir(wt.path):
        _remove(wt, force=True)
    else:
        _git(wt.repo_root, "worktree", "prune", check=False)
        _git(wt.repo_root, "branch", "-D", wt.branch, check=False)
    wt.status = WorktreeStatus.DISCARDED
    wt.closed_at = utcnow()
    events.record(
        session, "worktree.discarded", actor_kind=ActorKind.USER, task_id=task_id, data={"branch": wt.branch}
    )
    return f"Worktree und Branch {wt.branch} verworfen."
