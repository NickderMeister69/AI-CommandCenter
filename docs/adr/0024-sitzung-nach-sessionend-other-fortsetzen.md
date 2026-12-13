# ADR 0024 – Sitzung nach `SessionEnd` mit Grund „other“ fortsetzen

Status: angenommen (2026-12-13) · Bezug: ADR 0010 (Beobachtung über HTTP-Hooks), ergänzt ADR 0022

## Kontext

Nach ADR 0022 öffnet nur ein neues `SessionStart` eine regulär beendete Sitzung wieder. Zwei Befunde aus der
lokalen Datenbank (nur lesend ausgewertet, Stand 13.12.2026) widersprechen dieser Annahme:

1. **`SessionStart` kommt nie an.** Die Hooks werden als `http` registriert (`hooks_install.py`). Laut Dokumentation
   unterstützt `SessionStart` aber nur `command`- und `mcp_tool`-Hooks: „Only `type: "command"` and
   `type: "mcp_tool"` hooks are supported.“ (<https://code.claude.com/docs/en/hooks.md>, Abschnitt *SessionStart*).
   In der Datenbank gibt es kein einziges `observed.SessionStart`, aber 13 `observed.SessionEnd` und
   156 `observed.UserPromptSubmit`. Der Wiederöffnungspfad über `SessionStart` greift in der Praxis also nie.
2. **`SessionEnd` mitten in laufenden Sitzungen.** Dreimal folgte auf ein `SessionEnd` nach 15–30 s neue Aktivität
   (`UserPromptSubmit`, `PreToolUse`) mit derselben `session_id`. Die Sitzungen blieben fälschlich „beendet“.
   Der Grund dieser Enden ist nicht mehr feststellbar: Er wurde nicht im Ereignis gespeichert, und `end_reason` wurde
   vom späteren endgültigen Ende (`clear`) überschrieben.

Laut Dokumentation sendet `SessionEnd` die Gründe `clear`, `resume`, `logout`, `prompt_input_exit` und `other`
(„Other exit reasons“).

## Entscheidung

- Eine Sitzung, die mit dem Grund **`other`** endete, wird fortgesetzt, sobald dieselbe `session_id` **neue
  Aktivität** meldet. Neue Aktivität sind `UserPromptSubmit`, `PreToolUse`, `SubagentStart`, `PermissionRequest` und
  eine `Notification` vom Typ `permission_prompt`. Dabei wird `ended_at`/`end_reason` geleert und der Prozess beim
  nächsten Hook neu ermittelt.
- Verspätete Abschlussmeldungen (`Stop`, `StopFailure`, `PostToolUse*`, `SubagentStop`, sonstige `Notification`)
  werden aufgezeichnet, öffnen die Sitzung aber nicht.
- `clear`, `logout`, `prompt_input_exit` und `resume` bleiben endgültig (wie bisher). Die automatischen Enden aus
  ADR 0022 (`process_exited`, `heartbeat_timeout`) behalten ihr bisheriges Verhalten.
- Nachvollziehbarkeit: `observed.SessionEnd` speichert jetzt den Grund (`reason`). Das Ereignis, das eine Sitzung
  fortsetzt, trägt `reopened_after` mit dem vorherigen Grund.
- `SessionEnd` einer nie gesehenen `session_id` legt keine Sitzung mehr an. Es wird nur als Ereignis mit
  `without_session: true` protokolliert. So entstehen keine sofort beendeten Einträge ohne Modell und Verlauf.
- Bestehende Datensätze werden nicht rückwirkend geändert. Keine Schemaänderung, denn die Ereignisdaten sind JSON.

## Alternativen

- **Jedes Ereignis nach jedem Ende öffnet wieder.** Verworfen: verspätete `Stop`-Meldungen würden beendete
  Sitzungen fälschlich aktivieren (pauschale Reaktivierung).
- **`SessionStart` als `command`-Hook registrieren.** Das wäre sinnvoll, ändert aber die globale Claude-Konfiguration
  (`~/.claude/settings.json`) und ist hier nicht freigegeben. Siehe offene Fragen.

## Offene Fragen

- **Warum `SessionEnd(other)` mitten in einer Sitzung?** Nicht eindeutig geklärt. Beobachtete Korrelation in den
  Gesprächsprotokollen: In allen drei Fällen lief beim `SessionEnd` gerade eine Anfrage oder ein Befehl
  (einmal endete ein Befehl im selben Moment mit „Exit code 137“). In zwei Fällen war die nächste Eingabe
  „Continue from where you left off.“. Das spricht für einen Abbruch oder Neustart des Prozesses mit anschließender
  Fortsetzung, ist aber nicht belegt. Ob es diesmal `other` war, ist unbekannt (siehe Kontext). Ab jetzt wird der
  Grund gespeichert. Ein Kompaktieren (`/compact`) löste in einer Stichprobe kein `SessionEnd` aus.
- **Einträge, die nur aus `SessionEnd(other)` bestehen**, mit eigener `session_id` und eigener kurzlebiger PID im
  selben Arbeitsordner wie eine laufende Sitzung: Herkunft unbekannt. Weil `SessionStart` nie ankommt, wären sehr
  kurze Sitzungen ohne Eingabe so sichtbar. Welche Prozesse das sind, ist nicht geklärt. Künftig erscheinen sie nicht
  mehr als Sitzung, nur noch als Ereignis.
- **Wirkt `resume` oder `prompt_input_exit` mit anschließender Fortsetzung derselben `session_id`?** Ob die ID dabei
  gleich bleibt, sagt die Dokumentation nicht. Beide Gründe bleiben deshalb endgültig.
- **`SessionStart` als `command`-Hook:** würde Modell und Startzeit sauber liefern. Dafür ist eine Änderung an der
  globalen Konfiguration nötig, die freigegeben werden muss.

## Konsequenzen

- Fortgesetzte Sitzungen erscheinen wieder als aktiv statt dauerhaft „beendet“.
- Eine nach `other` wirklich beendete Sitzung, die nie wieder Aktivität meldet, bleibt beendet.
