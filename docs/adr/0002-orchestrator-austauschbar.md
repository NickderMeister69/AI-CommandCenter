# ADR 0002 – Orchestrator als austauschbares Modul, einheitliches Adaptermodell

**Status:** angenommen · 08.12.2026

## Kontext
Claude Code soll anfangs steuern, später muss ein anderer Orchestrator möglich sein. Agenten haben sehr unterschiedliche
Schnittstellen (CLI, HTTP, MCP).

## Entscheidung
- Der Kern (Aufgaben, Nachrichten, Ereignisse, Gate) kennt keinen Anbieter.
- Agenten werden ausschließlich über `AgentAdapter` angebunden; jeder Adapter deklariert seine Fähigkeiten.
- Der Orchestrator ist ein Modul, das über die Service-Schicht arbeitet wie jeder andere Akteur (`actor_kind=orchestrator`).
  Er wird per Konfiguration gewählt. Ein LLM-Agent (z. B. Claude Code) kann die Planungsrolle übernehmen, die
  **Regeln** (Freigabestufen, Gate, Berechtigungen) bleiben deterministischer Code.
- Adaptertypen stehen in einem Katalog; nicht implementierte Typen sind sichtbar, aber als solche markiert.

## Konsequenzen
- Wechsel des Orchestrators betrifft kein Datenmodell.
- Ein LLM kann Qualitätsregeln nicht „wegargumentieren“, weil sie nicht im Prompt, sondern im Code liegen.
