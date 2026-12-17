"""Verwaltung von Agentenläufen und automatischen Prüfungen.

Ablauf eines Agentenlaufs:
1. `start_run` prüft Voraussetzungen (Agent aktiv, Adapter implementiert, Berechtigung `exec.shell`,
   Projekt mit Arbeitsordner, kein anderer aktiver Lauf) und legt einen `Run` an.
2. Ein Hintergrund-Thread führt den Prozess aus (höchstens `max_parallel_runs` gleichzeitig),
   schreibt das vollständige Protokoll in eine Datei und meldet die Ausgabe gebündelt als Ereignisse.
3. Nach dem Ende: Ergebnis = tatsächliche Ausgabe, Nachricht des Agenten an den Orchestrator,
   Verbrauch (Laufzeit gemessen; Tokens/Kosten nur, wenn der Adapter sie liefert), Statuswechsel:
   Erfolg → „In Prüfung“ (das Qualitätsgate entscheidet), Fehler/Timeout → „Blockiert“ (3. Agentenfehler
   der Arbeitsrunde → „Fehlgeschlagen“), Abbruch → „Wartend“. Ein Lauf schließt eine Aufgabe nie selbst
   als erfolgreich ab. Fehlerklassen, Versuchslimits und automatische Wiederholung: ADR 0028.

Nach einem Neustart oder beim Herunterfahren gelten offene Läufe als „unterbrochen“, ihre Aufgaben als
„blockiert“.
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from aicc.adapters import registry
from aicc.adapters.base import AdapterConfigError, DirectAdapter, Measured, OutputParser, RunRequest
from aicc.config import Settings
from aicc.domain.enums import (
    ACTIVE_RUN_STATES,
    ActorKind,
    AgentStatus,
    CheckKind,
    CheckStatus,
    FailureKind,
    MeasurementQuality,
    MessageStatus,
    MessageType,
    ProjectStatus,
    RecipientKind,
    RunStatus,
    TaskStatus,
)
from aicc.models import Agent, Message, Project, QualityCheck, Run, Task, TaskWorktree, utcnow
from aicc.runner.process import ProcessOutcome, ProcessSpec, kill_tree, run_process
from aicc.services import agents, attempts, events, messages, release, tasks, team, usage, worktrees
from aicc.services.errors import ConflictError, NotFoundError, ServiceError

log = logging.getLogger(__name__)

REQUIRED_PERMISSION = "exec.shell"  # Standard für CLI-Agenten; Adapter legen ihre Anforderung selbst fest
_STARTABLE = {TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS}
_OUTPUT_FLUSH_SECONDS = 0.5
_OUTPUT_BATCH_LINES = 200
_MAX_STREAMED_LINES = 5000  # danach nur noch ins Protokoll; Oberfläche zeigt Hinweis


class RunManager:
    def __init__(self, session_factory: sessionmaker[Session], settings: Settings) -> None:
        self._factory = session_factory
        self._settings = settings
        self._slots = threading.BoundedSemaphore(settings.max_parallel_runs)
        # Lokale Modelle teilen sich die Grafikkarte → eigene, kleinere Warteschlange
        self._gpu = threading.BoundedSemaphore(settings.local_model_parallel)
        self._cancel: dict[str, threading.Event] = {}
        self._threads: dict[str, threading.Thread] = {}
        # Prozess-Handles laufender Läufe (nur im Speicher). Beim Herunterfahren wird nur über dieses
        # Popen-Objekt beendet – nie über eine in der DB gespeicherte PID (PID-Wiederverwendung).
        self._procs: dict[str, subprocess.Popen[str]] = {}
        self._lock = threading.Lock()
        self._closing = False  # gesetzt von shutdown(): keine Nachlauf-Aktionen (= keine neuen Läufe) mehr
        # Vom Benutzer abgebrochene Läufe: unterscheidet „cancelled“ von „interrupted“ (Herunterfahren).
        self._user_cancelled: set[str] = set()
        self._runs_dir = Path(settings.runs_dir)
        # Nach jedem abgeschlossenen Lauf mit frischer Sitzung aufgerufen (z. B. Benchmark-Warteschlange).
        self.after_run: list[Callable[[Session], object]] = []

    # ------------------------------------------------------------------ öffentliche API
    def start_run(
        self,
        session: Session,
        task_id: str,
        *,
        actor: ActorKind = ActorKind.USER,
        retry_of: str | None = None,
        benchmark: bool = False,
    ) -> Run:
        """Startet einen Lauf. `retry_of` (intern): automatische Wiederholung aus „blockiert“ (ADR 0028).

        `benchmark` (intern, nur der Benchmark-Dienst): erlaubt den Start in einem archivierten Projekt,
        wenn die Aufgabe zu einem Benchmark-Lauf gehört (ADR 0029). Über die API nicht erreichbar.
        """
        team.ensure_delivery_tracking(session)  # Stichtag des Zustellnachweises (ADR 0004)
        task = tasks.get(session, task_id)
        startable = _STARTABLE | {TaskStatus.BLOCKED} if retry_of else _STARTABLE
        if task.status not in startable:
            raise ConflictError(
                "Ein Lauf kann nur bei Status „zugewiesen“ oder „in Bearbeitung“ starten "
                f"(aktuell: {task.status.value})."
            )
        if task.responsible_agent_id is None:
            raise ConflictError("Die Aufgabe hat keinen verantwortlichen Agenten.")
        agent = _require(session.get(Agent, task.responsible_agent_id), "Agent")
        problems = self._agent_problems(agent)
        # Freigabestufe bei jedem Start erneut prüfen: Risiko oder Kategorie können seit der Zuweisung
        # geändert worden sein (ADR 0031). Nur echte Benchmark-Läufe sind ausgenommen (ADR 0017).
        if not (benchmark and attempts.is_benchmark_task(session, task.id)):
            try:
                release.ensure_task_release(session, agent, task)
            except ServiceError as exc:
                problems.append(exc.message)
        impl = registry.implementation(agent.adapter_type)
        needs_folder = impl is None or impl.capabilities.supports_working_directory
        if task.project_id is None and needs_folder:
            problems.append("Die Aufgabe ist keinem Projekt (Arbeitsordner) zugeordnet.")
        project = session.get(Project, task.project_id) if task.project_id else None
        if project is not None and not os.path.isdir(project.path):
            problems.append(f"Arbeitsordner existiert nicht: {project.path}")
        # Einzige Ausnahme vom Startverbot archivierter Projekte: interne Benchmark-Läufe (ADR 0029).
        if (
            project is not None
            and project.status is ProjectStatus.ARCHIVED
            and not (benchmark and attempts.is_benchmark_task(session, task.id))
        ):
            problems.append(f"Projekt „{project.name}“ ist archiviert – zuerst reaktivieren.")
        active = session.scalar(
            select(Run.id).where(Run.task_id == task.id, Run.status.in_(ACTIVE_RUN_STATES))
        )
        if active is not None:
            problems.append("Für diese Aufgabe läuft bereits ein Lauf.")
        busy = session.scalar(
            select(Run.id).where(Run.agent_id == agent.id, Run.status.in_(ACTIVE_RUN_STATES))
        )
        if busy is not None:
            problems.append(f"Agent „{agent.name}“ arbeitet bereits an einem anderen Lauf.")
        # Prüfung und Anlegen in einer Transaktion; parallele Starts scheitern am Index (ADR 0028, Punkt 5).
        used = attempts.round_attempts(session, task.id)
        if used >= attempts.MAX_RUN_ATTEMPTS:
            # Neu planen geht nur aus „fehlgeschlagen“; blockierte/laufende Aufgaben müssen erst dorthin.
            hint = (
                "Aufgabe erst auf „fehlgeschlagen“ setzen, dann neu planen (fehlgeschlagen → geplant), "
                "oder abbrechen."
                if task.status in (TaskStatus.BLOCKED, TaskStatus.IN_PROGRESS)
                else "Aufgabe neu planen (fehlgeschlagen → geplant) oder abbrechen."
            )
            problems.append(
                f"Versuchslimit dieser Arbeitsrunde erreicht ({used}/{attempts.MAX_RUN_ATTEMPTS}). {hint}"
            )
        if problems:
            raise ConflictError("Lauf kann nicht gestartet werden.", details=problems)
        try:
            adapter = registry.instantiate(agent.adapter_type, agents.effective_config(session, agent))
        except (LookupError, AdapterConfigError) as exc:
            raise ConflictError(f"Adapter nicht nutzbar: {exc}") from exc

        # Neu angelegter Worktree dieses Versuchs: scheitert der Start vor dem Commit, wird er wieder
        # entfernt (P2-1). Ein vorhandener Worktree wird nie angefasst.
        created: TaskWorktree | None = None
        try:
            workdir = project.path if project is not None else ""
            if project is not None and needs_folder:
                # Schreibende Agenten arbeiten in eigenem Git-Worktree (ein vorhandener wird weiter genutzt)
                wt = worktrees.active(session, task.id)
                if wt is None and worktrees.needs_worktree(agent, project):
                    # ensure liefert hier nur einen neuen Worktree (ein aktiver kam schon von active()).
                    wt = created = worktrees.ensure(session, self._settings, task, project)
                if wt is not None:
                    workdir = worktrees.workdir(wt)

            context = self._context(session, task.id, agent.id)
            request = RunRequest(
                task_id=task.id,
                title=task.title,
                description="\n\n".join(p for p in (task.description, team.briefing(session, task)) if p),
                category=task.category.value,
                working_directory=workdir,
                messages=[*team.context(session, task, agent.id), *(text for text, _ in context)],
                permissions=tuple(agent.permissions),
                on_delivered=self._delivery_marker([mid for _, mid in context if mid is not None]),
            )
            if isinstance(adapter, DirectAdapter):
                plan = None
                command = adapter.describe()
            else:
                plan = adapter.plan(request)
                command = _display_command(plan.argv, plan.stdin)

            run = Run(
                task_id=task.id,
                agent_id=agent.id,
                status=RunStatus.QUEUED,
                started_by_kind=actor,
                working_directory=workdir,
                command=command,
            )
            session.add(run)
            try:
                session.flush()
            except IntegrityError as exc:
                session.rollback()
                if not _is_active_run_conflict(exc):
                    raise  # andere Integritätsfehler nicht als „läuft bereits“ ausgeben (P3-1)
                # Gleichzeitiger Start: uq_runs_task_id_active lässt nur einen aktiven Lauf zu (ADR 0026).
                raise ConflictError(
                    "Lauf kann nicht gestartet werden.", details=["Für diese Aufgabe läuft bereits ein Lauf."]
                ) from exc
            if task.status is TaskStatus.ASSIGNED:
                tasks.apply_status(
                    session, task, TaskStatus.IN_PROGRESS, f"Lauf gestartet ({agent.name})", actor
                )
            elif (
                task.status is TaskStatus.BLOCKED
            ):  # nur mit retry_of; scheitert der Start, bleibt sie blockiert
                tasks.apply_status(
                    session,
                    task,
                    TaskStatus.IN_PROGRESS,
                    "Automatische Wiederholung nach Zeitüberschreitung "
                    f"(Versuch {used + 1}/{attempts.MAX_RUN_ATTEMPTS})",
                    actor,
                )
            if retry_of is not None:
                events.record(
                    session,
                    "run.retry",
                    actor_kind=actor,
                    task_id=task.id,
                    agent_id=agent.id,
                    data={"run_id": run.id, "retry_of": retry_of, "attempt": used + 1},
                )
            agent.status = AgentStatus.BUSY
            agent.status_reason = f"Lauf für Aufgabe „{task.title}“"
            agent.last_activity_at = utcnow()
            events.record(
                session,
                "run.queued",
                actor_kind=actor,
                task_id=task.id,
                agent_id=agent.id,
                data={"run_id": run.id, "command": run.command, "working_directory": run.working_directory},
            )
            cancel = threading.Event()
            if plan is None:
                direct = adapter if isinstance(adapter, DirectAdapter) else None
                thread = threading.Thread(
                    target=self._execute_direct,
                    args=(run.id, direct, request, cancel),
                    name=f"aicc-run-{run.id[:8]}",
                    daemon=True,
                )
            else:
                spec = ProcessSpec(
                    argv=plan.argv,
                    cwd=workdir,
                    stdin=plan.stdin,
                    timeout_seconds=plan.timeout_seconds,
                    env=plan.env,
                )
                parser = adapter.output_parser() if not isinstance(adapter, DirectAdapter) else None
                thread = threading.Thread(
                    target=self._execute_run,
                    args=(run.id, spec, cancel, parser, request.on_delivered),
                    name=f"aicc-run-{run.id[:8]}",
                    daemon=True,
                )
            # Prüfen, Speichern, Anmelden und Starten unter _lock: shutdown() setzt _closing unter derselben
            # Sperre. Entweder kommt der Shutdown zuerst (Wiederholung wird abgelehnt, nichts gespeichert)
            # oder der Thread ist bereits gestartet und angemeldet, wenn shutdown() ihn abbricht (P3-3).
            with self._lock:
                if retry_of is not None and self._closing:
                    session.rollback()
                    raise ConflictError("Backend wird heruntergefahren – keine automatische Wiederholung.")
                session.commit()
                created = None  # gespeichert: der Worktree gehört jetzt zum Lauf und bleibt
                if self._closing:
                    # Lauf bleibt „wartend“; recover_on_startup markiert ihn als unterbrochen.
                    log.warning("Lauf beim Herunterfahren nicht mehr gestartet", extra={"run_id": run.id})
                    return run
                self._cancel[run.id] = cancel
                self._threads[run.id] = thread
                thread.start()
        except BaseException:
            if created is not None:
                session.rollback()
                worktrees.remove_unused(created)
            raise
        return run

    def cancel_run(self, session: Session, run_id: str) -> Run:
        run = session.get(Run, run_id)
        if run is None:
            raise NotFoundError(f"Lauf {run_id} nicht gefunden.")
        if run.status not in ACTIVE_RUN_STATES:
            raise ConflictError(f"Lauf ist bereits beendet (Status: {run.status.value}).")
        with self._lock:
            event = self._cancel.get(run_id)
        if event is None:
            raise ConflictError("Lauf wird von diesem Backend-Prozess nicht verwaltet.")
        with self._lock:
            self._user_cancelled.add(run_id)  # vor event.set(): der Lauf sieht den Abbruch erst danach
        event.set()
        events.record(
            session,
            "run.cancel_requested",
            actor_kind=ActorKind.USER,
            task_id=run.task_id,
            agent_id=run.agent_id,
            data={"run_id": run.id},
        )
        session.commit()
        return run

    def run_checks(self, session: Session, task_id: str) -> list[QualityCheck]:
        """Legt die Prüfungen des Projekts an (Status offen) und führt sie im Hintergrund aus."""
        task = tasks.get(session, task_id)
        if task.status in {TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED}:
            raise ConflictError("Für abgeschlossene Aufgaben werden keine Prüfungen mehr ausgeführt.")
        project = session.get(Project, task.project_id) if task.project_id else None
        if project is None:
            raise ConflictError("Die Aufgabe ist keinem Projekt zugeordnet – es gibt keine Prüfbefehle.")
        if not project.check_commands:
            raise ConflictError(f"Projekt „{project.name}“ hat keine Prüfbefehle.")
        active = session.scalar(
            select(Run.id).where(Run.task_id == task.id, Run.status.in_(ACTIVE_RUN_STATES))
        )
        if active is not None:
            raise ConflictError("Prüfungen erst nach Ende des laufenden Agentenlaufs.")

        existing = {c.name: c for c in task.checks}
        prepared: list[tuple[int, dict[str, Any]]] = []
        for definition in project.check_commands:
            check = existing.get(definition["name"])
            if check is None:
                check = QualityCheck(
                    task_id=task.id, name=definition["name"], kind=CheckKind(definition["kind"])
                )
                session.add(check)
            check.kind = CheckKind(definition["kind"])
            check.required = bool(definition.get("required", True))
            check.status = CheckStatus.PENDING
            check.details = "Wird vom System ausgeführt …"
            check.reported_by_kind = ActorKind.SYSTEM
            check.reported_by_id = None
            check.completed_at = None
            session.flush()
            prepared.append((check.id, definition))
        events.record(
            session,
            "checks.started",
            actor_kind=ActorKind.USER,
            task_id=task.id,
            data={"checks": [d["name"] for _, d in prepared], "project_id": project.id},
        )
        session.commit()

        wt = worktrees.active(session, task.id)
        # Prüfungen dort, wo geändert wurde
        check_dir = worktrees.workdir(wt) if wt is not None else project.path
        thread = threading.Thread(
            target=self._execute_checks,
            args=(task.id, check_dir, prepared),
            name=f"aicc-checks-{task.id[:8]}",
            daemon=True,
        )
        thread.start()
        with self._lock:
            self._threads[f"checks-{task.id}-{time.monotonic()}"] = thread
        ids = [cid for cid, _ in prepared]
        return list(
            session.scalars(select(QualityCheck).where(QualityCheck.id.in_(ids)).order_by(QualityCheck.id))
        )

    def read_log(self, run: Run, tail: int = 500) -> tuple[list[str], int]:
        if not run.log_path or not os.path.isfile(run.log_path):
            return [], 0
        with open(run.log_path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
        return lines[-tail:], len(lines)

    def recover_on_startup(self, session: Session) -> int:
        """Offene Läufe aus einem früheren Backend-Prozess als unterbrochen kennzeichnen."""
        count = 0
        for run in session.scalars(select(Run).where(Run.status.in_(ACTIVE_RUN_STATES))):
            run.status = RunStatus.INTERRUPTED
            run.failure_kind = FailureKind.INTERRUPTED
            run.ended_at = utcnow()
            run.error = (
                "Backend wurde während des Laufs beendet – Ergebnis unbekannt. "
                f"Falls der Prozess (PID {run.pid}) noch läuft, bitte manuell prüfen."
                if run.pid
                else "Backend wurde vor dem Prozessstart beendet."
            )
            task = session.get(Task, run.task_id)
            if task is not None and task.status is TaskStatus.IN_PROGRESS:
                tasks.apply_status(
                    session,
                    task,
                    TaskStatus.BLOCKED,
                    "Lauf durch Neustart unterbrochen – Ergebnis unbekannt",
                    ActorKind.SYSTEM,
                )
            events.record(
                session,
                "run.interrupted",
                actor_kind=ActorKind.SYSTEM,
                task_id=run.task_id,
                agent_id=run.agent_id,
                data={"run_id": run.id, "pid": run.pid},
            )
            count += 1
        for check in session.scalars(
            select(QualityCheck).where(
                QualityCheck.status == CheckStatus.PENDING, QualityCheck.reported_by_kind == ActorKind.SYSTEM
            )
        ):
            check.status = CheckStatus.ERROR
            check.details = "Prüfung durch Neustart unterbrochen – bitte erneut ausführen."
            check.completed_at = utcnow()
        session.commit()
        return count

    def _register_process(self, run_id: str, proc: subprocess.Popen[str]) -> None:
        with self._lock:
            self._procs[run_id] = proc

    def shutdown(self, timeout: float = 15.0) -> list[str]:
        """Bricht alle Läufe ab und wartet insgesamt höchstens `timeout` Sekunden (eine gemeinsame Frist).

        Liefert die Namen der Threads, die die Frist überschritten haben. Deren Prozesse werden danach über
        das registrierte Popen-Objekt beendet (nur wenn es noch läuft); Ergebnis je Lauf im Log. Die Läufe
        selbst bleiben bei Bedarf gespeichert „laufend“ und werden beim nächsten Start als unterbrochen
        gekennzeichnet (recover_on_startup) – nie als erfolgreich.
        """
        deadline = time.monotonic() + timeout
        with self._lock:
            self._closing = True
            for event in self._cancel.values():
                event.set()
            threads = list(self._threads.items())
        for _, t in threads:
            t.join(timeout=max(0.0, deadline - time.monotonic()))
        late_runs = [(run_id, t) for run_id, t in threads if t.is_alive()]
        late = [t.name for _, t in late_runs]
        if late:
            log.warning(
                "Runner-Threads nach Ablauf der Frist noch aktiv – ihre Läufe werden beim nächsten Start "
                "als unterbrochen gekennzeichnet",
                extra={"threads": late, "timeout_s": timeout},
            )
            for run_id, _ in late_runs:
                self._kill_late_process(run_id)
        return late

    def _kill_late_process(self, run_id: str) -> None:
        with self._lock:
            proc = self._procs.get(run_id)
        if proc is None:
            return  # kein verifiziertes Prozessobjekt → kein Kill
        pid = proc.pid
        if proc.poll() is not None:
            result = "bereits beendet"
        else:
            kill_tree(proc)
            try:
                proc.wait(timeout=3)
                result = "beendet"
            except subprocess.TimeoutExpired:
                result = "nicht beendet"
        log.warning(
            "Verspäteter Lauf: Prozess beim Herunterfahren behandelt",
            extra={"run_id": run_id, "pid": pid, "kill_result": result},
        )

    def active_count(self) -> int:
        """Anzahl laufender Läufe und Prüfungen."""
        with self._lock:
            return sum(1 for t in self._threads.values() if t.is_alive())

    def wait_idle(self, timeout: float = 30.0) -> bool:
        """Für Tests: wartet, bis alle Hintergrund-Threads beendet sind."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                alive = [t for t in self._threads.values() if t.is_alive()]
            if not alive:
                return True
            time.sleep(0.05)
        return False

    # ------------------------------------------------------------------ intern
    @staticmethod
    def _agent_problems(agent: Agent) -> list[str]:
        problems: list[str] = []
        if not agent.enabled:
            problems.append(f"Agent „{agent.name}“ ist deaktiviert.")
        info = registry.get_type(agent.adapter_type)
        impl = registry.implementation(agent.adapter_type)
        if info is None or not info.implemented or impl is None:
            problems.append(f"Für Agent „{agent.name}“ ist kein ausführbarer Adapter implementiert.")
            return problems
        needed = impl.required_permission
        if needed and needed not in agent.permissions:
            problems.append(f"Agent „{agent.name}“ fehlt die Berechtigung {needed} (Programme ausführen).")
        return problems

    @staticmethod
    def _context(session: Session, task_id: str, agent_id: str) -> list[tuple[str, str | None]]:
        """Nur Nachrichten an diesen Agenten oder das Team – keine kompletten Verläufe.

        Je Nachricht (Text, ID); die ID nur bei direkt an den Agenten gerichteten Nachrichten – nur diese
        werden nach dem Zustellnachweis auf „delivered“ gesetzt (Team-Nachrichten bleiben „stored“).
        Text und ID stammen aus derselben Abfrage: eine später eingetroffene Nachricht wird nie markiert.
        """
        rows = session.scalars(
            select(Message)
            .where(Message.task_id == task_id)
            .where(
                (Message.recipient_kind == RecipientKind.TEAM)
                | ((Message.recipient_kind == RecipientKind.AGENT) & (Message.recipient_agent_id == agent_id))
            )
            .order_by(Message.created_at, Message.id)
        )
        return [
            (
                f"[{team.sender_label(session, m)}/{m.message_type.value}] {m.content}",
                m.id if m.recipient_kind == RecipientKind.AGENT else None,
            )
            for m in rows
        ]

    def _delivery_marker(self, message_ids: list[str]) -> Callable[[], None] | None:
        """Zustellnachweis (ADR 0004): setzt die Nachrichten des Laufkontexts auf „delivered“.

        Idempotent (nur „stored“ wird geändert, einmal je Lauf) und fehlertolerant: ein Fehler wird nur
        protokolliert und lässt den Lauf nie scheitern; die Nachricht bleibt dann „stored“ (Zustellung
        wird bei Bedarf wiederholt statt fälschlich als erfolgt zu gelten).
        """
        if not message_ids:
            return None
        done = False

        def mark() -> None:
            nonlocal done
            if done:
                return
            try:
                with self._session() as s:
                    s.execute(
                        update(Message)
                        .where(Message.id.in_(message_ids), Message.status == MessageStatus.STORED)
                        .values(status=MessageStatus.DELIVERED)
                    )
                    s.commit()
                done = True
            except Exception:
                log.exception("Zustellmarkierung fehlgeschlagen", extra={"messages": len(message_ids)})

        return mark

    def _session(self) -> Session:
        return self._factory()

    def _execute_run(
        self,
        run_id: str,
        spec: ProcessSpec,
        cancel: threading.Event,
        parser: OutputParser | None = None,
        on_delivered: Callable[[], None] | None = None,
    ) -> None:
        try:
            with self._slots:
                if cancel.is_set():
                    outcome = ProcessOutcome(None, False, True, 0, 0, "", error=None)
                else:
                    outcome = self._run_with_streaming(run_id, spec, cancel, parser, on_delivered)
            self._finalize_run(run_id, outcome)
        except Exception:  # Der Lauf darf nie in einem unklaren Zustand hängen bleiben
            log.exception("Lauf fehlgeschlagen", extra={"run_id": run_id})
            self._finalize_run(
                run_id,
                ProcessOutcome(
                    None,
                    False,
                    False,
                    0,
                    0,
                    "",
                    error="Interner Fehler des Runners – siehe Backend-Log.",
                    internal=True,
                ),
            )
        finally:
            with self._lock:
                self._cancel.pop(run_id, None)
                self._procs.pop(run_id, None)

    def _execute_direct(
        self, run_id: str, adapter: DirectAdapter | None, request: RunRequest, cancel: threading.Event
    ) -> None:
        try:
            if adapter is None:
                raise RuntimeError("Adapter fehlt")
            gpu = self._gpu if adapter.uses_local_gpu else None
            with self._slots:
                if gpu is not None:
                    self._note_waiting(run_id, gpu)
                    gpu.acquire()
                try:
                    if cancel.is_set():
                        outcome = ProcessOutcome(None, False, True, 0, 0, "", error=None)
                    else:
                        outcome = self._stream(
                            run_id,
                            lambda on_line, _on_start: self._direct_work(adapter, request, cancel, on_line),
                        )
                finally:
                    if gpu is not None:
                        gpu.release()
            self._finalize_run(run_id, outcome)
        except Exception:
            log.exception("Lauf fehlgeschlagen", extra={"run_id": run_id})
            self._finalize_run(
                run_id,
                ProcessOutcome(
                    None,
                    False,
                    False,
                    0,
                    0,
                    "",
                    error="Interner Fehler des Runners – siehe Backend-Log.",
                    internal=True,
                ),
            )
        finally:
            with self._lock:
                self._cancel.pop(run_id, None)

    def _note_waiting(self, run_id: str, gpu: threading.BoundedSemaphore) -> None:
        """Wartet ein Lauf auf die Grafikkarte, wird das sichtbar gemacht (statt still zu hängen)."""
        if gpu.acquire(blocking=False):
            gpu.release()
            return
        with self._session() as s:
            run = s.get(Run, run_id)
            if run is not None:
                events.record(
                    s,
                    "run.waiting_gpu",
                    actor_kind=ActorKind.SYSTEM,
                    task_id=run.task_id,
                    agent_id=run.agent_id,
                    data={
                        "run_id": run_id,
                        "reason": "Grafikkarte belegt – Lauf wartet in der Warteschlange",
                    },
                )
                s.commit()

    def _direct_work(
        self,
        adapter: DirectAdapter,
        request: RunRequest,
        cancel: threading.Event,
        on_line: Callable[[str], None],
    ) -> ProcessOutcome:
        lines = 0

        def count(line: str) -> None:
            nonlocal lines
            lines += 1
            on_line(line)

        res = adapter.execute(request, on_line=count, cancel=cancel)
        limit = self._settings.result_tail_chars
        text = res.text
        return ProcessOutcome(
            exit_code=0 if res.ok else (1 if res.started else None),
            timed_out=res.timed_out,
            cancelled=res.cancelled,
            duration_ms=res.duration_ms,
            line_count=lines,
            tail=text[-limit:],
            error=res.error,
            pid=None,
            tail_truncated=len(text) > limit,
            started=res.started,
            usage=res.usage,
        )

    def _run_with_streaming(
        self,
        run_id: str,
        spec: ProcessSpec,
        cancel: threading.Event,
        parser: OutputParser | None = None,
        on_delivered: Callable[[], None] | None = None,
    ) -> ProcessOutcome:
        def work(on_line: Callable[[str], None], on_start: Callable[[int], None]) -> ProcessOutcome:
            def sink(raw: str) -> None:
                if parser is None:
                    on_line(raw)
                    return
                for line in parser.feed(raw):
                    on_line(line)
                if on_delivered is not None and parser.delivered:
                    on_delivered()  # idempotent; Nachweis nur über den Parser, nicht über bloße Zeilen

            outcome = run_process(
                spec,
                on_line=sink,
                on_start=on_start,
                on_process=lambda proc: self._register_process(run_id, proc),
                cancel=cancel,
                tail_chars=self._settings.result_tail_chars,
            )
            if parser is not None:
                parser.finish(outcome)
            return outcome

        return self._stream(run_id, work)

    def _stream(
        self,
        run_id: str,
        work: Callable[[Callable[[str], None], Callable[[int], None]], ProcessOutcome],
    ) -> ProcessOutcome:
        self._runs_dir.mkdir(parents=True, exist_ok=True)
        log_path = self._runs_dir / f"{run_id}.log"
        with self._session() as session:
            run = _require(session.get(Run, run_id), "Lauf")
            run.status = RunStatus.RUNNING
            run.started_at = utcnow()
            run.log_path = str(log_path.resolve())
            task_id, agent_id = run.task_id, run.agent_id
            # Ab hier zählt der Ausführungsversuch (ADR 0026) – in derselben Transaktion wie RUNNING.
            _count_attempt(session, task_id)
            events.record(
                session,
                "run.started",
                actor_kind=ActorKind.SYSTEM,
                task_id=task_id,
                agent_id=agent_id,
                data={"run_id": run_id},
            )
            session.commit()

        buffer: list[str] = []
        streamed = 0
        last_flush = time.monotonic()
        buffer_lock = threading.Lock()

        def flush(force: bool = False) -> None:
            nonlocal buffer, last_flush, streamed
            with buffer_lock:
                if not buffer or (
                    not force
                    and time.monotonic() - last_flush < _OUTPUT_FLUSH_SECONDS
                    and len(buffer) < _OUTPUT_BATCH_LINES
                ):
                    return
                lines, buffer = buffer, []
                last_flush = time.monotonic()
            if streamed >= _MAX_STREAMED_LINES:
                return
            lines = lines[: _MAX_STREAMED_LINES - streamed]
            streamed += len(lines)
            with self._session() as s:
                events.record(
                    s,
                    "run.output",
                    actor_kind=ActorKind.AGENT,
                    actor_id=agent_id,
                    task_id=task_id,
                    agent_id=agent_id,
                    data={"run_id": run_id, "lines": lines, "capped": streamed >= _MAX_STREAMED_LINES},
                )
                s.commit()

        with open(log_path, "w", encoding="utf-8") as logfile:

            def on_line(line: str) -> None:
                logfile.write(line + "\n")
                logfile.flush()
                with buffer_lock:
                    buffer.append(line)
                flush()

            def on_start(pid: int) -> None:
                with self._session() as s:
                    r = _require(s.get(Run, run_id), "Lauf")
                    r.pid = pid
                    s.commit()

            outcome = work(on_line, on_start)
        flush(force=True)
        return outcome

    def _finalize_run(self, run_id: str, outcome: ProcessOutcome) -> None:
        for attempt in range(3):
            try:
                with self._session() as session:
                    self._apply_outcome(session, run_id, outcome)
                break
            except Exception:
                log.exception(
                    "Abschluss des Laufs fehlgeschlagen", extra={"run_id": run_id, "attempt": attempt}
                )
                time.sleep(0.2)
        with self._lock:
            self._user_cancelled.discard(run_id)
        if self._closing:
            return  # Beim Herunterfahren keine Folgeläufe starten; Benchmark setzt beim nächsten Start fort.
        try:
            self._maybe_retry(run_id)
        except Exception:
            log.exception("Automatische Wiederholung fehlgeschlagen", extra={"run_id": run_id})
        for callback in self.after_run:
            try:
                with self._session() as session:
                    callback(session)
            except Exception:
                log.exception("Nachlauf-Aktion fehlgeschlagen", extra={"run_id": run_id})

    def _maybe_retry(self, run_id: str) -> None:
        """Startet nach einer Zeitüberschreitung einen neuen Lauf, wenn ADR 0028 (Punkt 4) es erlaubt.

        Nur lokale Modelle ohne Arbeitsordner (kein halbfertiger Dateistand), nie Benchmark-Aufgaben.
        Gleicher Agent, gleiches Modell. Scheitert der Start, bleibt die Aufgabe blockiert
        (Ereignis run.retry_skipped).
        """
        with self._session() as session:
            run = session.get(Run, run_id)
            if run is None or run.failure_kind not in attempts.AUTO_RETRIABLE:
                return
            task = session.get(Task, run.task_id)
            agent = session.get(Agent, run.agent_id)
            if task is None or agent is None or task.status is not TaskStatus.BLOCKED:
                return
            if attempts.is_benchmark_task(session, task.id):
                return
            impl = registry.implementation(agent.adapter_type)
            if (
                impl is None
                or not issubclass(impl, DirectAdapter)
                or impl.capabilities.supports_working_directory
            ):
                return
            if attempts.round_attempts(session, task.id) >= attempts.MAX_RUN_ATTEMPTS:
                return
            task_id, agent_id = task.id, agent.id
            if self._closing:
                return
            try:
                self.start_run(session, task_id, actor=ActorKind.SYSTEM, retry_of=run_id)
            except ConflictError as exc:
                session.rollback()
                log.warning("Automatische Wiederholung nicht möglich", extra={"run_id": run_id})
                events.record(
                    session,
                    "run.retry_skipped",
                    actor_kind=ActorKind.SYSTEM,
                    task_id=task_id,
                    agent_id=agent_id,
                    data={"retry_of": run_id, "reason": exc.message, "details": exc.details},
                )
                session.commit()

    def _apply_outcome(self, session: Session, run_id: str, outcome: ProcessOutcome) -> None:
        run = _require(session.get(Run, run_id), "Lauf")
        task = _require(session.get(Task, run.task_id), "Aufgabe")
        agent = _require(session.get(Agent, run.agent_id), "Agent")

        with self._lock:
            user_cancelled = run_id in self._user_cancelled
        run.status, run.failure_kind = classify(outcome, user_cancelled=user_cancelled, closing=self._closing)
        run.exit_code = outcome.exit_code
        run.error = outcome.error or (
            f"Zeitlimit überschritten ({outcome.duration_ms // 1000} s)" if outcome.timed_out else None
        )
        run.output_lines = outcome.line_count
        run.ended_at = utcnow()
        if run.started_at is None:
            run.started_at = run.ended_at

        # Ergebnis = tatsächliche Ausgabe (Ende), nie erfunden.
        result_text = outcome.tail
        if outcome.tail_truncated:
            result_text = f"[gekürzt – vollständiges Protokoll: {run.log_path}]\n{result_text}"
        if result_text.strip() and run.status in {RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.TIMED_OUT}:
            task.result = result_text
            messages.record_agent_message(
                session,
                task_id=task.id,
                sender_agent_id=agent.id,
                recipient_kind=RecipientKind.ORCHESTRATOR,
                recipient_agent_id=None,
                message_type=MessageType.RESULT,
                content=result_text,
                artifacts=[run.log_path] if run.log_path else [],
                commit=False,
            )
            team.extract(session, task, agent.id, result_text)  # FRAGE/ANTWORT/ERKENNTNIS an das Team

        adapter = None
        try:
            adapter = registry.instantiate(agent.adapter_type, agents.effective_config(session, agent))
        except (LookupError, AdapterConfigError):
            adapter = None
        if outcome.usage is not None:
            report = outcome.usage
        elif adapter is not None and not isinstance(adapter, DirectAdapter):
            report = adapter.usage(outcome.tail)
        else:
            report = None
        usage.record_usage(
            session,
            agent_id=agent.id,
            task_id=task.id,
            source=f"run:{agent.adapter_type}",
            model=report.model if report else agent.model,
            input_tokens=report.input_tokens if report else Measured.unavailable(),
            output_tokens=report.output_tokens if report else Measured.unavailable(),
            cost=report.cost if report else Measured.unavailable(),
            currency=report.currency if report else None,
            duration_ms=Measured(outcome.duration_ms, MeasurementQuality.MEASURED)
            if outcome.pid is not None or outcome.started
            else Measured.unavailable(),
            commit=False,
        )

        if task.status is TaskStatus.IN_PROGRESS:
            if run.status is RunStatus.SUCCEEDED:
                tasks.apply_status(
                    session,
                    task,
                    TaskStatus.IN_REVIEW,
                    "Lauf erfolgreich beendet (Exitcode 0) – Qualitätsprüfung erforderlich",
                    ActorKind.SYSTEM,
                )
            elif run.status is RunStatus.CANCELLED:
                tasks.apply_status(
                    session, task, TaskStatus.WAITING, "Lauf vom Benutzer abgebrochen", ActorKind.SYSTEM
                )
            elif run.status is RunStatus.INTERRUPTED:
                tasks.apply_status(
                    session,
                    task,
                    TaskStatus.BLOCKED,
                    "Lauf durch Herunterfahren unterbrochen – Ergebnis unbekannt",
                    ActorKind.SYSTEM,
                )
            elif (
                run.failure_kind in attempts.AGENT_FAILURES
                and (used := attempts.round_attempts(session, task.id)) >= attempts.MAX_RUN_ATTEMPTS
            ):
                tasks.apply_status(
                    session,
                    task,
                    TaskStatus.FAILED,
                    f"Versuchslimit {used}/{attempts.MAX_RUN_ATTEMPTS} erreicht, letzter Fehler: "
                    f"{run.status.value}: {run.error or f'Exitcode {run.exit_code}'}",
                    ActorKind.SYSTEM,
                )
            else:
                tasks.apply_status(
                    session,
                    task,
                    TaskStatus.BLOCKED,
                    f"Lauf {run.status.value}: {run.error or f'Exitcode {run.exit_code}'}",
                    ActorKind.SYSTEM,
                )

        # Startete der Prozess gar nicht (z. B. Programm fehlt), ist der Agent nicht einsatzbereit.
        never_started = outcome.pid is None and not outcome.started
        agent.status = (
            AgentStatus.ERROR if never_started and run.status is RunStatus.FAILED else AgentStatus.READY
        )
        agent.status_reason = (
            "Bereit"
            if agent.status is AgentStatus.READY
            else (outcome.error or "Letzter Lauf fehlgeschlagen")
        )
        agent.last_activity_at = utcnow()
        events.record(
            session,
            "run.finished",
            actor_kind=ActorKind.SYSTEM,
            task_id=task.id,
            agent_id=agent.id,
            data={
                "run_id": run.id,
                "status": run.status.value,
                "failure_kind": run.failure_kind,
                "exit_code": run.exit_code,
                "duration_ms": outcome.duration_ms,
                "lines": outcome.line_count,
                "error": run.error,
            },
        )
        session.commit()

    def _execute_checks(self, task_id: str, cwd: str, prepared: list[tuple[int, dict[str, Any]]]) -> None:
        for check_id, definition in prepared:
            try:
                with self._slots:
                    outcome = run_process(
                        ProcessSpec(
                            argv=list(definition["command"]),
                            cwd=cwd,
                            timeout_seconds=int(definition.get("timeout_seconds", 900)),
                        ),
                        tail_chars=8000,
                    )
                self._store_check(check_id, definition, outcome)
            except Exception:
                log.exception("Prüfung fehlgeschlagen", extra={"check_id": check_id})
                self._store_check(
                    check_id,
                    definition,
                    ProcessOutcome(None, False, False, 0, 0, "", error="Interner Fehler des Runners."),
                )

    def _store_check(self, check_id: int, definition: dict[str, Any], outcome: ProcessOutcome) -> None:
        with self._session() as session:
            check = session.get(QualityCheck, check_id)
            if check is None:
                return
            if outcome.error is not None or outcome.timed_out:
                status = CheckStatus.ERROR
            else:
                status = CheckStatus.PASSED if outcome.exit_code == 0 else CheckStatus.FAILED
            header = (
                f"$ {' '.join(definition['command'])}\n"
                f"Exitcode: {outcome.exit_code} · Dauer: {outcome.duration_ms} ms"
            )
            if outcome.error:
                header += f"\nFehler: {outcome.error}"
            if outcome.timed_out:
                header += "\nZeitlimit überschritten"
            if outcome.tail_truncated:
                header += "\n(Ausgabe gekürzt auf das Ende)"
            check.status = status
            check.details = f"{header}\n\n{outcome.tail}".strip()
            check.reported_by_kind = ActorKind.SYSTEM
            check.completed_at = utcnow()
            events.record(
                session,
                "check.reported",
                actor_kind=ActorKind.SYSTEM,
                task_id=check.task_id,
                data={
                    "check_id": check.id,
                    "name": check.name,
                    "from": "pending",
                    "to": status.value,
                    "exit_code": outcome.exit_code,
                },
            )
            session.commit()


