"""Freigabestufen: einzige Quelle und serverseitige Durchsetzung (ADR 0017, 0031).

Jede Zuweisung eines verantwortlichen Agenten und jeder Lauf prüft hier, ob die Stufe des Agenten in der
Kategorie der Aufgabe für deren Risiko und Komplexität reicht. Die Komplexität ist seit Migration 0014
gespeichert; nicht eingestufte Aufgaben (NULL, Altbestand) gelten als „complex“ (ADR 0031).
Ausgenommen sind nur interne Benchmark-Aufgaben (ADR 0017: gerade gesperrte Agenten werden dort geprüft).
Das Modul hängt von keinem anderen Dienst ab, damit Aufgaben-, Lauf- und Benchmark-Dienst es nutzen können.
"""

from __future__ import annotations

from typing import Literal, get_args

from sqlalchemy.orm import Session

from aicc.domain.enums import ReleaseLevel, RiskLevel, TaskCategory, TaskComplexity
from aicc.models import Agent, AgentCategoryLevel, Task
from aicc.services.errors import ConflictError, ValidationFailedError

Complexity = Literal["simple", "normal", "complex"]
COMPLEXITIES: tuple[str, ...] = get_args(Complexity)
ORDER = (ReleaseLevel.LOCKED, ReleaseLevel.ASSISTED, ReleaseLevel.REVIEW, ReleaseLevel.AUTONOMOUS)
RISK_ORDER = (RiskLevel.LOW, RiskLevel.MEDIUM, RiskLevel.HIGH, RiskLevel.CRITICAL)
COMPLEXITY_ORDER = (TaskComplexity.SIMPLE, TaskComplexity.NORMAL, TaskComplexity.COMPLEX)
MAX_PARENT_DEPTH = 64
# Nicht eingestufte Komplexität (NULL) = „complex“, kein Rückfall auf „normal“ (ADR 0031, Entscheidung 1).
UNSTORED_COMPLEXITY = TaskComplexity.COMPLEX
DEFAULT_ASSISTED = frozenset({TaskCategory.RESEARCH, TaskCategory.LOG_ANALYSIS, TaskCategory.DOCUMENTATION})


def default_level(category: TaskCategory) -> ReleaseLevel:
    return ReleaseLevel.ASSISTED if category in DEFAULT_ASSISTED else ReleaseLevel.LOCKED


def level_row(session: Session, agent_id: str, category: TaskCategory) -> AgentCategoryLevel | None:
    return session.get(AgentCategoryLevel, (agent_id, category))


def level_of(session: Session, agent_id: str, category: TaskCategory) -> ReleaseLevel:
    row = level_row(session, agent_id, category)
    return row.level if row else default_level(category)


def required_level(risk: RiskLevel, complexity: Complexity) -> ReleaseLevel:
    """Mindeststufe für eine Delegation; nie `autonomous` – die vergibt nur der Benutzer."""
    if risk in (RiskLevel.HIGH, RiskLevel.CRITICAL) or complexity == "complex":
        return ReleaseLevel.REVIEW
    return ReleaseLevel.ASSISTED


def ensure_release(
    session: Session, agent: Agent, category: TaskCategory, risk: object, complexity: object
) -> None:
    """Lehnt ab, wenn die Stufe nicht reicht. Fehlende oder ungültige Angaben gelten nie als Freigabe."""
    try:
        risk_level = RiskLevel(risk)
    except ValueError:
        raise ValidationFailedError(f"Ungültige oder fehlende Risikostufe: {risk!r}.") from None
    if complexity not in COMPLEXITIES:
        raise ValidationFailedError(f"Ungültige oder fehlende Komplexität: {complexity!r}.")
    try:
        level = level_of(session, agent.id, category)
    except (LookupError, ValueError):  # unlesbarer Eintrag in der Datenbank
        level = None
    if level not in ORDER or level is ReleaseLevel.LOCKED:
        raise ConflictError(
            f"Agent „{agent.name}“ ist für die Kategorie „{category.value}“ gesperrt. "
            "Freigabe erst nach bestandenem Benchmark oder durch den Benutzer (Seite Benchmark)."
        )
    needed = required_level(risk_level, complexity)  # type: ignore[arg-type]
    if ORDER.index(level) < ORDER.index(needed):
        raise ConflictError(
            f"Agent „{agent.name}“ hat in „{category.value}“ die Stufe {level.value}; "
            f"Risiko {risk_level.value} / Komplexität {complexity} verlangt mindestens {needed.value}. "
            "Freigabe erst nach bestandenem Benchmark oder durch den Benutzer (Seite Benchmark)."
        )


