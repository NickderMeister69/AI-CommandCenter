"""Orchestrator-Policy (ADR 0018): selbst erledigen, delegieren, zerlegen oder Rückfrage – nach festen Regeln.

Die Empfehlung beruht nur auf gemessenen Daten (Freigabestufe, Benchmark-Intervall, Korrekturquote,
Auslastung) und ist begründet. Sie entscheidet nichts selbst: Der Orchestrator (laufende Claude-Code-Sitzung)
folgt ihr oder weicht begründet ab. Gesperrte Kategorien bleiben unabhängig davon gesperrt (ensure_delegable).
"""

from __future__ import annotations

import statistics
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from aicc.adapters import registry
from aicc.domain.enums import ACTIVE_RUN_STATES, AgentStatus, ReleaseLevel, RiskLevel, TaskCategory
from aicc.models import Agent, RoutingDecision, Run, Task, UsageRecord
from aicc.services import benchmark

Complexity = Literal["simple", "normal", "complex"]

# Schwellen der Korrekturquote stehen in benchmark (gelten für Stufe und Empfehlung gleich).
MAX_CORRECTION_RATE = benchmark.MAX_CORRECTION_RATE
MIN_CORRECTION_SAMPLE = benchmark.MIN_CORRECTION_SAMPLE
# Kosten/Laufzeit entscheiden nur zwischen gleich geeigneten Agenten (Quality first, ADR 0021):
# gleiche Stufe und untere Wilson-Grenze höchstens so weit unter der des besten.
QUALITY_TOLERANCE = 0.05
_ORDER = [ReleaseLevel.LOCKED, ReleaseLevel.ASSISTED, ReleaseLevel.REVIEW, ReleaseLevel.AUTONOMOUS]
_UNAVAILABLE = {AgentStatus.PAUSED, AgentStatus.STOPPED}


def required_level(risk: RiskLevel, complexity: Complexity) -> ReleaseLevel:
    """Hohes Risiko oder komplexe Aufgaben nur an Agenten, die im Benchmark nachweislich bestehen."""
    if risk is RiskLevel.HIGH or complexity == "complex":
        return ReleaseLevel.REVIEW
    return ReleaseLevel.ASSISTED


def escalation_reasons(category: TaskCategory, risk: RiskLevel, complexity: Complexity) -> list[str]:
    """Gründe für Opus statt Sonnet (ADR 0030, MODEL_ROUTING §3). Leer = Sonnet genügt."""
    reasons = []
    if category is TaskCategory.ARCHITECTURE:
        reasons.append("Architekturentscheidung")
    if risk in (RiskLevel.HIGH, RiskLevel.CRITICAL):
        reasons.append(f"Risiko {risk.value} (auch Sicherheit, Datenbank mit Datenrisiko)")
    if complexity == "complex" and category is TaskCategory.DEBUGGING:
        reasons.append("komplexe Fehlersuche")
    return reasons


def _model_hint(decision: str, best_local: bool, reasons: list[str]) -> str:
    """Empfohlene Modellstufe: local nur, wenn an einen lokalen Agenten mit Freigabe delegiert wird."""
    if decision == "delegate" and best_local:
        return "local"
    return "opus" if reasons else "sonnet"


def _efficiency(session: Session, agent_id: str, category: TaskCategory) -> dict[str, Any]:
    """Gemessene Kosten je Aufgabe und mittlere Laufzeit (Median) der Läufe dieser Kategorie."""
    rows = session.execute(
        select(UsageRecord.task_id, UsageRecord.cost, UsageRecord.currency, UsageRecord.duration_ms)
        .join(Task, Task.id == UsageRecord.task_id)
        .where(UsageRecord.agent_id == agent_id, Task.category == category)
    ).all()
    per_task: dict[str, float] = {}
    currency = None
    for task_id, cost, cur, _ in rows:
        if cost is not None and task_id is not None:
            per_task[task_id] = per_task.get(task_id, 0.0) + cost
            currency = cur
    durations = [d for *_, d in rows if d is not None]
    return {
        "cost_per_task": round(statistics.fmean(per_task.values()), 4) if per_task else None,
        "currency": currency,
        "median_s": round(statistics.median(durations) / 1000, 1) if durations else None,
        "measured_runs": len(durations),
    }


def _cheaper_faster(c: dict[str, Any]) -> tuple[bool, float, float]:
    # shortcut: Kosten verschiedener Währungen (EUR lokal = 0, USD Claude Code) werden nur über den Betrag
    # verglichen; reicht, solange lokal immer 0 kostet – bei echten Kosten in zwei Währungen umrechnen.
    inf = float("inf")
    cost = c["cost_per_task"] if c["cost_per_task"] is not None else inf
    return c["busy"], cost, c["median_s"] if c["median_s"] is not None else inf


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
        **_efficiency(session, agent.id, category),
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
    if eligible:
        # Unter gleich geeigneten Agenten gewinnt der freie, günstigere, schnellere.
        top_level, top_lower = eligible[0]["_rank"][0], eligible[0]["_rank"][1]
        equal = [
            c
            for c in eligible
            if c["_rank"][0] == top_level and c["_rank"][1] >= top_lower - QUALITY_TOLERANCE
        ]
        equal.sort(key=_cheaper_faster)
        eligible = equal + [c for c in eligible if c not in equal]
    for c in candidates:
        del c["_rank"]
    reasons = escalation_reasons(category, risk, complexity)

    def result(decision: str, reason: str, **extra: Any) -> dict[str, Any]:
        return {
            "decision": decision,
            "reason": reason,
            "required_level": needed.value,
            "model_hint": _model_hint(decision, bool(eligible) and eligible[0]["local"], reasons),
            "escalation_reasons": reasons,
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
    effort = ""
    if best["median_s"] is not None:
        effort = f"; typisch {best['median_s']} s"
    if best["cost_per_task"] is not None:
        effort += f", {best['cost_per_task']} {best['currency'] or ''} je Aufgabe".rstrip()
    return result(
        "delegate",
        f"„{best['agent']}“ hat die höchste nachgewiesene Eignung (Stufe {best['level']}, "
        f"Benchmark {best['benchmark']}){effort}.",
        agent=best["agent"],
        review_required=review,
    )


def record(
    db: Session,
    result: dict[str, Any],
    *,
    category: TaskCategory,
    risk: RiskLevel,
    complexity: str,
    parts: int,
    open_questions: int,
) -> dict[str, Any]:
    """Speichert eine Empfehlung (ADR 0030); die Sitzung ordnet später die Hook-Meldung zu."""
    row = RoutingDecision(
        category=category.value,
        risk_level=risk.value,
        complexity=complexity,
        parts=parts,
        open_questions=open_questions,
        decision=result["decision"],
        reason=result["reason"],
        required_level=result["required_level"],
        model_hint=result["model_hint"],
        escalation_reasons=result["escalation_reasons"],
        agent=result.get("agent"),
    )
    db.add(row)
    db.commit()
    return {**result, "routing_id": row.id}


def decisions(db: Session, *, session_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    """Gespeicherte Empfehlungen, neueste zuerst."""
    query = select(RoutingDecision).order_by(RoutingDecision.created_at.desc()).limit(limit)
    if session_id is not None:
        query = query.where(RoutingDecision.session_id == session_id)
    return [
        {c.name: getattr(row, c.name) for c in RoutingDecision.__table__.columns} for row in db.scalars(query)
    ]
