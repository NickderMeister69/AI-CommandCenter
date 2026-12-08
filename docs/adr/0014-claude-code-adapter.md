# ADR 0014 – Claude Code als ausführender Agent (Print-Modus mit Ereignisstrom)

**Status:** angenommen, 08.12.2026
**Ergänzt:** ADR 0009 (Ausführungsschicht), ADR 0011 (Konten), ADR 0013 (Claude Code als Orchestrator)

## Kontext
Bisher konnte Claude Code das Command Center steuern (ADR 0013), aber das Command Center konnte Claude Code nicht
selbst als Agenten einsetzen. Laut Projektanweisung (Phase 2b) soll Claude Code der erste anbieterspezifische Adapter
sein: echte Live-Aktivität, Verbrauch, Abbruch, Rechte nach Berechtigungsmodell.

## Geprüfte Grundlage (offizielle Dokumentation, 08.12.2026)
- https://code.claude.com/docs/en/headless:
  - `claude -p` liest die Standardeingabe; Exitcode 0 bei Erfolg.
  - `--output-format stream-json` liefert JSON-Zeilen. Das Ergebnis steht im Ereignis `type: "result"`.
  - `--allowedTools` gibt Werkzeuge ohne Rückfrage frei; `--permission-mode dontAsk` verweigert alles andere.
- https://code.claude.com/docs/en/cli-reference:
  - `--tools` (verfügbare eingebaute Werkzeuge; `""` = keine)
  - `--disallowedTools` (`mcp__*` entfernt alle MCP-Werkzeuge)
  - `--model`, `--max-turns`, `--max-budget-usd`, `--append-system-prompt`, `--verbose`, `--version`
  - `--permission-mode` mit den Werten `default`, `acceptEdits`, `plan`, `auto`, `dontAsk`, `bypassPermissions`
- https://code.claude.com/docs/en/agent-sdk/typescript:
  - `SDKSystemMessage` (init): `model`, `tools`, `claude_code_version`, `permissionMode`
  - `SDKAssistantMessage`: `message`, `parent_tool_use_id`
  - `SDKResultMessage`: `subtype` (`success` oder `error_*`), `is_error`, `result`, `total_cost_usd`,
    `usage`, `num_turns`, `permission_denials`, `errors`
- Die Kosten sind laut Doku eine clientseitige Schätzung, nicht die Abrechnung.

## Entscheidung
1. **`ClaudeCodeAdapter` (ProcessAdapter).** Aufruf:
   `claude -p "<feste Anweisung>" --output-format stream-json --verbose --permission-mode <modus>
   --tools <liste> --disallowedTools mcp__* [--allowedTools <liste>] [--model …] [--max-turns …]
   [--max-budget-usd …] [--append-system-prompt …]`.
   Die Aufgabe (Titel, Beschreibung, Nachrichten) kommt über die Standardeingabe. Das umgeht die
   Längengrenze der Windows-Befehlszeile.
2. **Rechte → Werkzeuge:**
   - `fs.read` → Read, Glob, Grep
   - `fs.write` → Edit, Write, NotebookEdit
   - `fs.create` → Write
   - `exec.shell` → Bash
   - `net.access` → WebFetch, WebSearch

   Nur diese Werkzeuge gibt es überhaupt, alles andere verweigert `dontAsk`. MCP-Werkzeuge sind immer entfernt:
   kein Zugriff auf Konnektoren, keine Rück-Delegation an das Command Center. Erlaubte Modi sind `dontAsk`
   (Standard), `acceptEdits`, `plan` und `default`. `bypassPermissions` und `auto` sind ausgeschlossen.
   Eine zusätzliche Berechtigung braucht der Adapter nicht (`required_permission = None`), wohl aber ein Projekt
   als Arbeitsordner.
3. **Konto:** `config_dir` setzt `CLAUDE_CONFIG_DIR` für den Prozess (wie die Kontoprofile in ADR 0011). Ohne Angabe
   gilt das aktuelle Standardkonto.
