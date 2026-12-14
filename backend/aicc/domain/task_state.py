"""Zustandsautomat für Aufgaben und risikobasiertes Qualitätsgate.

Reine Domänenlogik ohne Datenbankzugriff, damit sie isoliert testbar ist.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from aicc.domain.enums import CheckStatus, RiskLevel, TaskStatus

S = TaskStatus

TERMINAL: frozenset[TaskStatus] = frozenset({S.SUCCEEDED, S.CANCELLED})

ALLOWED_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    S.NEW: frozenset({S.PLANNED, S.WAITING, S.ASSIGNED, S.CANCELLED}),
    S.PLANNED: frozenset({S.WAITING, S.ASSIGNED, S.CANCELLED}),
    S.WAITING: frozenset({S.PLANNED, S.ASSIGNED, S.CANCELLED}),
    S.ASSIGNED: frozenset({S.IN_PROGRESS, S.WAITING, S.PLANNED, S.CANCELLED}),
    S.IN_PROGRESS: frozenset({S.BLOCKED, S.WAITING, S.IN_REVIEW, S.FAILED, S.CANCELLED}),
    S.BLOCKED: frozenset({S.IN_PROGRESS, S.FAILED, S.CANCELLED}),
    S.IN_REVIEW: frozenset({S.SUCCEEDED, S.IN_PROGRESS, S.FAILED, S.CANCELLED}),
    # Erneuter Versuch nur über neue Planung; Abbruch eines Fehlschlags nur mit Begründung (ADR 0027).
    S.FAILED: frozenset({S.PLANNED, S.CANCELLED}),
    S.SUCCEEDED: frozenset(),
    S.CANCELLED: frozenset(),
}

# Mindestlänge der Begründung für FAILED → CANCELLED (ADR 0027).
MIN_REASON_CANCEL_FAILED = 3

# Ab diesem Risiko muss mindestens eine verpflichtende Prüfung bestanden sein.
_RISK_ORDER = [RiskLevel.LOW, RiskLevel.MEDIUM, RiskLevel.HIGH, RiskLevel.CRITICAL]
_MIN_REQUIRED_CHECKS: dict[RiskLevel, int] = {
    RiskLevel.LOW: 0,
    RiskLevel.MEDIUM: 1,
    RiskLevel.HIGH: 1,
    RiskLevel.CRITICAL: 2,
}


class TransitionError(ValueError):
    """Unzulässiger Statuswechsel."""


def can_transition(current: TaskStatus, target: TaskStatus) -> bool:
    return target in ALLOWED_TRANSITIONS[current]


def ensure_transition(current: TaskStatus, target: TaskStatus) -> None:
    if not can_transition(current, target):
        allowed = ", ".join(sorted(s.value for s in ALLOWED_TRANSITIONS[current])) or "keine"
        raise TransitionError(
            f"Statuswechsel {current.value} → {target.value} ist nicht erlaubt (erlaubt: {allowed})."
        )


@dataclass(frozen=True)
class CheckSnapshot:
    name: str
    required: bool
    status: CheckStatus


@dataclass
class GateResult:
    passed: bool
    reasons: list[str] = field(default_factory=list)


def evaluate_gate(
    *,
    risk: RiskLevel,
    result_text: str | None,
    checks: Iterable[CheckSnapshot],
    open_dependencies: int = 0,
) -> GateResult:
    """Prüft, ob eine Aufgabe als erfolgreich abgeschlossen gelten darf.

    Regeln (siehe docs/03-architektur.md, Abschnitt Qualitätsgate):
    1. Ein dokumentiertes Ergebnis liegt vor.
    2. Keine verpflichtende Prüfung ist offen, fehlgeschlagen oder fehlerhaft.
       „Übersprungen“ zählt bei verpflichtenden Prüfungen als nicht bestanden.
    3. Je nach Risiko ist eine Mindestanzahl bestandener verpflichtender Prüfungen nötig.
    4. Alle Abhängigkeiten sind erfolgreich abgeschlossen.
    """
    reasons: list[str] = []
    if not result_text or not result_text.strip():
        reasons.append("Es ist kein Ergebnis dokumentiert.")

    required = [c for c in checks if c.required]
    not_passed = [c for c in required if c.status is not CheckStatus.PASSED]
    for c in not_passed:
        reasons.append(f"Verpflichtende Prüfung „{c.name}“ ist nicht bestanden (Status: {c.status.value}).")

    passed_count = len(required) - len(not_passed)
    minimum = _MIN_REQUIRED_CHECKS[risk]
    if passed_count < minimum:
        reasons.append(
            f"Risiko „{risk.value}“ erfordert mindestens {minimum} bestandene verpflichtende "
            f"Prüfung(en), vorhanden: {passed_count}."
        )

    if open_dependencies:
        reasons.append(f"{open_dependencies} Abhängigkeit(en) sind noch nicht erfolgreich abgeschlossen.")

    return GateResult(passed=not reasons, reasons=reasons)
