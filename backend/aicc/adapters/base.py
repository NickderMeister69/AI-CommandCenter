"""Einheitliches Adaptermodell für Agenten.

Jeder Agent (Claude Code, Codex, OpenCode, Kiro, Ollama, Agentbus …) wird über einen Adapter
angebunden. Der Orchestrator und der Runner kennen nur diese Schnittstelle – nie einen konkreten
Anbieter. Ein Adapter erklärt ausdrücklich, was er leisten kann (`AdapterCapabilities`); alles,
was er nicht deklariert, zeigt die Oberfläche als „nicht verfügbar“ an.

Zwei Arten von Adaptern:
- `ProcessAdapter` (CLI-Agenten): beschreibt, *welcher* Prozess mit *welcher* Eingabe gestartet wird;
  Starten, Überwachen, Abbrechen und Protokollieren übernimmt der Runner (`aicc/runner`).
- `DirectAdapter` (z. B. Ollama über die lokale HTTP-API): führt einen Lauf selbst aus, meldet die
  Ausgabe zeilenweise an den Runner, beachtet Abbruch und Zeitlimit und liefert Verbrauchsdaten mit.
Protokoll, Ereignisse, Ergebnis und Statuswechsel sind für beide Arten identisch.

Grundsätze:
- Nur offiziell unterstützte Schnittstellen (CLI-Flags, lokale HTTP-APIs, MCP).
- Keine Nutzung oder Manipulation interner Anmeldesitzungen.
- Keine erfundenen Ergebnisse oder Verbrauchswerte: Was der Agent nicht liefert, ist „nicht verfügbar“.
"""

from __future__ import annotations

import abc
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from aicc.domain.enums import MeasurementQuality


class AdapterConfigError(ValueError):
    """Ungültige Agentenkonfiguration für diesen Adapter."""


@dataclass(frozen=True)
class AdapterCapabilities:
    can_health_check: bool = False
    can_start_task: bool = False
    can_stream_events: bool = False  # liefert strukturierte Live-Aktivität (z. B. Tool-Aufrufe)
    can_stream_output: bool = False  # liefert rohe Ausgabezeilen
    can_cancel: bool = False
    can_receive_messages: bool = False  # Nachrichten während eines Laufs zustellbar
    reports_tokens: bool = False
    reports_cost: bool = False
    supports_working_directory: bool = False


@dataclass(frozen=True)
class HealthResult:
    reachable: bool
    detail: str
    version: str | None = None


@dataclass(frozen=True)
class Measured:
    """Ein Messwert mit Pflichtangabe seiner Herkunft."""

    value: float | int | None
    quality: MeasurementQuality

    def __post_init__(self) -> None:
        if (self.value is None) != (self.quality is MeasurementQuality.UNAVAILABLE):
            raise ValueError("Wert und Herkunft passen nicht zusammen (None ⇔ unavailable).")

    @classmethod
    def unavailable(cls) -> Measured:
        return cls(None, MeasurementQuality.UNAVAILABLE)


@dataclass(frozen=True)
class RunRequest:
    """Was ein Agent für einen Lauf erhält – nur der nötige Kontext, kein kompletter Verlauf."""

    task_id: str
    title: str
    description: str
    category: str
    working_directory: str
    messages: list[str] = field(default_factory=list)  # an den Agenten/das Team gerichtete Nachrichten
    permissions: tuple[str, ...] = ()  # Berechtigungen des Agenten (z. B. für Werkzeugfreigaben)
    # Zustellnachweis (ADR 0004): ruft der Adapter auf, sobald der Agent nachweislich auf den Kontext
    # geantwortet hat (erstes fachliches Ausgabeereignis). Zeilen/Rauschen/Fehlerausgaben zählen nicht.
    on_delivered: Callable[[], None] | None = field(default=None, compare=False, repr=False)

    def as_prompt(self) -> str:
        parts = [f"# Aufgabe: {self.title}", "", f"Kategorie: {self.category}", ""]
        if self.description.strip():
            parts += [self.description.strip(), ""]
        if self.messages:
            parts += ["## Nachrichten zu dieser Aufgabe", *[f"- {m}" for m in self.messages], ""]
        return "\n".join(parts)


@dataclass(frozen=True)
class ProcessPlan:
    """Vom Adapter festgelegter Prozess – ausgeführt vom Runner."""

    argv: list[str]
    stdin: str | None
    timeout_seconds: int
    env: dict[str, str] | None = None  # zusätzliche Umgebungsvariablen (z. B. CLAUDE_CONFIG_DIR)