4. **Ereignisstrom → lesbares Protokoll (`OutputParser`):** Neue optionale Schnittstelle der Prozessadapter.
   - Gespeichert und live gezeigt werden nur übersetzte Zeilen:
     - Start mit Version, Modell und Werkzeugen
     - Text des Agenten
     - `→ Werkzeug Ziel`, bei Subagenten eingerückt
     - abgelehnte oder fehlgeschlagene Werkzeuge
     - API-Wiederholungen
     - Abschlusszeile mit Schritten, Tokens und Kosten
     - verweigerte Werkzeuge
   - Werkzeugausgaben und rohe JSON-Ereignisse werden nicht gespeichert.
   - Ergebnis der Aufgabe ist das Feld `result`.
   - Fehlt das `result`-Ereignis oder meldet es `is_error`, gilt der Lauf als fehlgeschlagen.
5. **Verbrauch:**
   - Input-Tokens = `input_tokens` + `cache_read_input_tokens` + `cache_creation_input_tokens`, Output-Tokens =
     `output_tokens`. Beide haben die Herkunft „berechnet“ (aus den gemeldeten Teilwerten).
   - Kosten = `total_cost_usd`, Herkunft „geschätzt“, Währung USD.
   - Euro- und Dollar-Beträge werden nicht addiert.
   - Auch ein fehlgeschlagener Lauf meldet seinen Verbrauch.
6. **Verbindung prüfen:** `claude --version` und `claude auth status` im Konto des Agenten. Nicht angemeldet →
   Fehler mit Hinweis.

## Alternativen
- **Agent SDK (Python):** Wäre möglich, bräuchte aber eine weitere Abhängigkeit, und die Ausführung liefe im Backend
  statt als eigener Prozess mit sauberem Abbruch. Die CLI ist auf dem Heim-PC ohnehin installiert.
- **`--permission-mode bypassPermissions`:** Widerspricht dem Berechtigungsmodell (Projektanweisung §15). Verworfen.
- **`--bare`:** Würde Hooks, CLAUDE.md und Abo-Anmeldung überspringen und braucht laut Doku einen API-Schlüssel.
  Verworfen, weil der Benutzer mit seinem Abo arbeitet und die Hooks die Live-Beobachtung liefern.

## Konsequenzen
- Claude Code läuft als Agent mit nachvollziehbaren Rechten, Live-Protokoll, Tokens, geschätzten Kosten, Abbruch
  und Qualitätsgate.
- Die Hooks des Kontos laufen mit. Ein Lauf erscheint daher zusätzlich als beobachtete Sitzung unter „Claude Code“.
- **Annahmen, noch nicht mit echtem Claude Code geprüft:**
  - Claude Code akzeptiert Glob und Grep in `--tools` auch unter Windows. Laut Doku fehlen sie unter Linux/macOS im
    Standardsatz.
  - Die Übergabe eines leeren `--tools ""` funktioniert über einen `.cmd`-Starter.
- Getestet wird mit `tests/fake_claude.py`. Es ist ein gekennzeichneter Test-Prozess, der nur das dokumentierte
  Ausgabeformat nachbildet.

## Nachtrag (2026-12-08): Konto folgt dem Benutzer
- Neuer Konfigurationsschlüssel `follow_account` (true/false). Ist er gesetzt, nimmt das Command Center vor jedem
  Lauf und jeder Verbindungsprüfung das Konto der **zuletzt aktiven beobachteten Claude-Code-Sitzung** (Hooks,
  `account_label`) und setzt `config_dir` auf dessen Konfigurationsordner (`services.agents.effective_config`).
  Arbeitet der Benutzer mit „Team“, läuft der Agent mit „Team“, bei „Pro“ mit „Pro“.
- Ohne beobachtete Sitzung oder ohne passendes Kontoprofil gilt die gespeicherte Konfiguration.
- Grenze: Für das Profil im Standardordner wird `config_dir` entfernt; dann gilt das `CLAUDE_CONFIG_DIR` des
  Backend-Prozesses (normalerweise keines = Standardordner).
- Gemeinsame Einstellungen der Konten (Skills, Plugins, Subagenten, Notizen) werden außerhalb des Command Centers
  über Verzeichnis-Junctions geteilt; siehe `docs/06-zuhause-erledigen.md`.
