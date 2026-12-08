"""Allgemeiner CLI-Adapter: macht jedes Kommandozeilenprogramm zum Agenten.

Konfiguration (Agent → config):

    {
      "argv": ["programm", "--flag"],     # Pflicht; Programm muss im PATH liegen oder absolut angegeben sein
      "prompt_mode": "stdin",             # "stdin" | "argument" | "none"
      "timeout_seconds": 1800             # optional, 10 … 86400
    }

Bei `prompt_mode = "argument"` wird die Aufgabenbeschreibung als letztes Argument angehängt.
Ergebnis ist die tatsächliche Ausgabe des Programms. Tokens und Kosten liefert ein beliebiges
Programm nicht – sie werden als „nicht verfügbar“ geführt. Die Laufzeit misst der Runner.

Anbieterspezifische Adapter (z. B. Claude Code mit strukturiertem Ereignisstrom und
Verbrauchsangaben) bauen auf derselben Ausführung auf und werten zusätzlich die Ausgabe aus.
"""

from __future__ import annotations

from typing import Any

from aicc.adapters.base import (
    AdapterCapabilities,
    AdapterConfigError,
    HealthResult,
    ProcessAdapter,
    ProcessPlan,
    RunRequest,
)
from aicc.runner.process import resolve_executable

PROMPT_MODES = ("stdin", "argument", "none")


class CliAdapter(ProcessAdapter):
    type_name = "cli"
    display_name = "Allgemeines CLI-Programm"
    capabilities = AdapterCapabilities(
        can_health_check=True,
        can_start_task=True,
        can_stream_output=True,
        can_cancel=True,
        supports_working_directory=True,
    )

    @classmethod
    def validate_config(cls, config: dict[str, Any]) -> None:
        argv = config.get("argv")
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv):
            raise AdapterConfigError(
                "config.argv muss eine nicht leere Liste von Zeichenketten sein, "
                'z. B. ["python", "agent.py"].'
            )
        mode = config.get("prompt_mode", "stdin")
        if mode not in PROMPT_MODES:
            raise AdapterConfigError(f"config.prompt_mode muss eines von {', '.join(PROMPT_MODES)} sein.")
        timeout = config.get("timeout_seconds", 1800)
        if not isinstance(timeout, int) or isinstance(timeout, bool) or not 10 <= timeout <= 86_400:
            raise AdapterConfigError(
                "config.timeout_seconds muss eine ganze Zahl zwischen 10 und 86400 sein."
            )
        unknown = set(config) - {"argv", "prompt_mode", "timeout_seconds"}
        if unknown:
            raise AdapterConfigError(f"Unbekannte Konfigurationsschlüssel: {', '.join(sorted(unknown))}")

    def health(self) -> HealthResult:
        program = self.config["argv"][0]
        path = resolve_executable(program)
        if path is None:
            return HealthResult(False, f"Programm „{program}“ wurde nicht gefunden (PATH prüfen).")
        # Bewusst kein Probeaufruf (z. B. --version): Ein beliebiges Programm könnte das ignorieren
        # und echte Arbeit beginnen. Geprüft wird nur, ob es existiert.
        return HealthResult(True, f"Programm gefunden: {path}")

    def plan(self, request: RunRequest) -> ProcessPlan:
        argv = list(self.config["argv"])
        mode = self.config.get("prompt_mode", "stdin")
        prompt = request.as_prompt()
        stdin: str | None = None
        if mode == "stdin":
            stdin = prompt
        elif mode == "argument":
            argv.append(prompt)
        return ProcessPlan(
            argv=argv, stdin=stdin, timeout_seconds=int(self.config.get("timeout_seconds", 1800))
        )
