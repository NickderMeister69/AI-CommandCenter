"""Katalog bekannter Adaptertypen.

Implementiert sind der allgemeine CLI-Adapter, Claude Code (Print-Modus) und Ollama (lokale
Modelle). Die übrigen Einträge
dokumentieren, über welche Schnittstelle die Anbindung geplant ist; jede davon wird vor der
Implementierung auf der Zielmaschine verifiziert (siehe docs/02-machbarkeit.md). Agenten mit nicht
implementiertem Adapter können registriert werden, bleiben aber „offline“ mit Begründung.
"""

from __future__ import annotations

from aicc.adapters.base import AdapterConfigError, AdapterTypeInfo, DirectAdapter, ProcessAdapter
from aicc.adapters.claude_code import ClaudeCodeAdapter
from aicc.adapters.cli import CliAdapter
from aicc.adapters.ollama import OllamaAdapter

Adapter = ProcessAdapter | DirectAdapter

_CATALOG: dict[str, AdapterTypeInfo] = {
    info.type_name: info
    for info in [
        AdapterTypeInfo(
            "cli",
            CliAdapter.display_name,
            implemented=True,
            interface="Beliebiges Kommandozeilenprogramm; Aufgabe über stdin oder als Argument; "
            "Ausgabe = Ergebnis",
            note="Tokens/Kosten liefert ein beliebiges Programm nicht – sie bleiben „nicht verfügbar“. "
            "Benötigt die Berechtigung exec.shell.",
            capabilities=CliAdapter.capabilities,
            config_help='{"argv": ["programm", "arg"], "prompt_mode": "stdin|argument|none", '
            '"timeout_seconds": 1800}',
        ),
        AdapterTypeInfo(
            "claude_code",
            ClaudeCodeAdapter.display_name,
            implemented=True,
            interface="CLI im Print-Modus: claude -p … --output-format stream-json --verbose; "
            "Aufgabe über stdin",
            note="Werkzeuge nach Berechtigungen des Agenten (fs.read → Read/Glob/Grep, "
            "fs.write → Edit/Write, exec.shell → Bash, net.access → WebFetch/WebSearch), alles andere "
            "verweigert (dontAsk), keine MCP-Werkzeuge. Tokens laut Claude Code, Kosten als Schätzung von "
            "Claude Code (USD). Braucht ein Projekt (Arbeitsordner).",
            capabilities=ClaudeCodeAdapter.capabilities,
            config_help='{"model": "sonnet", "config_dir": null, "permission_mode": "dontAsk", '
            '"max_turns": 30, "max_budget_usd": 2.0, "append_system_prompt": "…", "timeout_seconds": 3600}',
        ),
        AdapterTypeInfo(
            "codex",
            "OpenAI Codex CLI",
            implemented=False,
            interface="CLI, nicht-interaktiver Modus (codex exec, JSON-Ausgabe)",
            note="Flags vor Implementierung gegen installierte Version prüfen.",
        ),
        AdapterTypeInfo(
            "opencode",
            "OpenCode",
            implemented=False,
            interface="CLI (opencode run) bzw. lokaler Server (opencode serve)",
            note="Flags vor Implementierung gegen installierte Version prüfen.",
        ),
        AdapterTypeInfo(
            "kiro_cli",
            "Kiro CLI",
            implemented=False,
            interface="CLI, nicht-interaktiver Chat-Modus",
            note="Installation und Flags auf der Zielmaschine noch nicht verifiziert.",
        ),
        AdapterTypeInfo(
            "ollama",
            OllamaAdapter.display_name,
            implemented=True,
            interface="Lokale HTTP-API von Ollama (/api/chat mit Streaming, /api/tags, /api/version)",
            note="Tokens laut Ollama (prompt_eval_count/eval_count). Keine API-Kosten (lokal; Strom nicht "
            "berücksichtigt). Läufe auf der Grafikkarte nacheinander. Kein Datei- oder Programmzugriff.",
            capabilities=OllamaAdapter.capabilities,
            config_help='{"model": "qwen2.5:7b", "system_prompt": "…", "temperature": 0.2, "num_ctx": 8192, '
            '"timeout_seconds": 900}',
        ),
        AdapterTypeInfo(
            "agentbus",
            "Vorhandener Agentbus",
            implemented=False,
            interface="Unbekannt – Implementierung muss zuerst analysiert werden",
            note="Quellcode/Konfiguration liegt noch nicht vor.",
        ),
    ]
}

_IMPLEMENTATIONS: dict[str, type[ProcessAdapter] | type[DirectAdapter]] = {
    CliAdapter.type_name: CliAdapter,
    ClaudeCodeAdapter.type_name: ClaudeCodeAdapter,
    OllamaAdapter.type_name: OllamaAdapter,
}


def catalog() -> list[AdapterTypeInfo]:
    return list(_CATALOG.values())


def get_type(type_name: str) -> AdapterTypeInfo | None:
    return _CATALOG.get(type_name)


def implementation(type_name: str) -> type[ProcessAdapter] | type[DirectAdapter] | None:
    return _IMPLEMENTATIONS.get(type_name)


def instantiate(type_name: str, config: dict[str, object]) -> Adapter:
    """Erzeugt den Adapter; wirft AdapterConfigError bei ungültiger Konfiguration oder LookupError."""
    impl = implementation(type_name)
    if impl is None:
        raise LookupError(f"Für „{type_name}“ ist kein Adapter implementiert.")
    return impl(dict(config))


__all__ = ["Adapter", "AdapterConfigError", "catalog", "get_type", "implementation", "instantiate"]
