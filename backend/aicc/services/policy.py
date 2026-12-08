"""Orchestrator-Policy (ADR 0018): selbst erledigen, delegieren, zerlegen oder Rückfrage – nach festen Regeln.

Die Empfehlung beruht nur auf gemessenen Daten (Freigabestufe, Benchmark-Intervall, Korrekturquote,
Auslastung) und ist begründet. Sie entscheidet nichts selbst: Der Orchestrator (laufende Claude-Code-Sitzung)
folgt ihr oder weicht begründet ab. Gesperrte Kategorien bleiben unabhängig davon gesperrt (ensure_delegable).
"""

from __future__ import annotations

from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from aicc.adapters import registry
from aicc.domain.enums import ACTIVE_RUN_STATES, AgentStatus, ReleaseLevel, RiskLevel, TaskCategory
from aicc.models import Agent, Run
from aicc.services import benchmark

Complexity = Literal["simple", "normal", "complex"]

# Startwerte; Änderung nur mit neuer ADR.
MAX_CORRECTION_RATE = 0.3  # mehr Nacharbeit als das → nicht delegieren …
MIN_CORRECTION_SAMPLE = 5  # … aber erst ab so vielen abgeschlossenen echten Aufgaben
_ORDER = [ReleaseLevel.LOCKED, ReleaseLevel.ASSISTED, ReleaseLevel.REVIEW, ReleaseLevel.AUTONOMOUS]
_UNAVAILABLE = {AgentStatus.PAUSED, AgentStatus.STOPPED}


def required_level(risk: RiskLevel, complexity: Complexity) -> ReleaseLevel:
    """Hohes Risiko oder komplexe Aufgaben nur an Agenten, die im Benchmark nachweislich bestehen."""
    if risk is RiskLevel.HIGH or complexity == "complex":
        return ReleaseLevel.REVIEW
    return ReleaseLevel.ASSISTED


def _candidate(
    session: Session, agent: Agent, category: TaskCategory, needed: ReleaseLevel
) -> dict[str, Any]:
    level = benchmark.level_of(session, agent.id, category)
    passed, runs = benchmark.stats(session, agent.id, category)
    lower, _ = benchmark.wilson(passed, runs)
    corrected, finished = benchmark.corrections(session, agent.id, category)
    busy = session.scalar(select(Run.id).where(Run.agent_id == agent.id, Run.status.in_(ACTIVE_RUN_STATES)))
    impl = registry.implementation(agent.adapter_type)
    blockers = []
    if not agent.enabled or impl is None:
        blockers.append("deaktiviert oder ohne ausführbaren Adapter")
    if agent.status in _UNAVAILABLE:
        blockers.append(f"Status {agent.status.value}")
    if _ORDER.index(level) < _ORDER.index(needed):
        blockers.append(f"Stufe {level.value}, nötig mindestens {needed.value}")
    rate = corrected / finished if finished else None
    if rate is not None and finished >= MIN_CORRECTION_SAMPLE and rate > MAX_CORRECTION_RATE:
        blockers.append(f"Korrekturquote {corrected}/{finished} zu hoch")
    return {
        "agent_id": agent.id,
        "agent": agent.name,
        "level": level.value,
        "benchmark": f"{passed}/{runs}",
        "lower": round(lower, 3) if runs else None,
        "correction": f"{corrected}/{finished}" if finished else None,
        "busy": busy is not None,
        "local": agent.adapter_type == "ollama",
        "eligible": not blockers,
        "blockers": blockers,
        "_rank": (_ORDER.index(level), lower if runs else 0.0, -(rate or 0.0), busy is None),
    }


def recommend(
    session: Session,
    *,
    category: TaskCategory,
    risk: RiskLevel = RiskLevel.LOW,
    complexity: Complexity = "normal",
    parts: int = 1,
    open_questions: list[str] | None = None,
) -> dict[str, Any]:
    needed = required_level(risk, complexity)
    candidates = [
        _candidate(session, a, category, needed) for a in session.scalars(select(Agent).order_by(Agent.name))
    ]
    candidates.sort(key=lambda c: c["_rank"], reverse=True)
    eligible = [c for c in candidates if c["eligible"]]
    for c in candidates:
        del c["_rank"]

    def result(decision: str, reason: str, **extra: Any) -> dict[str, Any]:
        return {
            "decision": decision,
            "reason": reason,
            "required_level": needed.value,
            "candidates": candidates,
            **extra,
        }

    if open_questions:
        return result(
            "ask",
            "Vor der Verteilung fehlen Angaben – erst beim Benutzer nachfragen.",
            questions=open_questions,
        )
    if risk is RiskLevel.CRITICAL:
        return result(
            "self", "Kritisches Risiko: nicht delegieren; selbst bearbeiten und mit dem Benutzer abstimmen."
        )
    if not eligible:
        return result(
            "self",
            "Kein Agent ist für diese Kategorie und Anforderung nachweislich geeignet "
            "(siehe blockers) – selbst erledigen.",
        )
    review = eligible[0]["level"] != ReleaseLevel.AUTONOMOUS.value
    if parts >= 2:
        # Lokale Modelle teilen sich eine GPU: gemeinsam zählen sie als ein paralleler Platz.
        slots = len({c["agent_id"] for c in eligible if not c["local"]}) + any(c["local"] for c in eligible)
        return result(
            "decompose",
            f"{parts} unabhängige Teilaufgaben; {min(parts, slots)} davon können parallel laufen.",
            agents=[c["agent"] for c in eligible],
            parallel=min(parts, slots),
            review_required=review,
        )
    best = eligible[0]
    return result(
        "delegate",
        f"„{best['agent']}“ hat die höchste nachgewiesene Eignung (Stufe {best['level']}, "
        f"Benchmark {best['benchmark']}).",
        agent=best["agent"],
        review_required=review,
    )
