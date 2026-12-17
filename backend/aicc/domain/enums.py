"""Zentrale Aufzählungen des Domänenmodells.

Die Werte werden so in der Datenbank gespeichert. Änderungen an bestehenden Werten
erfordern eine Datenmigration.
"""

from __future__ import annotations

from enum import Enum


class StrEnum(str, Enum):
    """Kompatibel zu Python 3.10 (enum.StrEnum erst ab 3.11)."""

    def __str__(self) -> str:
        return str(self.value)


class AgentStatus(StrEnum):
    OFFLINE = "offline"
    CONNECTING = "connecting"
    READY = "ready"
    WAITING = "waiting"
    BUSY = "busy"
    REVIEWING = "reviewing"
    ERROR = "error"
    PAUSED = "paused"
    STOPPED = "stopped"


class AgentKind(StrEnum):
    LOCAL = "local"  # läuft auf dieser Maschine (z. B. Ollama-Modell)
    EXTERNAL = "external"  # Anbieter-Cloud (z. B. Claude, Codex)


class TaskStatus(StrEnum):
    NEW = "new"
    PLANNED = "planned"
    WAITING = "waiting"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    IN_REVIEW = "in_review"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskPriority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class TaskComplexity(StrEnum):
    """Eingestufte Aufgabenkomplexität (ADR 0031). NULL = nicht eingestuft, gilt als COMPLEX."""

    SIMPLE = "simple"
    NORMAL = "normal"
    COMPLEX = "complex"


class TaskCategory(StrEnum):
    """Kategorien für Leistungsbewertung und Delegation (kein globaler Score)."""

    PROGRAMMING = "programming"
    DEBUGGING = "debugging"
    RESEARCH = "research"
    DOCUMENTATION = "documentation"
    LOG_ANALYSIS = "log_analysis"
    ARCHITECTURE = "architecture"
    TESTING = "testing"
    AUTOMATION = "automation"
    OTHER = "other"


class ActorKind(StrEnum):
    USER = "user"
    ORCHESTRATOR = "orchestrator"
    AGENT = "agent"
    SYSTEM = "system"


class RecipientKind(StrEnum):
    AGENT = "agent"
    TEAM = "team"
    ORCHESTRATOR = "orchestrator"
    USER = "user"


class MessageType(StrEnum):
    INSTRUCTION = "instruction"
    QUESTION = "question"
    ANSWER = "answer"
    FINDING = "finding"
    RESULT = "result"
    HANDOVER = "handover"
    STATUS = "status"
    NOTE = "note"


class MessageStatus(StrEnum):
    STORED = "stored"  # gespeichert, (noch) keinem Empfänger zugestellt
    DELIVERED = "delivered"  # von einem Adapter nachweislich an den Empfänger übergeben
    READ = "read"
    FAILED = "failed"


class AssignmentRole(StrEnum):
    RESPONSIBLE = "responsible"
    CONTRIBUTOR = "contributor"
    REVIEWER = "reviewer"


class CheckKind(StrEnum):
    TEST = "test"
    BUILD = "build"
    LINT = "lint"
    TYPECHECK = "typecheck"
    VALIDATION = "validation"
    SECURITY = "security"
    REVIEW = "review"


class CheckStatus(StrEnum):
    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    ERROR = "error"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"  # Prozess endete mit Exitcode 0 – sagt nichts über die Qualität aus
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"  # Backend wurde während des Laufs beendet; Ergebnis unbekannt


ACTIVE_RUN_STATES = frozenset({RunStatus.QUEUED, RunStatus.RUNNING})


class FailureKind(StrEnum):
    """Art des Fehlschlags eines Laufs (ADR 0026); Zuordnung und Wiederholbarkeit: ADR 0028.

    Gespeichert als einfacher String; geprüft zentral in `Run.failure_kind` (models.py).
    Neue Werte nur hier ergänzen – keine Migration nötig.
    """

    SPAWN_FAILED = "spawn_failed"  # Programm konnte nicht gestartet werden
    EXIT_NONZERO = "exit_nonzero"
    TIMED_OUT = "timed_out"
    INTERRUPTED = "interrupted"
    INTERNAL_ERROR = "internal_error"
    CANCELLED = "cancelled"


class ObservedStatus(StrEnum):
    """Zustand einer beobachteten (nicht vom Command Center gesteuerten) Sitzung bzw. eines Agenten darin."""

    ACTIVE = "active"  # arbeitet gerade (Werkzeug läuft oder Antwort wird erzeugt)
    WAITING_USER = "waiting_user"  # wartet auf Freigabe/Eingabe
    IDLE = "idle"  # Antwort fertig, wartet auf nächste Eingabe
    ENDED = "ended"
    ERROR = "error"


class ObservedToolStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNKNOWN = "unknown"  # Ende nie gemeldet (z. B. Sitzung beendet)


class CaptureLevel(StrEnum):
    """Wie viel Inhalt von beobachteten Sitzungen gespeichert wird (je Konto einstellbar)."""

    FULL = "full"  # Abläufe + gekürzte, bereinigte Texte (Eingaben, Antworten, Befehle)
    METADATA = "metadata"  # nur Abläufe: Werkzeugnamen, Dateipfade, Zeiten, Status – keine Texte


class MeasurementQuality(StrEnum):
    """Herkunft eines Messwerts – Pflichtangabe für jeden Verbrauchswert."""

    MEASURED = "measured"  # exakt gemessen
    PROVIDER_REPORTED = "provider_reported"  # vom Anbieter gemeldet
    CALCULATED = "calculated"  # aus gemessenen/gemeldeten Werten berechnet
    ESTIMATED = "estimated"  # geschätzt
    UNAVAILABLE = "unavailable"  # nicht verfügbar


class ProjectStatus(StrEnum):
    ACTIVE = "active"  # normale Arbeit möglich
    ARCHIVED = "archived"  # keine neuen Aufgaben oder Läufe, ordnet keine Sitzungen zu (ADR 0029)


class WorktreeStatus(StrEnum):
    ACTIVE = "active"  # Arbeitsbereich existiert, Änderungen noch nicht übernommen
    MERGED = "merged"  # in den Projektstand übernommen (nach Freigabe)
    DISCARDED = "discarded"  # verworfen (nach Freigabe)


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"  # freigegeben und ausgeführt
    REJECTED = "rejected"
    FAILED = "failed"  # freigegeben, Ausführung aber gescheitert (Grund in result)


class ReleaseLevel(StrEnum):
    """Freigabestufe eines Agenten je Kategorie (docs/04-benchmark-konzept.md, Abschnitt 5)."""

    LOCKED = "locked"  # gesperrt – wird nicht delegiert
    ASSISTED = "assisted"  # assistierend – Ergebnis nur als Vorschlag
    REVIEW = "review"  # eigenständig mit Review
    AUTONOMOUS = "autonomous"  # eigenständig – nur durch den Benutzer


class LevelSource(StrEnum):
    DEFAULT = "default"  # Startwert laut Konzept
    BENCHMARK = "benchmark"  # aus Benchmark-Ergebnissen abgeleitet
    PERFORMANCE = "performance"  # Abstufung wegen gescheiterter echter Aufgaben
    USER = "user"  # vom Benutzer festgelegt


class BenchmarkStatus(StrEnum):
    PENDING = "pending"  # Lauf noch nicht beendet
    PASSED = "passed"
    FAILED = "failed"  # falsche Antwort oder Lauf gescheitert (zählt als Fehlschlag)


class ApprovalAction(StrEnum):
    WORKTREE_MERGE = "worktree.merge"
    WORKTREE_DISCARD = "worktree.discard"