def _chain(session: Session, task: Task) -> list[Task]:
    """Aufgabe und alle Oberaufgaben. Zyklus, zu tiefe Kette oder fehlende Oberaufgabe gelten nie als
    Freigabe (409)."""
    seen = {task.id}
    chain = [task]
    node = task
    while node.parent_id is not None:
        if node.parent_id in seen or len(seen) > MAX_PARENT_DEPTH:
            raise ConflictError(f"Oberaufgaben-Kette von Aufgabe {task.id} ist zyklisch oder zu tief.")
        seen.add(node.parent_id)
        try:
            parent = session.get(Task, node.parent_id)
        except LookupError:  # unlesbarer Eintrag in der Datenbank
            parent = None
        if parent is None:
            raise ConflictError(
                f"Oberaufgabe {node.parent_id} von Aufgabe {node.id} fehlt oder ist unlesbar."
            )
        chain.append(parent)
        node = parent
    return chain


def effective_risk(session: Session, task: Task) -> RiskLevel:
    """Höchstes Risiko der Aufgabe und aller Oberaufgaben (ADR 0031, Nachtrag)."""
    worst = RiskLevel.LOW
    for node in _chain(session, task):
        try:
            risk = RiskLevel(node.risk_level)
        except ValueError:
            raise ConflictError(f"Aufgabe {node.id}: unlesbare Risikostufe {node.risk_level!r}.") from None
        worst = max(worst, risk, key=RISK_ORDER.index)
    return worst


def effective_complexity(session: Session, task: Task) -> TaskComplexity:
    """Höchste Komplexität der Aufgabe und aller Oberaufgaben; nicht eingestuft (NULL) zählt als complex."""
    worst = TaskComplexity.SIMPLE
    for node in _chain(session, task):
        if node.complexity is None:
            return UNSTORED_COMPLEXITY
        try:
            complexity = TaskComplexity(node.complexity)
        except ValueError:
            raise ConflictError(f"Aufgabe {node.id}: unlesbare Komplexität {node.complexity!r}.") from None
        worst = max(worst, complexity, key=COMPLEXITY_ORDER.index)
    return worst


def effective_requirement(session: Session, task: Task, complexity: Complexity) -> ReleaseLevel:
    """Mindeststufe für die Aufgabe unter Berücksichtigung der ganzen Oberaufgaben-Kette."""
    return required_level(effective_risk(session, task), complexity)


def ensure_delegation(
    session: Session, agent: Agent, category: TaskCategory, risk: object, complexity: object
) -> None:
    """Vorprüfung vor dem Anlegen, damit eine abgelehnte Delegation keine Aufgabe zurücklässt.

    Die Komplexität wird gespeichert; die Oberaufgaben-Kette prüft vorher ensure_not_weaker_than_parent.
    """
    ensure_release(session, agent, category, risk, complexity)


def ensure_task_release(session: Session, agent: Agent, task: Task) -> None:
    ensure_release(
        session, agent, task.category, effective_risk(session, task), effective_complexity(session, task)
    )


def ensure_not_weaker_than_parent(
    session: Session, parent_id: str | None, risk: object, complexity: object = None
) -> None:
    """Teilaufgabe darf weder niedrigeres Risiko noch niedrigere Komplexität haben als ihre Oberaufgaben-Kette
    (422, keine Hochstufung). Komplexität None = nicht eingestuft = complex, also nie niedriger."""
    if parent_id is None:
        return
    parent = session.get(Task, parent_id)
    if parent is None:
        raise ConflictError(f"Oberaufgabe {parent_id} fehlt.")
    try:
        own = RiskLevel(risk)
    except ValueError:
        raise ValidationFailedError(f"Ungültige oder fehlende Risikostufe: {risk!r}.") from None
    inherited = effective_risk(session, parent)
    if RISK_ORDER.index(own) < RISK_ORDER.index(inherited):
        raise ValidationFailedError(
            f"Risiko {own.value} liegt unter dem der Oberaufgabe ({inherited.value}). "
            "Teilaufgaben werden nicht still hochgestuft – bitte mindestens dieses Risiko angeben."
        )
    try:
        own_complexity = UNSTORED_COMPLEXITY if complexity is None else TaskComplexity(complexity)
    except ValueError:
        raise ValidationFailedError(f"Ungültige Komplexität: {complexity!r}.") from None
    inherited_complexity = effective_complexity(session, parent)
    if COMPLEXITY_ORDER.index(own_complexity) < COMPLEXITY_ORDER.index(inherited_complexity):
        raise ValidationFailedError(
            f"Komplexität {own_complexity.value} liegt unter der der Oberaufgabe "
            f"({inherited_complexity.value}; nicht eingestuft gilt als complex). Teilaufgaben werden nicht "
            "still hochgestuft – bitte mindestens diese Komplexität angeben."
        )
