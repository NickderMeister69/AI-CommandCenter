# AI Command Center

Lokale Plattform zur Verwaltung und Orchestrierung mehrerer KI-Agenten – mit gemeinsamem Aufgabenstatus,
nachvollziehbarer Kommunikation, Qualitätsgate und ehrlichem Verbrauchsmonitoring.

**Leitlinie:** Quality First – Efficiency Second.

➡ **Einstieg:** [docs/00-stand-und-naechste-schritte.md](docs/00-stand-und-naechste-schritte.md)

## Aktueller Stand (v0.11.0 · Phase 1 + Ausführungsschicht + Claude Code: Beobachtung, Konten, Verbrauch, Agentennetz + lokale Modelle + Claude Code steuert Agenten + Claude Code als Agent + Worktrees/Freigaben + Desktop-App)

| Bereich | Stand |
|---|---|
| Backend-Kern (FastAPI, SQLite, Migrationen) | ✅ 470 Tests, ruff, mypy strict grün (Linux: Python 3.10/3.12; Windows 11: Python 3.12) |
| Agentenregister, Aufgaben, Zuweisung mit Begründung | ✅ |
| Zustandsautomat + risikobasiertes Qualitätsgate | ✅ Abbruch fehlgeschlagener Aufgaben nur mit Begründung, zählt weiter als Fehlschlag (ADR 0027) |
| Ausführungsversuche je Aufgabe, Fehlerart je Lauf, höchstens ein aktiver Lauf je Aufgabe (ADR 0026) | ✅ Code und Tests (Migration 0010); Live-Datenbank auf 0012 migriert, Anzeige in API/UI noch offen |
| Versuchslimits, automatische Wiederholung bei Zeitüberschreitung, Review-Limit (ADR 0028) | ✅ Code und Tests, keine Migration |
| Migrationen nur nach ausdrücklicher Freigabe (ADR 0032) | ✅ Start prüft nur das Schema und verweigert bei Abweichung; `aicc migrate --status` / `--target <rev>` mit Port- und Sperrprüfung, Vorprüfung, geprüfter Sicherung (`data/backups/`) und Nachprüfung; Neuinstallation mit `--fresh-only` |
| Nachrichten im Aufgabenkontext, Ereignisprotokoll, WebSocket-Livestrom | ✅ |
| Verbrauchsdaten mit Herkunftskennzeichnung | ✅ Claude Code: Tokens je Sitzung, Agent, Konto, Modell und Tag über OpenTelemetry (ADR 0011); eigene Läufe: noch keine Datenquelle |
| Frontend: Dashboard, Agentennetz, Claude Code (Sitzungen und Konten), Live Monitor, Aufgaben, Agenten, Projekte, Verbrauch; dunkles, futuristisches Design (Nachtblau, Glasflächen, Leuchtfarben) | ✅ 57 Tests, tsc, ESLint, Build; Browser-Durchläufe gegen echtes Backend (Desktop und Handybreite) |
| **Agentennetz (Mindmap):** „Du“ als leuchtender Kern, jede Sitzung bzw. jeder Command-Center-Agent als Kugel auf einer Umlaufbahn (Farbe = Konto), Worker (Subagenten) bzw. Aufgaben als Kapseln daneben; live animiert, Tokens, Auslastung (60 min) und Tokens/s am Knoten, Details per Klick, Zoomen und Verschieben | ✅ aus den gemeldeten Daten, nichts simuliert; Delegationen von Claude Code als fließende Linien Sitzung → Agent |
| **Claude Code live:** normal gestartete Claude-Code-Sitzungen (auch zwei Konten) mit Haupt-Agent, Subagenten, Werkzeugen, Freigaben live | ✅ über offizielle HTTP-Hooks (ADR 0010); geschlossene oder abgestürzte Fenster werden über den lokalen Prozess erkannt, sonst nach `AICC_OBSERVE_HEARTBEAT_TIMEOUT_MIN` (ADR 0022); `SessionEnd` mit Grund „other“ endet vorläufig, neue Aktivität setzt die Sitzung fort (ADR 0024); je Sitzung Projekt, Modell, letzte Aktivität und abgeleiteter Zustand (Existiert, Aktiv, Anfrage läuft, Inferenz läuft, Beendet, Veraltet; gemessen oder geschätzt; Schwellwerte 15 min / 12 h, ADR 0025) |
| **Konten:** angemeldetes Konto (E-Mail) sehen, Standardkonto per Klick wechseln, Claude Code mit Konto starten, Anbindung per Klick einrichten | ✅ über `claude auth status`, `CLAUDE_CONFIG_DIR` (ADR 0011); unter Windows noch ungetestet |
| Projekte mit Arbeitsordner und Prüfbefehlen; mehrere Ordner je Projekt, Archivierung, optionale Repository-Adresse (ADR 0029) | ✅ ein Ordner gehört zu höchstens einem Projekt (Datenbank-Index); archivierte Projekte erhalten keine neuen Aufgaben oder Läufe (Ausnahme nur Benchmark-Läufe); Arbeitsprojekte des Benchmarks sind dauerhaft gekennzeichnet und nicht reaktivierbar (Migration 0012 archiviert erkannte Alt-Arbeitsprojekte sofort, gemischte Projekte bleiben aktiv); beobachtete Sitzungen werden aktiven Projekten zugeordnet (Worktree zuerst), Migration 0011 und 0012 |
| Läufe: echte Agentenprozesse mit Live-Ausgabe, Timeout, Abbruch (ganzer Prozessbaum), Wiederherstellung | ✅ (Abbruch unter Windows noch ungetestet) |
| Automatische Qualitätsprüfungen (System führt Prüfbefehle aus) | ✅ |
| Seite „Routing“ und Ausführungsverlauf (Phase 2): Karten sind anklickbar (Tastatur, Escape) und öffnen eine Detailansicht mit allen Feldern; Aufgaben derselben Session werden nur als solche gekennzeichnet verlinkt. Empfehlungen von `route_task` mit Agent, Modellhinweis, Begründung, Eskalationen und Sitzung; in der Aufgabe je Lauf Fehlerklasse, Versuch n/3, Wiederholung von …, nicht gestartete Wiederholung mit Grund, Agent und Modell | ✅ Tests (Backend und Frontend), live im laufenden Programm geprüft; **keine Schemaänderung** (Schema bleibt 0013). Offen: Routing-Empfehlungen sind keiner Aufgabe zugeordnet (dafür wäre eine Migration nötig); als Modell wird das aktuelle Modell des Agenten angezeigt, nicht das zum Laufzeitpunkt |
| Aufgabenkomplexität dauerhaft speichern (Phase 2, Etappe 4d, ADR 0031): `tasks.complexity` (`simple`/`normal`/`complex`, nullable) beim Erstellen und Ändern, im Frontend wählbar und in der Aufgabe änderbar; `NULL` (bestehende Aufgaben) gilt weiter als `complex` und wird mit Hinweis angezeigt, nichts wird automatisch eingestuft. Freigabe: simple/normal mindestens assisted, complex und `NULL` mindestens review | ✅ Tests (Backend und Frontend); **Migration 0014 liegt als Datei vor und ist nur auf isolierten Testdatenbanken geprüft – die Live-Datenbank bleibt bis zu deiner Freigabe bei 0013** |
| Schutz der lokalen API vor fremden Webseiten | ✅ |
| Windows-Skripte (Einrichtung, Prüfung, Start, Git) | ⚠️ geschrieben, unter Windows noch nicht ausgeführt |
| **Lokale Modelle als Agenten (Ollama):** Modell aus der Liste wählen, Rolle festlegen, Aufgaben ohne Projekt und ohne Shell-Recht ausführen, Tokens laut Ollama, Kosten 0 EUR, Läufe nacheinander auf der Grafikkarte | ✅ ADR 0012; gegen Ollama-Test-Server getestet, mit echtem Ollama noch nicht |
| **Claude Code steuert Agenten (MCP-Server `aicc`):** lokale Agenten anlegen, Aufgaben delegieren, Ergebnis lesen, Nachrichten senden, Review mit Qualitätsgate | ✅ ADR 0013; Einrichtung per Klick bzw. `install-claude-hooks.ps1`; mit echtem Claude Code noch nicht |
| **Claude Code als Agent:** Das Command Center startet Claude Code im Projektordner, Werkzeuge nur nach Berechtigungen (Rest verweigert, keine MCP-Werkzeuge), Konto wählbar, Live-Protokoll (Text, Werkzeuge, Subagenten), Tokens und geschätzte Kosten, Grenzen für Schritte und Kosten | ✅ ADR 0014; gegen gekennzeichneten Test-Prozess getestet, mit echtem Claude Code noch nicht |
| **Git-Worktree je schreibender Aufgabe:** Agenten mit Schreibrechten arbeiten auf eigenem Branch in eigenem Ordner; Änderungen und Diff in der Aufgabe sichtbar; Übernehmen (Merge) und Verwerfen nur nach deiner Freigabe – Claude Code kann anfragen, aber nicht freigeben | ✅ ADR 0015; mit echtem Git getestet (inkl. Konflikt) |
| **Desktop-App:** `AI Command Center.exe` startet Backend ohne Konsole und öffnet die Oberfläche im Standardbrowser; Autostart bei der Anmeldung unsichtbar ohne Fenster; Symbol in der Taskleiste zum Öffnen, Ein- und Ausschalten; „Command Center beenden …“ in der Seitenleiste | ✅ ADR 0016; Starter unter Windows 11 kompiliert, Start und Ein-/Ausschalten geprüft; Fensterplatzierung unter Windows noch ungetestet |
| Agenten nach Neustart wieder bereit: Gesundheitsprüfung beim Start und alle `AICC_AGENT_HEALTH_INTERVAL_S` Sekunden (Standard 60) | ✅ |
| Agenten-Adapter | 🟡 allgemeiner CLI-Adapter, Claude Code und Ollama; Codex, OpenCode, Kiro folgen |