class OutputParser(abc.ABC):
    """Übersetzt die Rohausgabe eines Agentenprozesses (z. B. JSON-Ereignisse) in lesbare Zeilen.

    Gespeichert und live angezeigt werden nur die Zeilen, die `feed` zurückgibt. `finish` ergänzt das
    Prozessergebnis um das, was nur der Agent kennt: eigentliche Antwort, Fehler, Verbrauch.
    """

    # Wird True, sobald der Agent nachweislich fachlich geantwortet hat (Zustellnachweis, ADR 0004).
    delivered: bool = False

    @abc.abstractmethod
    def feed(self, raw: str) -> list[str]: ...

    @abc.abstractmethod
    def finish(self, outcome: Any) -> None:
        """Passt das Prozessergebnis (`ProcessOutcome`) an: tail, error, usage."""


@dataclass(frozen=True)
class UsageReport:
    model: str | None
    input_tokens: Measured
    output_tokens: Measured
    cost: Measured
    currency: str | None


class ProcessAdapter(abc.ABC):
    """Basisklasse für CLI-Agenten."""

    type_name: str
    display_name: str
    capabilities: AdapterCapabilities
    # Berechtigung, die ein Agent dieses Typs für Läufe braucht (CLI: Programme ausführen)
    required_permission: str | None = "exec.shell"
    # Läuft auf der lokalen Grafikkarte → eigene Warteschlange (Hardwaregrenzen, Projektanweisung §18)
    uses_local_gpu: bool = False

    def __init__(self, config: dict[str, Any]) -> None:
        self.validate_config(config)
        self.config = config

    @classmethod
    @abc.abstractmethod
    def validate_config(cls, config: dict[str, Any]) -> None:
        """Wirft AdapterConfigError mit verständlicher Meldung."""

    @abc.abstractmethod
    def health(self) -> HealthResult: ...

    @abc.abstractmethod
    def plan(self, request: RunRequest) -> ProcessPlan: ...

    def output_parser(self) -> OutputParser | None:
        """Standard: Ausgabe zeilenweise unverändert übernehmen."""
        return None

    def usage(self, output_tail: str) -> UsageReport:
        """Standard: Der Prozess liefert keine Verbrauchsdaten."""
        return UsageReport(
            model=None,
            input_tokens=Measured.unavailable(),
            output_tokens=Measured.unavailable(),
            cost=Measured.unavailable(),
            currency=None,
        )


@dataclass
class DirectOutcome:
    """Ergebnis eines direkt ausgeführten Laufs (Gegenstück zum Prozessergebnis)."""

    ok: bool
    text: str  # vollständige Antwort des Agenten
    duration_ms: int
    cancelled: bool = False
    timed_out: bool = False
    error: str | None = None
    started: bool = True  # Verbindung zum Agenten kam zustande
    usage: UsageReport | None = None


class DirectAdapter(abc.ABC):
    """Basisklasse für Agenten, die nicht als Prozess, sondern über eine Schnittstelle laufen."""

    type_name: str
    display_name: str
    capabilities: AdapterCapabilities
    required_permission: str | None = None
    uses_local_gpu: bool = False

    def __init__(self, config: dict[str, Any]) -> None:
        self.validate_config(config)
        self.config = config

    @classmethod
    @abc.abstractmethod
    def validate_config(cls, config: dict[str, Any]) -> None: ...

    @abc.abstractmethod
    def health(self) -> HealthResult: ...

    @abc.abstractmethod
    def describe(self) -> list[str]:
        """Anzeige „womit läuft das“ (statt Befehlszeile), z. B. Endpunkt und Modell."""

    @abc.abstractmethod
    def execute(
        self,
        request: RunRequest,
        *,
        on_line: Callable[[str], None],
        cancel: threading.Event,
    ) -> DirectOutcome: ...


@dataclass(frozen=True)
class AdapterTypeInfo:
    """Katalogeintrag. `implemented=False` heißt: bekannt und geplant, aber nicht nutzbar."""

    type_name: str
    display_name: str
    implemented: bool
    interface: str  # tatsächlich vorgesehene, offiziell dokumentierte Schnittstelle
    note: str
    capabilities: AdapterCapabilities = field(default_factory=AdapterCapabilities)
    config_help: str = ""