T = TypeVar("T")


def classify(
    outcome: ProcessOutcome, *, user_cancelled: bool, closing: bool
) -> tuple[RunStatus, FailureKind | None]:
    """Lauf-Endstatus und Fehlerart (ADR 0028, Punkt 1). Erfolg hat keine Fehlerart.

    Nur die Einordnung; ob wiederholt wird, entscheidet _maybe_retry getrennt davon.
    """
    if outcome.cancelled:
        if closing and not user_cancelled:  # Abbruch durch Herunterfahren, nicht durch den Benutzer
            return RunStatus.INTERRUPTED, FailureKind.INTERRUPTED
        return RunStatus.CANCELLED, FailureKind.CANCELLED
    if outcome.timed_out:
        return RunStatus.TIMED_OUT, FailureKind.TIMED_OUT
    if outcome.internal:
        return RunStatus.FAILED, FailureKind.INTERNAL_ERROR
    if outcome.pid is None and not outcome.started and outcome.error is not None:
        return RunStatus.FAILED, FailureKind.SPAWN_FAILED
    if outcome.error is not None or outcome.exit_code != 0:
        return RunStatus.FAILED, FailureKind.EXIT_NONZERO
    return RunStatus.SUCCEEDED, None


def _count_attempt(session: Session, task_id: str) -> None:
    """Zählt einen Ausführungsversuch (ADR 0026).

    Atomar per SQL statt über das ORM: kein Lesen-Ändern-Schreiben und keine Erhöhung von Task.version,
    also kein Versionskonflikt mit gleichzeitigen Änderungen. Die Identity Map der Sitzung wird mitgeführt.
    """
    session.execute(update(Task).where(Task.id == task_id).values(attempts=Task.attempts + 1))


def _is_active_run_conflict(exc: IntegrityError) -> bool:
    """Verletzung von uq_runs_task_id_active? SQLite nennt nur die Spalte, PostgreSQL den Indexnamen."""
    text = str(exc.orig)
    return "uq_runs_task_id_active" in text or "UNIQUE constraint failed: runs.task_id" in text


def _require(value: T | None, what: str) -> T:
    """Explizite Prüfung statt assert (asserts entfallen mit python -O)."""
    if value is None:
        raise RuntimeError(f"{what} nicht gefunden – Datenbestand inkonsistent.")
    return value


def _display_command(argv: list[str], stdin: str | None) -> list[str]:
    """Befehl für die Anzeige; ein als Argument übergebener Prompt wird gekürzt."""
    shown = [a if len(a) <= 200 else a[:200] + " …" for a in argv]
    if stdin is not None:
        shown.append("< Aufgabenbeschreibung über stdin")
    return shown