Es gibt **keine simulierten Agenten**. Was nicht angebunden ist, wird als nicht verfügbar angezeigt.

➡ **Offene Windows-Schritte:** [docs/06-zuhause-erledigen.md](docs/06-zuhause-erledigen.md)

## Schnellstart (Windows 11, PowerShell im Projektordner)

**Als Desktop-App mit Autostart (empfohlen):**

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1 -InstallMissing   # einmalig
powershell -ExecutionPolicy Bypass -File .\scripts\build-exe.ps1 -Autostart     # baut "AI Command Center.exe" + Autostart
```

Danach läuft das Command Center ab jeder Anmeldung **unsichtbar im Hintergrund**, ohne Fenster. Aufrufen im Browser:
**http://127.0.0.1:8765** (nur auf diesem PC). Doppelklick auf die .exe öffnet diese Adresse im Standardbrowser.
**Taskleiste:** Das Symbol unten rechts (ggf. unter „^“) öffnet per Doppelklick den Browser; Rechtsklick bietet
Einschalten, Ausschalten und Beenden. Beenden geht auch unten in der Seitenleiste „Command Center beenden …“.
Autostart entfernen: `.\scripts\install-autostart.ps1 -Remove`.

**Meldung „Die Sperre der Datenbank ist belegt“:** Ein altes Backend läuft noch. In PowerShell beenden, dann neu starten:

```powershell
Get-CimInstance Win32_Process |
  Where-Object { $_.Name -match '^(python|pythonw|uv)\.exe$' -and $_.CommandLine -match 'aicc (desktop|serve)' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
```

Die bekannte Ursache (Port nach abgebrochener Verbindung geschlossen, WinError 64) ist seit 30.12.2026 behoben (ADR 0009, Punkt 12).

**Für die Entwicklung (zwei Konsolenfenster, Oberfläche mit Hot-Reload):**

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1 -InstallMissing   # uv, Python 3.12, Abhängigkeiten, DB
powershell -ExecutionPolicy Bypass -File .\scripts\check.ps1                   # alle Prüfungen
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1                   # Backend + Frontend, öffnet Browser
```

- Oberfläche: <http://127.0.0.1:5173>
- API-Dokumentation: <http://127.0.0.1:8765/docs>
- Claude Code live beobachten (Abläufe, Tokens, Konto) und Agenten steuern lassen (MCP-Server `aicc`): `.\scripts\install-claude-hooks.ps1 -Account privat -Capture full`, dann Claude Code neu starten; Konto wechseln über den Schalter oben rechts
- Lokale Modelle: Ollama starten (`ollama serve` bzw. Ollama-App), Modell holen (`ollama pull qwen2.5:7b`), dann unter **Agenten** „Ollama (lokales Modell)“ wählen. In Claude Code z. B.: „Lass das lokale Modell die Logs zusammenfassen und prüfe das Ergebnis.“

Voraussetzungen: Node.js ≥ 22.12, Git; uv und Python 3.12 installiert `setup.ps1 -InstallMissing` nur für den aktuellen Benutzer.

## Skripte

| Skript | Zweck |
|---|---|
| `scripts/setup.ps1` | Voraussetzungen prüfen, Abhängigkeiten exakt nach Lockfiles installieren, leere Datenbank anlegen (bestehende werden nie migriert, ADR 0032) |
| `scripts/check.ps1` | Backend: pytest, ruff, ruff format, mypy · Frontend: tsc, ESLint, Vitest, Build · Launcher: Kompilierung und Tests – Exitcode 0 nur wenn alles grün |
| `scripts/start.ps1` | Backend und Frontend in eigenen Fenstern starten (Entwicklung) |
| `scripts/build-exe.ps1` | Oberfläche bauen und `AI Command Center.exe` erzeugen (`-Autostart`) |
| `scripts/install-autostart.ps1` | Start bei der Windows-Anmeldung einrichten/entfernen (`-Remove`); startet unsichtbar mit `--autostart` |
| `scripts/install-claude-hooks.ps1` | Claude-Code-Anbindung je Konto einrichten/entfernen: Hooks, Telemetrie, MCP-Server `aicc` (mit Sicherungskopie; `-NoTelemetry`, `-NoMcp`) |
| `scripts/init-git.ps1` | Repository anlegen, erster Commit nur nach grünen Prüfungen, Secret-Dateien werden blockiert, Push optional |
| `tools/inventory/Invoke-AiccInventory.ps1` | Read-only-Inventur (CLIs, Versionen, MCP-Konfigurationen ohne Secrets, Ollama, GPU, Agentbus) |

## Struktur

```
backend/            FastAPI-Backend (aicc/), Migrationen, Tests
frontend/           React + TypeScript + Tailwind (Vite)
docs/               Stand, Bestandsaufnahme, Machbarkeit, Architektur, Benchmark, Umsetzungsplan, ADRs
scripts/            Windows-Skripte für Einrichtung, Prüfung, Start, Git
tools/inventory/    Read-only-Inventurskript
benchmarks/         Benchmark-Aufgaben je Kategorie (Text: Lösungsschlüssel; Code: versteckte Tests, Mutanten)
```

## Dokumentation

0. [Stand und nächste Schritte](docs/00-stand-und-naechste-schritte.md)
1. [Bestandsaufnahme](docs/01-bestandsaufnahme.md)
2. [Technische Machbarkeit](docs/02-machbarkeit.md)
3. [Architektur](docs/03-architektur.md)
4. [Benchmark-Konzept](docs/04-benchmark-konzept.md)
5. [Umsetzungsplan und offene Punkte](docs/05-umsetzungsplan.md)
6. [Zuhause erledigen (offene Windows-Schritte)](docs/06-zuhause-erledigen.md)
7. [Architekturentscheidungen](docs/adr/README.md)

## API-Überblick

Schreibende Anfragen brauchen den Header `X-AICC-Client` (Schutz vor fremden Webseiten, ADR 0009).


| Methode | Pfad | Zweck |
|---|---|---|
| POST | `/api/system/shutdown` | Command Center beenden (nur in der Desktop-App) |
| GET | `/api/health` | Status, Version, Schema-Revision |
| GET | `/api/adapters` | Katalog der Adaptertypen inkl. Umsetzungsstand und nötiger Berechtigung |
| GET | `/api/adapters/ollama/models` | Installierte lokale Modelle laut Ollama (503, wenn Ollama nicht läuft) |
| GET/POST | `/api/agents` | Agenten auflisten/registrieren |
| PATCH | `/api/agents/{id}` | Modell, Fähigkeiten, Berechtigungen, Konfiguration (auditiert) |
| POST | `/api/agents/{id}/enable` · `/disable` | Aktivieren/Deaktivieren |
| DELETE | `/api/agents/{id}` | Agent löschen – nur ohne Verlauf (Aufgaben, Läufe, Nachrichten, Verbrauch); sonst 409, dann deaktivieren |
| POST | `/api/agents/{id}/health` | Verbindung über den Adapter prüfen |
| PUT/DELETE | `/api/agents/{id}/levels/{kategorie}` | Freigabestufe festlegen (mit Begründung) / Automatik wiederherstellen |
| GET | `/api/benchmark/tasks` · `/api/benchmark/profiles` | Benchmark-Aufgaben · Stufen und Erfolgsquoten je Agent × Kategorie |
| GET/POST | `/api/benchmark/runs` | Benchmark-Läufe auflisten / einreihen (Agent, Kategorie, Wiederholungen) |
| GET/POST | `/api/projects` (`?status=active\|archived`) · GET/PATCH `/api/projects/{id}` | Projekte (Arbeitsordner, Prüfbefehle, Repository-Adresse) |
| POST/DELETE | `/api/projects/{id}/paths` · `/api/projects/{id}/paths/{path_id}` | weitere Ordner eines Projekts |
| POST | `/api/projects/{id}/archive` · `/api/projects/{id}/reactivate` | Projekt archivieren bzw. reaktivieren |
| GET/POST | `/api/tasks` | Aufgaben (Benchmark-Läufe nur mit `?include_benchmark=true`) |
| GET/PATCH | `/api/tasks/{id}` | Detail inkl. Zuweisungen und Prüfungen / Ändern (mit `expected_version`) |
| POST | `/api/tasks/{id}/assignments` | Agent zuweisen – Begründung ist Pflicht |
| POST | `/api/tasks/{id}/transition` | Statuswechsel (Zustandsautomat, Gate) |
| POST | `/api/tasks/{id}/result` | Ergebnis eintragen |
| GET | `/api/tasks/{id}/gate` | Gate-Bewertung mit Gründen |
| POST | `/api/tasks/{id}/checks` · `/api/checks/{id}/report` | Qualitätsprüfungen (manuell) |
| POST | `/api/tasks/{id}/checks/run` | Prüfbefehle des Projekts ausführen (System) |
| GET/POST | `/api/tasks/{id}/runs` | Läufe auflisten / starten |
| GET | `/api/tasks/{id}/worktree` · `/worktree/diff` | Git-Arbeitsbereich der Aufgabe: Branch, Änderungen, Diff |
| POST | `/api/tasks/{id}/approvals` | Freigabe anfragen (`worktree.merge`, `worktree.discard`) |
| GET | `/api/approvals?pending_only=true` | Freigaben auflisten |
| POST | `/api/approvals/{id}/decide` | Freigabe erteilen/ablehnen – nur Benutzer, führt die Aktion aus |
| GET | `/api/runs/{id}` · `/api/runs/{id}/log` | Lauf, Protokoll |
| POST | `/api/runs/{id}/cancel` | Lauf abbrechen (ganzer Prozessbaum) |
| GET/POST | `/api/tasks/{id}/messages` | Nachrichten (über die API nur als Benutzer) |
| GET | `/api/events` | Ereignisprotokoll (`after_id`, `task_id`, `agent_id`) |
| GET | `/api/usage/summary` | Verbrauch je Agent mit Herkunft |
| POST | `/api/observe/claude-code` | Empfang der Claude-Code-Hooks (Token erforderlich) |
| GET | `/api/network/stats` | Auslastung (letzte 60 min) und Tokens je Sekunde je Agent, nur aus gemessenen Zeiten |
| GET | `/api/observe/sessions` · `/api/observe/sessions/{id}` | Beobachtete Sitzungen mit Agenten, Werkzeugaufrufen, Verbrauch und Delegationen |
| GET | `/api/observe/usage?days=7` | Claude-Code-Verbrauch gesamt, heute, je Konto, Modell, Tag; `days=0` = alles Gespeicherte (Seite „Verbrauch“ → „Gesamt“; Sitzungsdetails werden nach 30 Tagen gelöscht, Tageswerte je Konto und Modell bleiben, ADR 0023) |
| POST | `/api/otel/v1/logs` | Empfang der OpenTelemetry-Ereignisse von Claude Code (OTLP/HTTP, JSON) |
| GET | `/api/claude/accounts` | Konten mit Anmeldestatus, Standardkonto, Anbindung, Aktivität (`refresh=true` prüft neu) |
| POST/DELETE | `/api/claude/profiles` · `/api/claude/profiles/{id}` | Konto anlegen / aus der Liste entfernen |
| POST | `/api/claude/profiles/{id}/activate` · `/launch` | Standardkonto setzen / Claude Code mit Konto starten (Windows) |
| POST | `/api/claude/profiles/{id}/setup` · `/teardown` | Hooks, Telemetrie und MCP-Server im Konto einrichten (`telemetry_on`, `mcp_on`) / entfernen |
| POST | `/api/orchestrator/agents` | Claude Code legt einen lokalen Agenten an (nur Ollama, ohne Rechte) – Header `X-AICC-Orchestrator-Token` |
| POST/GET | `/api/orchestrator/tasks` · `/api/orchestrator/tasks/{id}` | Aufgabe delegieren (zuweisen + Lauf) / kompakte Sicht |
| POST | `/api/orchestrator/tasks/{id}/messages` · `/runs` · `/review` | Nachricht als Orchestrator, weiterer Lauf, Review über das Qualitätsgate |
| POST | `/api/orchestrator/team-tasks` | Gemeinsame Oberaufgabe; Teilaufgaben per `parent` in `/api/orchestrator/tasks` – Agenten fragen einander per Marker (ADR 0019) |
| POST | `/api/orchestrator/route` | Empfehlung der Orchestrator-Policy: selbst / delegieren / zerlegen / Rückfrage (ADR 0018); je Kandidat Stufe, Korrekturquote, Kosten und Laufzeit (ADR 0021); `model_hint` (local/sonnet/opus) mit `escalation_reasons` (ADR 0030); jede Empfehlung wird gespeichert (`routing_id`) |
| GET | `/api/orchestrator/routing-decisions?session_id=` | Gespeicherte Empfehlungen, neueste zuerst; Sitzung und Agent ordnet die Hook-Meldung von `route_task` zu (ADR 0030) |
| GET | `/api/routing-decisions?session_id=&limit=` | Dieselben gespeicherten Empfehlungen für die Oberfläche (nur lokal, ohne Hook-Token); Agent mit Name, `limit` 1–500 (Standard 100) |
| POST | `/api/orchestrator/tasks/{id}/approvals` | Claude Code fragt eine Freigabe an (entscheiden kann nur der Benutzer) |
| WS | `/ws/events?after_id=` | Live-Ereignisse inkl. Nachladen |
