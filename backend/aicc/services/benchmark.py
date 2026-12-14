"""Benchmark und Freigabestufen je Agent × Kategorie (docs/04-benchmark-konzept.md).

Ablauf: Eine Benchmark-Aufgabe aus `benchmarks/<kategorie>/<id>/` wird als **echte** Aufgabe angelegt und von
einem echten Lauf bearbeitet. Nach dem Lauf wird die Antwort mit dem Lösungsschlüssel abgeglichen – der
Schlüssel geht nie an den Agenten. Ein gescheiterter Lauf zählt als Fehlschlag, nicht als fehlender
Datenpunkt.

Freigabestufen (Schwellen siehe Konstanten unten):
- Startwert: `assistierend` für Recherche, Log-Analyse und Dokumentation, sonst `gesperrt`.
- Aufstieg auf `eigenständig mit Review`, wenn die untere Wilson-Grenze (95 %) ≥ PROMOTE_LOWER ist.
- Sperre, wenn die obere Wilson-Grenze < LOCK_UPPER ist (nachweislich ungeeignet).
- Abstufung um eine Stufe, wenn von den letzten DEMOTE_WINDOW echten Aufgaben der Kategorie mindestens
  DEMOTE_FAILURES gescheitert sind oder die Korrekturquote (abgelehnte Reviews) über MAX_CORRECTION_RATE
  liegt (ab MIN_CORRECTION_SAMPLE abgeschlossenen echten Aufgaben).
- `eigenständig` vergibt nur der Benutzer. Jede Änderung wird als Ereignis mit Begründung protokolliert.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, or_, select
from sqlalchemy.orm import Session

from aicc.adapters import registry
from aicc.domain.enums import (
    ACTIVE_RUN_STATES,
    ActorKind,
    BenchmarkStatus,
    CheckKind,
    CheckStatus,
    LevelSource,
    ProjectStatus,
    ReleaseLevel,
    RiskLevel,
    RunStatus,
    TaskCategory,
    TaskStatus,
)
from aicc.domain.paths import path_key
from aicc.domain.task_state import can_transition
from aicc.models import (
    Agent,
    AgentCategoryLevel,
    BenchmarkRun,
    Event,
    Project,
    QualityCheck,
    Run,
    Task,
    utcnow,
)
from aicc.runner.manager import RunManager
from aicc.schemas import AssignmentCreate, CheckReport, TaskCreate, TaskTransition
from aicc.services import events, tasks
from aicc.services.benchmark_code import THINK as _THINK
from aicc.services.benchmark_code import grade_code
from aicc.services.errors import ConflictError, NotFoundError, ValidationFailedError

PROMOTE_LOWER = 0.8
LOCK_UPPER = 0.5
DEMOTE_WINDOW = 10
DEMOTE_FAILURES = 3
MAX_CORRECTION_RATE = 0.3  # mehr Nacharbeit als das → eine Stufe tiefer …
MIN_CORRECTION_SAMPLE = 5  # … aber erst ab so vielen abgeschlossenen echten Aufgaben
MAX_REPEAT = 20
CHECK_NAME = "Benchmark-Schlüssel"
DEFAULT_ASSISTED = frozenset({TaskCategory.RESEARCH, TaskCategory.LOG_ANALYSIS, TaskCategory.DOCUMENTATION})
_ORDER = [ReleaseLevel.LOCKED, ReleaseLevel.ASSISTED, ReleaseLevel.REVIEW, ReleaseLevel.AUTONOMOUS]
# Lauf-Ende (Runner-Thread) und Seitenaufruf dürfen nicht gleichzeitig auswerten oder starten.
_ADVANCE_LOCK = threading.Lock()


@dataclass(frozen=True)
class BenchmarkTask:
    id: str  # <kategorie>/<ordner>
    title: str
    category: TaskCategory
    difficulty: str
    prompt: str
    expect: list[dict[str, Any]]  # [{"label": str, "any": [regex, …]}] – alle müssen zutreffen
    forbid: list[dict[str, Any]]  # dieselbe Form – keiner darf zutreffen
    fingerprint: str
    folder: Path
    code: dict[str, Any] | None = None  # Code-Aufgabe: {target, check, protected, module}

    def prompt_for(self, *, with_folder: bool) -> str:
        """Agenten mit Arbeitsordner finden die Dateien dort; alle anderen bekommen sie im Text."""
        if self.code is None:
            return self.prompt
        target = self.code["target"]
        if with_folder:
            return f"{self.prompt}\n\nDie Dateien liegen im Arbeitsordner. Ergebnis gehört in `{target}`."
        parts = [self.prompt, "", "Ausgangsdateien:"]
        for path in sorted(p for p in (self.folder / "fixture").rglob("*") if p.is_file()):
            rel = path.relative_to(self.folder / "fixture").as_posix()
            parts += ["", f"`{rel}`:", "```python", path.read_text(encoding="utf-8").rstrip(), "```"]
        parts += [
            "",
            f"Antworte mit dem vollständigen neuen Inhalt von `{target}` in genau einem Python-Codeblock.",
        ]
        return "\n".join(parts)

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "category": self.category.value,
            "difficulty": self.difficulty,
            "checks": len(self.expect) + len(self.forbid),
            "kind": "code" if self.code else "text",
        }


def _rules(raw: Any, where: str) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise ValueError(f"{where}: Liste erwartet")
    rules = []
    for item in raw:
        label, patterns = item.get("label"), item.get("any")
        if not isinstance(label, str) or not isinstance(patterns, list) or not patterns:
            raise ValueError(f"{where}: jeder Eintrag braucht label und eine nichtleere Liste any")
        for p in patterns:
            re.compile(p)
        rules.append({"label": label, "any": list(patterns)})
    return rules


def load_all(root: Path) -> list[BenchmarkTask]:
    """Alle Benchmark-Aufgaben. Fehlerhafte Definitionen brechen ab (der Benchmark schrumpft nie still)."""
    found: list[BenchmarkTask] = []
    for spec in sorted(root.glob("*/*/task.json")):
        folder = spec.parent
        bench_id = f"{folder.parent.name}/{folder.name}"
        data = json.loads(spec.read_text(encoding="utf-8"))
        prompt = (folder / "prompt.md").read_text(encoding="utf-8").strip()
        category = TaskCategory(folder.parent.name)
        if data.get("category", category.value) != category.value:
            raise ValueError(f"{bench_id}: Kategorie passt nicht zum Ordner")
        code = _code_spec(folder, data, bench_id) if data.get("kind") == "code" else None
        expect = _rules(data.get("expect", []), f"{bench_id}.expect")
        forbid = _rules(data.get("forbid", []), f"{bench_id}.forbid")
        if not prompt or (code is None and not expect):
            raise ValueError(f"{bench_id}: prompt.md und Lösungsschlüssel bzw. Code-Prüfung sind Pflicht")
        files = sorted(
            (p.relative_to(folder).as_posix(), p.read_text(encoding="utf-8"))
            for sub in ("fixture", "hidden_tests", "mutants")
            for p in (folder / sub).rglob("*")
            if p.is_file()
        )
        digest = hashlib.sha256(
            json.dumps([prompt, expect, forbid, code, files], ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        found.append(
            BenchmarkTask(
                id=bench_id,
                title=str(data.get("title") or folder.name),
                category=category,
                difficulty=str(data.get("difficulty", "normal")),
                prompt=prompt,
                expect=expect,
                forbid=forbid,
                fingerprint=digest,
                folder=folder,
                code=code,
            )
        )
    return found


def _code_spec(folder: Path, data: dict[str, Any], bench_id: str) -> dict[str, Any]:
    target, check = data.get("target"), data.get("check")
    if not isinstance(target, str) or check not in {"tests", "mutants"}:
        raise ValueError(f"{bench_id}: Code-Aufgaben brauchen target und check (tests oder mutants)")
    needed = ["fixture", "hidden_tests" if check == "tests" else "mutants"]
    if check == "mutants" and not isinstance(data.get("module"), str):
        raise ValueError(f"{bench_id}: check mutants braucht module")
    for sub in needed:
        if not (folder / sub).is_dir():
            raise ValueError(f"{bench_id}: Ordner {sub}/ fehlt")
    spec: dict[str, Any] = {"target": target, "check": check, "protected": list(data.get("protected", []))}
    if check == "mutants":
        spec["module"] = data["module"]
    return spec


def grade(answer: str | None, expect: list[dict[str, Any]], forbid: list[dict[str, Any]]) -> dict[str, Any]:
    """Abgleich mit dem Lösungsschlüssel (ohne Groß-/Kleinschreibung, Denkblöcke ausgenommen)."""
    text = _THINK.sub("", answer or "")

    def hit(rule: dict[str, Any]) -> bool:
        return any(re.search(p, text, re.I | re.S) for p in rule["any"])

    found = [r["label"] for r in expect if hit(r)]
    missing = [r["label"] for r in expect if r["label"] not in found]
    violated = [r["label"] for r in forbid if hit(r)]
    return {
        "passed": not missing and not violated,
        "score": len(found) / len(expect),
        "found": found,
        "missing": missing,
        "forbidden": violated,
    }


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def default_level(category: TaskCategory) -> ReleaseLevel:
    return ReleaseLevel.ASSISTED if category in DEFAULT_ASSISTED else ReleaseLevel.LOCKED


def level_row(session: Session, agent_id: str, category: TaskCategory) -> AgentCategoryLevel | None:
    return session.get(AgentCategoryLevel, (agent_id, category))


def level_of(session: Session, agent_id: str, category: TaskCategory) -> ReleaseLevel:
    row = level_row(session, agent_id, category)
    return row.level if row else default_level(category)


def ensure_delegable(session: Session, agent: Agent, category: TaskCategory) -> None:
    """Policy: Gesperrte Kategorien werden nie delegiert – auch nicht, wenn es billiger wäre."""
    if level_of(session, agent.id, category) is ReleaseLevel.LOCKED:
        raise ConflictError(
            f"Agent „{agent.name}“ ist für die Kategorie „{category.value}“ gesperrt. "
            "Freigabe erst nach bestandenem Benchmark oder durch den Benutzer (Seite Benchmark)."
        )


# --- Starten und Auswerten -------------------------------------------------------------------------------


def start(
    session: Session,
    runner: RunManager,
    root: Path,
    work_root: Path,
    *,
    agent_id: str,
    benchmark_ids: list[str] | None,
    category: TaskCategory | None,
    repeat: int,
) -> list[BenchmarkRun]:
    agent = session.get(Agent, agent_id)
    if agent is None:
        raise NotFoundError(f"Agent {agent_id} nicht gefunden.")
    impl = registry.implementation(agent.adapter_type)
    if not agent.enabled or impl is None:
        raise ConflictError(f"Agent „{agent.name}“ ist deaktiviert oder hat keinen ausführbaren Adapter.")
    with_folder = impl.capabilities.supports_working_directory
    if not 1 <= repeat <= MAX_REPEAT:
        raise ValidationFailedError(f"Wiederholungen müssen zwischen 1 und {MAX_REPEAT} liegen.")
    selected = [
        b
        for b in load_all(root)
        if (not benchmark_ids or b.id in benchmark_ids) and (category is None or b.category is category)
    ]
    if benchmark_ids and len(selected) != len(set(benchmark_ids)):
        raise NotFoundError("Mindestens eine Benchmark-Aufgabe gibt es nicht.")
    if not selected:
        raise ValidationFailedError("Keine passende Benchmark-Aufgabe gefunden.")

    created: list[BenchmarkRun] = []
    for _ in range(repeat):
        for bench in selected:
            project = _work_project(session, work_root, bench) if with_folder else None
            task = tasks.create(
                session,
                TaskCreate(
                    title=bench.title,  # neutraler Titel: der Agent soll nicht wissen, dass er geprüft wird
                    description=bench.prompt_for(with_folder=with_folder),
                    category=bench.category,
                    risk_level=RiskLevel.LOW,
                    project_id=project.id if project else None,
                ),
                allow_archived_project=True,  # Benchmark-Projekte sind archiviert (ADR 0029)
            )
            tasks.assign(
                session, task.id, AssignmentCreate(agent_id=agent.id, reason=f"Benchmark {bench.id}")
            )
            row = BenchmarkRun(
                benchmark_id=bench.id,
                category=bench.category,
                agent_id=agent.id,
                task_id=task.id,
                fingerprint=bench.fingerprint,
                # Schlüssel zum Startzeitpunkt festhalten: spätere Änderungen verfälschen nichts.
                details={
                    "expect": bench.expect,
                    "forbid": bench.forbid,
                    "code": bench.code,
                    "bench_dir": str(bench.folder),
                    "workdir": project.path if project else None,
                },
            )
            session.add(row)
            session.commit()
            created.append(row)
    events.record(
        session,
        "benchmark.started",
        actor_kind=ActorKind.USER,
        agent_id=agent.id,
        data={"benchmarks": [b.id for b in selected], "repeat": repeat, "runs": len(created)},
    )
    session.commit()
    advance(session, runner)
    return created


def _work_project(session: Session, work_root: Path, bench: BenchmarkTask) -> Project:
    """Eigener Arbeitsordner je Benchmark-Aufgabe; wird vor jedem Lauf auf den Ausgangszustand gesetzt.

    Das Projekt ist archiviert (ADR 0029): normale Aufgaben und Läufe sind dort gesperrt, beobachtete
    Sitzungen werden ihm nicht zugeordnet. Nur Benchmark-Läufe haben die Ausnahme.
    """
    name = f"Benchmark {bench.id}"
    path = work_root / bench.id.replace("/", "__")
    project = session.scalar(select(Project).where(Project.name == name))
    if project is not None and not project.benchmark:
        # Der Name allein macht kein Arbeitsprojekt (P3-7). Übernommen wird nur ein Projekt in genau
        # diesem Arbeitsordner (etwa nach einem Abbruch vor dem ersten Durchgang); ein Ordner gehört
        # höchstens einem Projekt.
        if path_key(project.path) != path_key(str(path)):
            raise ConflictError(
                f"Projektname „{name}“ ist schon von einem anderen Projekt belegt – "
                "der Benchmark verwendet ihn für sein Arbeitsprojekt."
            )
        project.benchmark = True
        session.commit()
    if project is None:
        path.mkdir(parents=True, exist_ok=True)
        project = Project(
            name=name,
            path=str(path),
            description="Vom Benchmark verwaltet – Inhalt wird vor jedem Lauf zurückgesetzt.",
            check_commands=[],
            use_worktrees=False,
            status=ProjectStatus.ARCHIVED,
            benchmark=True,  # gesetzt im selben Commit, in dem das Projekt entsteht
        )
        session.add(project)
        session.commit()
    elif project.status is not ProjectStatus.ARCHIVED:  # vor ADR 0029 aktiv angelegt
        project.status = ProjectStatus.ARCHIVED
        events.record(
            session, "project.archived", actor_kind=ActorKind.SYSTEM, data={"project_id": project.id}
        )
        session.commit()
    return project


def _reset_workdir(row: BenchmarkRun) -> None:
    workdir = row.details.get("workdir")
    if not workdir:
        return
    path = Path(workdir)
    shutil.rmtree(path, ignore_errors=True)
    fixture = Path(row.details["bench_dir"]) / "fixture"
    if row.details.get("code") and fixture.is_dir():
        shutil.copytree(fixture, path)
    else:
        path.mkdir(parents=True, exist_ok=True)


def advance(session: Session, runner: RunManager) -> None:
    """Beendete Läufe auswerten und je Agent den nächsten wartenden Benchmark starten (ein Lauf je Agent)."""
    with _ADVANCE_LOCK:
        evaluate_pending(session)
        waiting = list(
            session.scalars(
                select(BenchmarkRun)
                .where(
                    BenchmarkRun.status == BenchmarkStatus.PENDING,
                    BenchmarkRun.task_id.not_in(select(Run.task_id)),
                )
                .order_by(BenchmarkRun.created_at)
            )
        )
        started: set[str] = set()
        for row in waiting:
            if row.agent_id in started:
                continue
            busy = session.scalar(
                select(Run.id).where(Run.agent_id == row.agent_id, Run.status.in_(ACTIVE_RUN_STATES))
            )
            if busy is not None:
                continue  # Agent arbeitet gerade (auch an echten Aufgaben) – später weiter
            if row.details.get("workdir") and _workdir_in_use(session, row):
                continue  # gleicher Arbeitsordner wird gerade von einem anderen Agenten benutzt
            try:
                _reset_workdir(row)
                runner.start_run(session, row.task_id, benchmark=True)
                started.add(row.agent_id)
            except ConflictError as exc:
                session.rollback()
                # Ein Lauf, der nicht starten kann, ist ein Fehlschlag – kein fehlender Datenpunkt.
                row.status = BenchmarkStatus.FAILED
                row.score = 0.0
                row.details = {
                    **row.details,
                    "run_status": "not_started",
                    "error": "; ".join([exc.message, *exc.details]),
                }
                row.evaluated_at = utcnow()
                session.commit()
                _close_task(session, row.task_id, False, {"error": exc.message})
                refresh_level(session, row.agent_id, row.category)


def _workdir_in_use(session: Session, row: BenchmarkRun) -> bool:
    others = session.scalars(
        select(BenchmarkRun).where(
            BenchmarkRun.status == BenchmarkStatus.PENDING,
            BenchmarkRun.benchmark_id == row.benchmark_id,
            BenchmarkRun.id != row.id,
            BenchmarkRun.task_id.in_(select(Run.task_id)),
        )
    )
    return any(o.details.get("workdir") == row.details.get("workdir") for o in others)


def evaluate_pending(session: Session) -> int:
    """Wertet alle beendeten, noch offenen Benchmark-Läufe aus. Gibt die Anzahl ausgewerteter Läufe zurück."""
    done = 0
    touched: set[tuple[str, TaskCategory]] = set()
    pending = list(
        session.scalars(select(BenchmarkRun).where(BenchmarkRun.status == BenchmarkStatus.PENDING))
    )
    for row in pending:
        run = session.scalar(select(Run).where(Run.task_id == row.task_id).order_by(Run.created_at.desc()))
        task = session.get(Task, row.task_id)
        if task is None:
            continue
        if run is None or run.status in ACTIVE_RUN_STATES:
            continue  # wartet noch in der Warteschlange bzw. läuft
        outcome: dict[str, Any]
        if run.status is RunStatus.SUCCEEDED and row.details.get("code"):
            workdir = row.details.get("workdir")
            outcome = grade_code(
                row.details["code"],
                Path(row.details["bench_dir"]),
                task.result,
                Path(workdir) if workdir else None,
            )
            outcome["run_status"] = run.status.value
        elif run.status is RunStatus.SUCCEEDED:
            outcome = grade(task.result, row.details.get("expect", []), row.details.get("forbid", []))
            outcome["run_status"] = run.status.value
        else:
            outcome = {"passed": False, "score": 0.0, "run_status": run.status.value, "error": run.error}
        if run.started_at and run.ended_at:
            outcome["duration_ms"] = int((run.ended_at - run.started_at).total_seconds() * 1000)
        passed = bool(outcome.pop("passed"))
        row.status = BenchmarkStatus.PASSED if passed else BenchmarkStatus.FAILED
        row.score = float(outcome.pop("score"))
        row.details = {**row.details, **outcome}
        row.evaluated_at = utcnow()
        session.commit()
        _close_task(session, task.id, passed, outcome)
        touched.add((row.agent_id, row.category))
        done += 1
    for agent_id, category in touched:
        refresh_level(session, agent_id, category)
    return done


def _close_task(session: Session, task_id: str, passed: bool, outcome: dict[str, Any]) -> None:
    """Benchmark-Aufgabe über das reguläre Qualitätsgate abschließen (nie daran vorbei)."""
    task = tasks.get(session, task_id)
    note = (
        "Schlüssel erfüllt" if passed else f"Nicht bestanden: {json.dumps(outcome, ensure_ascii=False)[:900]}"
    )
    try:
        if task.status is TaskStatus.IN_REVIEW:
            check = QualityCheck(task_id=task.id, name=CHECK_NAME, kind=CheckKind.VALIDATION, required=True)
            session.add(check)
            session.commit()
            status = CheckStatus.PASSED if passed else CheckStatus.FAILED
            tasks.report_check(
                session, check.id, CheckReport(status=status, details=note), actor=ActorKind.SYSTEM
            )
            session.refresh(task)
        target = TaskStatus.SUCCEEDED if passed else TaskStatus.FAILED
        if not can_transition(task.status, target):
            target = TaskStatus.CANCELLED  # z. B. Lauf abgebrochen (wartend) oder nie gestartet (zugewiesen)
        tasks.transition(
            session,
            task.id,
            TaskTransition(to=target, reason=f"Benchmark ausgewertet: {note}", expected_version=task.version),
            actor=ActorKind.SYSTEM,
        )
    except ConflictError:
        session.rollback()  # Aufgabe bleibt sichtbar offen; das Benchmark-Ergebnis ist bereits gespeichert.


# --- Stufen ----------------------------------------


def stats(session: Session, agent_id: str, category: TaskCategory) -> tuple[int, int]:
    rows = session.scalars(
        select(BenchmarkRun.status).where(
            BenchmarkRun.agent_id == agent_id,
            BenchmarkRun.category == category,
            BenchmarkRun.status != BenchmarkStatus.PENDING,
        )
    )
    statuses = list(rows)
    return sum(1 for s in statuses if s is BenchmarkStatus.PASSED), len(statuses)


def _ever_failed() -> Select[str | None]:
    """Aufgaben, die jemals „fehlgeschlagen“ erreicht haben (Ereignisse werden nie gelöscht, ADR 0028)."""
    failed = TaskStatus.FAILED.value
    # „from“ deckt auch Aufgaben ab, deren FAILED nicht über apply_status gesetzt wurde (Altbestand)
    return select(Event.task_id).where(
        Event.type == "task.status_changed",
        or_(Event.data["to"].as_string() == failed, Event.data["from"].as_string() == failed),
    )


def _finished_for_rating() -> ColumnElement[bool]:
    """Abgeschlossene Aufgaben für die Bewertung: erfolgreich, gescheitert oder nach Scheitern abgebrochen.

    Ein abgebrochener Fehlschlag bleibt ein Fehlschlag (ADR 0027) – auch wenn zwischen Scheitern und Abbruch
    neu geplant wurde (ADR 0028). Erkannt an den Ereignissen, nicht an attempts.
    """
    return or_(
        Task.status.in_([TaskStatus.SUCCEEDED, TaskStatus.FAILED]),
        and_(Task.status == TaskStatus.CANCELLED, Task.id.in_(_ever_failed())),
    )


def _real_failures(session: Session, agent_id: str, category: TaskCategory) -> tuple[int, int]:
    """Gescheiterte unter den letzten DEMOTE_WINDOW abgeschlossenen echten (Nicht-Benchmark-)Aufgaben.

    Gescheitert = nicht erfolgreich oder jemals „fehlgeschlagen“, auch nach FAILED → PLANNED und späterem
    Erfolg (ADR 0028, Punkt 6). Benchmark-Aufgaben zählen nie mit.
    """
    bench_tasks = select(BenchmarkRun.task_id)
    finished = session.execute(
        select(Task.status, Task.id.in_(_ever_failed()))
        .where(
            Task.responsible_agent_id == agent_id,
            Task.category == category,
            _finished_for_rating(),
            Task.id.not_in(bench_tasks),
        )
        .order_by(Task.completed_at.desc())
        .limit(DEMOTE_WINDOW)
    ).all()
    return sum(1 for status, ever in finished if ever or status is not TaskStatus.SUCCEEDED), len(finished)


def corrections(session: Session, agent_id: str, category: TaskCategory) -> tuple[int, int]:
    """Korrekturquote: abgeschlossene echte Aufgaben, bei denen mindestens ein Review abgelehnt wurde."""
    finished = list(
        session.scalars(
            select(Task.id).where(
                Task.responsible_agent_id == agent_id,
                Task.category == category,
                _finished_for_rating(),
                Task.id.not_in(select(BenchmarkRun.task_id)),
            )
        )
    )
    if not finished:
        return 0, 0
    review_checks = set(
        session.scalars(
            select(QualityCheck.id).where(
                QualityCheck.task_id.in_(finished), QualityCheck.kind == CheckKind.REVIEW
            )
        )
    )
    rejected = {
        e.task_id
        for e in session.scalars(
            select(Event).where(Event.type == "check.reported", Event.task_id.in_(finished))
        )
        if e.data.get("to") == CheckStatus.FAILED.value and e.data.get("check_id") in review_checks
    }
    return len(rejected), len(finished)


def _step_down(level: ReleaseLevel) -> ReleaseLevel:
    return _ORDER[max(0, _ORDER.index(level) - 1)]


def refresh_level(session: Session, agent_id: str, category: TaskCategory) -> ReleaseLevel:
    row = level_row(session, agent_id, category)
    k, n = stats(session, agent_id, category)
    lower, upper = wilson(k, n)
    if row is not None and row.source is LevelSource.USER:
        level, source, reason = row.level, LevelSource.USER, row.reason
    elif n and lower >= PROMOTE_LOWER:
        level, source = ReleaseLevel.REVIEW, LevelSource.BENCHMARK
        reason = f"Benchmark {k}/{n} bestanden, untere Grenze {lower:.2f} ≥ {PROMOTE_LOWER}"
    elif n and upper < LOCK_UPPER:
        level, source = ReleaseLevel.LOCKED, LevelSource.BENCHMARK
        reason = f"Benchmark {k}/{n} bestanden, obere Grenze {upper:.2f} < {LOCK_UPPER}"
    else:
        level, source = default_level(category), LevelSource.DEFAULT
        reason = f"Startwert (Benchmark {k}/{n})" if n else "Startwert laut Konzept"

    failed, window = _real_failures(session, agent_id, category)
    corrected, finished = corrections(session, agent_id, category)
    causes = []
    if failed >= DEMOTE_FAILURES:
        causes.append(f"{failed} von {window} echten Aufgaben gescheitert")
    if finished >= MIN_CORRECTION_SAMPLE and corrected / finished > MAX_CORRECTION_RATE:
        causes.append(f"Korrekturquote {corrected}/{finished} über {MAX_CORRECTION_RATE:.0%}")
    if causes and level is not ReleaseLevel.LOCKED:
        level, source = _step_down(level), LevelSource.PERFORMANCE
        reason = f"{', '.join(causes)} – um eine Stufe herabgesetzt"

    previous = row.level if row else default_level(category)
    if row is None and source is LevelSource.DEFAULT:
        return level
    if row is None:
        row = AgentCategoryLevel(
            agent_id=agent_id, category=category, level=level, source=source, reason=reason
        )
        session.add(row)
    elif (row.level, row.source, row.reason) == (level, source, reason):
        return level
    else:
        row.level, row.source, row.reason = level, source, reason
    if previous is not level:
        _record_change(session, agent_id, category, previous, level, reason, ActorKind.SYSTEM)
    session.commit()
    return level


def set_level(
    session: Session, agent_id: str, category: TaskCategory, level: ReleaseLevel, reason: str
) -> AgentCategoryLevel:
    if session.get(Agent, agent_id) is None:
        raise NotFoundError(f"Agent {agent_id} nicht gefunden.")
    if len(reason.strip()) < 3:
        raise ValidationFailedError("Bitte eine kurze Begründung angeben.")
    row = level_row(session, agent_id, category)
    previous = row.level if row else default_level(category)
    if row is None:
        row = AgentCategoryLevel(
            agent_id=agent_id, category=category, level=level, source=LevelSource.USER, reason=""
        )
        session.add(row)
    row.level, row.source, row.reason = level, LevelSource.USER, f"Benutzer: {reason.strip()}"
    _record_change(session, agent_id, category, previous, level, row.reason, ActorKind.USER)
    session.commit()
    return row


def reset_level(session: Session, agent_id: str, category: TaskCategory) -> ReleaseLevel:
    """Benutzerfestlegung aufheben; danach gilt wieder die automatische Ableitung."""
    row = level_row(session, agent_id, category)
    if row is not None and row.source is LevelSource.USER:
        row.source, row.reason = LevelSource.DEFAULT, "Benutzerfestlegung aufgehoben"
        session.flush()
    return refresh_level(session, agent_id, category)


def _record_change(
    session: Session,
    agent_id: str,
    category: TaskCategory,
    previous: ReleaseLevel,
    level: ReleaseLevel,
    reason: str,
    actor: ActorKind,
) -> None:
    events.record(
        session,
        "agent.level_changed",
        actor_kind=actor,
        agent_id=agent_id,
        data={"category": category.value, "from": previous.value, "to": level.value, "reason": reason},
    )


# --- Lesen ----------------------------------------


def profiles(session: Session) -> list[dict[str, Any]]:
    result = []
    for agent in session.scalars(select(Agent).order_by(Agent.name)):
        cats = []
        for category in TaskCategory:
            k, n = stats(session, agent.id, category)
            lower, upper = wilson(k, n)
            row = level_row(session, agent.id, category)
            failed, window = _real_failures(session, agent.id, category)
            corrected, finished = corrections(session, agent.id, category)
            cats.append(
                {
                    "category": category.value,
                    "passed": k,
                    "runs": n,
                    "lower": round(lower, 3) if n else None,
                    "upper": round(upper, 3) if n else None,
                    "level": (row.level if row else default_level(category)).value,
                    "source": (row.source if row else LevelSource.DEFAULT).value,
                    "reason": row.reason if row else "Startwert laut Konzept",
                    "real_failed": failed,
                    "real_finished": window,
                    "corrected": corrected,
                    "finished": finished,
                }
            )
        result.append(
            {"agent_id": agent.id, "agent": agent.name, "enabled": agent.enabled, "categories": cats}
        )
    return result


def _findings(details: dict[str, Any]) -> list[str]:
    """Was zum Bestehen fehlte – lesbar für die Oberfläche."""
    notes = list(details.get("missing", []))
    if details.get("tests_failed"):
        failed = details["tests_failed"]
        notes.append(f"{failed} von {failed + details.get('tests_passed', 0)} Tests rot")
    notes += [f"Fehler nicht erkannt: {m}" for m in details.get("survived", [])]
    notes += [f"verändert: {v}" for v in details.get("violations", [])]
    if details.get("timeout"):
        notes.append("Zeitlimit der Prüfung überschritten")
    if details.get("error") and details.get("run_status") == "succeeded":
        notes.append(str(details["error"]))
    return notes


def recent_runs(session: Session, limit: int = 100) -> list[dict[str, Any]]:
    rows = session.scalars(select(BenchmarkRun).order_by(BenchmarkRun.created_at.desc()).limit(limit))
    names = {a.id: a.name for a in session.scalars(select(Agent))}
    return [
        {
            "id": r.id,
            "benchmark_id": r.benchmark_id,
            "category": r.category.value,
            "agent_id": r.agent_id,
            "agent": names.get(r.agent_id, r.agent_id),
            "task_id": r.task_id,
            "status": r.status.value,
            "score": r.score,
            "missing": _findings(r.details),
            "forbidden": r.details.get("forbidden", []),
            "run_status": r.details.get("run_status"),
            "duration_ms": r.details.get("duration_ms"),
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]
