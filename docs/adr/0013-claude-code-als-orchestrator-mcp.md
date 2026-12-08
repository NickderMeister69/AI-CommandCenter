# ADR 0013 – Claude Code steuert Agenten über einen MCP-Server des Command Centers

**Status:** angenommen, 08.12.2026
**Konkretisiert:** ADR 0007 (Agentenkommunikation über den Orchestrator, „später MCP“)

## Kontext
Der Benutzer will, dass Claude Code selbst Agenten – vor allem lokale Modelle – anlegt, ihnen Aufgaben gibt,
Ergebnisse liest und prüft, ohne dass er etwas zwischen Fenstern kopiert. Alles soll im Command Center sichtbar sein,
auch im Agentennetz. Das Projekt ist rein privat und läuft auf dem Heim-PC (O-1, O-2 geklärt). Ein eigener
MCP-Server ist damit zulässig.

## Geprüfte Grundlage
- Claude Code (https://code.claude.com/docs/en/mcp):
  - Lokale stdio-Server werden mit `claude mcp add [options] <name> -- <command> [args...]` eingetragen.
  - Optionen: `--transport stdio`, `--scope user` (für alle Projekte, gespeichert im Konfigurationsordner des
    Kontos), `--env`.
  - Entfernen: `claude mcp remove <name> --scope <scope>`.
  - Werkzeuge heißen `mcp__<server>__<werkzeug>`.
  - Startzeit begrenzt `MCP_TIMEOUT`, Werkzeugaufrufe begrenzt `MCP_TOOL_TIMEOUT`.
- MCP Python SDK 2.3 (`mcp`): `MCPServer`, `@server.tool(...)`, `server.run("stdio")`. Fehler meldet ein Werkzeug
  mit `ToolError`.
- Hooks (ADR 0010) melden `PostToolUse` auch für MCP-Werkzeuge, mit `tool_name`, `tool_input` und `tool_response`.

## Entscheidung
1. **MCP-Server `aicc` (stdio)**, gestartet von Claude Code mit
   `uv run --directory <backend> --frozen python -m aicc mcp`.
   - stdout gehört dem Protokoll, Protokollausgaben gehen nach stderr.
   - Der Server hält keinen eigenen Zustand. Er übersetzt Werkzeugaufrufe in HTTP-Anfragen an das laufende Backend.
2. **Werkzeuge:**
   - `status`, `list_local_models`, `create_local_agent`
   - `delegate_task`: wartet höchstens `wait_seconds` (0–600 s) und gibt sonst einen Hinweis auf `get_task` zurück
   - `get_task`, `send_message`, `start_run`, `review_task`
   Antworten sind knapp: Ergebnis höchstens 6000 Zeichen, die letzten 10 Nachrichten. Kein kompletter Verlauf
   (Projektanweisung Abschnitt 14).
3. **Eigener Zugang `/api/orchestrator/*`** mit Header `X-AICC-Orchestrator-Token`. Das Token ist das lokale
   Hook-Token aus der Token-Datei. Der Vergleich ist zeitkonstant (`hmac.compare_digest`), ohne Token gibt es 401.
   Alle Aktionen laufen mit Akteur „orchestrator“ (ID `claude-code`) durch das Ereignisprotokoll.
4. **Grenzen für Claude Code:**
   - Es kann nur lokale Modelle (Ollama) als Agenten anlegen, immer ohne Berechtigungen. Agenten mit Shell- oder
     Dateirechten legt weiterhin nur der Benutzer an.
   - Delegieren darf es an jeden vorhandenen Agenten. Läufe prüfen weiterhin Berechtigung und Projekt.
   - `review_task` legt die Pflichtprüfung „Review (Claude Code)“ an bzw. meldet sie.
     - Angenommen: Abschluss nur über das Qualitätsgate. Offene Pflichtprüfungen bleiben Hindernisse und werden als
       `gate_reasons` zurückgegeben.
     - Abgelehnt: zurück in Bearbeitung.
   - Das Gate wird nicht umgangen (ADR 0005).
5. **Einrichtung:** Die Kontoeinrichtung (Oberfläche, `aicc hooks install`, `install-claude-hooks.ps1`) trägt den
   Server mit `claude mcp add --scope user --transport stdio aicc -- …` ein. Bei weiteren Konten setzt sie dazu
   `CLAUDE_CONFIG_DIR`. Ein vorhandener Eintrag wird vorher entfernt. Scheitert nur dieser Schritt, bleiben Hooks und
   Telemetrie eingerichtet und der Grund wird genannt. Abschalten: `-NoMcp` / `--no-mcp` / `mcp_on=false`.
6. **Sichtbarkeit (Delegationslinien):** Meldet ein Hook `PostToolUse` für ein eigenes Werkzeug
   (`^mcp__aicc__(delegate_task|get_task|send_message|start_run|review_task)$`), liest das Backend nur die
   Aufgaben-ID. Sie kommt aus `tool_input.task_id` oder dem Feld `task_id` der Antwort.
   - Gespeichert wird nur, wenn die Aufgabe im Command Center existiert. Ziel ist die Tabelle `observed_delegations`
     (Sitzung, Agent bzw. Subagent, Aufgabe).
   - Die Werkzeugantwort selbst wird nicht gespeichert (Datensparsamkeit, ADR 0010).
   - Das Agentennetz zeichnet daraus gestrichelte Linien von der Sitzung bzw. dem Worker zum Agenten. Sie fließen,
     solange der Agent an der Aufgabe arbeitet.

## Alternativen
- **Claude Code ruft die REST-API per Bash/curl auf:** Das bräuchte Shell-Freigaben und eine eigene Token-Handhabung
  im Prompt, und die Werkzeuge wären nicht beschrieben. Verworfen.
- **Agentbus zuerst:** Der Ort des Agentbus ist noch offen (O-3). MCP ist der dokumentierte Weg in Claude Code. Der
  Agentbus kann später als weiterer Adapter angebunden werden.
- **MCP über HTTP-Transport im Backend:** Das wäre möglich, aber stdio braucht keinen offenen Port und keine weitere
  Authentifizierung gegenüber Claude Code. Verworfen für jetzt.

## Konsequenzen
- Claude Code kann lokale Modelle als Recherche-, Doku- oder Log-Analyse-Helfer einsetzen. Jede Delegation ist mit
  Begründung, Lauf, Tokens, Review und Gate nachvollziehbar.
- **Annahme:** Ein Aufruf von `delegate_task` mit langer Wartezeit kann an `MCP_TOOL_TIMEOUT` stoßen. Der Standardwert
  ist hier nicht geprüft. Dann hilft ein kleineres `wait_seconds` und anschließend `get_task`.
- Mit echtem Claude Code ist der MCP-Server noch nicht abgenommen. Getestet ist er über dieselbe App mit dem
  TestClient (alle Werkzeuge, Fehlerfälle, Hook-Auswertung).
