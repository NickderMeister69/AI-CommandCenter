# ADR 0010 – Live-Beobachtung normal gestarteter Claude-Code-Sitzungen

**Status:** angenommen · 08.12.2026

## Kontext
Claude Code wird auch außerhalb des Command Centers genutzt (Terminal, IDE), teils mit zwei Konten. Das Command
Center soll diese Sitzungen live zeigen: wer arbeitet, welche Subagenten laufen, welche Werkzeuge gerade genutzt
werden, ob eine Freigabe aussteht.

## Geprüfte Grundlage (offizielle Dokumentation, https://code.claude.com/docs/en/hooks, 08.12.2026)
- Hook-Ereignisse u. a. `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `PostToolUseFailure`,
  `PermissionRequest`, `Notification`, `SubagentStart`, `SubagentStop`, `Stop`, `StopFailure`, `SessionEnd`.
- Werkzeugereignisse innerhalb eines Subagenten tragen `agent_id` und `agent_type` → eindeutige Zuordnung.
- Handlertyp `http`: POST des Hook-JSON; Header mit Umgebungsvariablen nur über `allowedEnvVars`.
- Nicht-2xx, Verbindungsfehler und Zeitüberschreitung sind nicht blockierend → Claude Code arbeitet weiter,
  wenn das Command Center nicht läuft.
- `~/.claude/settings.json` gilt für alle Projekte des Benutzers; Änderungen werden automatisch übernommen.

## Entscheidung
1. **HTTP-Hooks** direkt auf `POST /api/observe/claude-code` (kein Zusatzprozess je Ereignis). Zeitlimit 3 s.
   Antwort immer `204` ohne Inhalt, damit nichts in den Kontext von Claude gelangt.
2. **Authentifizierung** über ein zufälliges Token (`data/hook_token`), das als Umgebungsvariable
   `AICC_HOOK_TOKEN` eingesetzt wird – es steht nicht in `settings.json`.
3. **Zwei Konten:** Claude Code meldet nicht, welches Konto angemeldet ist. Die Kontobezeichnung kommt aus der
   Hook-Installation (Header `X-AICC-Account`), je Konfigurationsordner einmal installiert.
4. **Datensparsamkeit (Erfassungsstufe je Konto):**
   - `metadata` (Standard): Werkzeugnamen, Dateipfade, Agenten, Status, Zeiten. Bei Bash nur der Programmname.
   - `full`: zusätzlich gekürzte (≤ 500 Zeichen), auf Secrets bereinigte Eingaben, Antworten, Befehle, Fehlertexte.
   - Nie gespeichert: Werkzeugausgaben (`tool_response`), Dateiinhalte, vollständige Prompts von Subagenten.
   - Für ein Firmenkonto wird `metadata` empfohlen.
5. **Beobachtet ≠ gesteuert:** Eigene Tabellen (`observed_*`), getrennt von Agenten/Aufgaben/Läufen des Command
   Centers. Keine Beeinflussung der Sitzung (keine Blockierung, keine Kontext-Injektion).
6. **Ehrlichkeit:** Tokens/Kosten liefern Hooks nicht → „nicht verfügbar“. Dauer aus `duration_ms` ist „vom
   Anbieter gemeldet“. Werkzeuge ohne gemeldetes Ende werden bei Sitzungsende „Ende nicht gemeldet“, nicht „ok“.
   Sitzungen ohne Lebenszeichen seit 12 h werden nach Neustart nicht mehr als „arbeitet“ angezeigt.
7. **Aufbewahrung:** beobachtete Sitzungen älter als 30 Tage (`AICC_OBSERVE_RETENTION_DAYS`) werden beim Start
   gelöscht. Die Tagessummen des Verbrauchs bleiben erhalten (ADR 0023).
8. **Installation** per `python -m aicc hooks install|uninstall|status` (Wrapper
   `scripts/install-claude-hooks.ps1`): Sicherungskopie, nur eigene Einträge ändern, ungültiges JSON nie
   überschreiben, UTF-8 ohne BOM, atomar.

## Nicht möglich
Die Claude-App (Web/Desktop/Mobil) bietet keine vergleichbare offizielle Schnittstelle. Sie wird nicht beobachtet;
interne Sitzungsdaten werden nicht ausgelesen.

## Offen
- Verbrauchsdaten über die OpenTelemetry-Ausgabe von Claude Code – umgesetzt in ADR 0011.
- Verknüpfung „Agent-Werkzeugaufruf → gestarteter Subagent“ liefern die Hooks nicht direkt; aktuell werden beide
  getrennt angezeigt (Beschreibung des Auftrags am Agent-Aufruf, Ergebnis am Subagenten).
- Agent-Teams (`TeammateIdle`, `TaskCreated`, `TaskCompleted`) werden derzeit nur als Ereignis protokolliert.

> Ergänzt durch ADR 0022: Erkennung beendeter Sitzungen ohne `SessionEnd` (Fenster geschlossen, Absturz).
