# ROADMAP – AI Command Center 2.0

Die Reihenfolge hat der Benutzer vorgegeben. Abhängigkeiten stehen bei jedem Schritt. Was bereits erledigt ist (siehe [CURRENT_STATE.md](CURRENT_STATE.md)), wird hier **nicht** aufgeführt. Jeder Schritt endet mit grünem `scripts/check.ps1`. Schemaänderungen kommen als neue Alembic-Migration; Live-Migrationen nur mit Freigabe und Backup.

| # | Schritt | Inhalt | Abhängig von | Freigabe nötig |
|---|---|---|---|---|
| 1 | **Stabilität** | a) ~~Arbeitsstand sichern (I-5)~~ erledigt mit `2a6b8f5`: Die Live-DB läuft mit 0012, aber die Migrationen 0010–0012 sind nicht committet. Ein frischer Checkout von `main` kann diese DB nicht öffnen. b) Tray-UI nach Migration 0012 prüfen (I-4). c) Doku-Drift beheben (I-6) | – | Commit/Push: ja |
| 2 | **Shutdown und Runner-Cleanup** | Weitgehend erledigt mit `a4f2135` (WebSocket-Handler, gemeinsame Runner-Frist, Tests); offen bleibt a) als Absicherung. a) `timeout_graceful_shutdown` (Vorschlag 10 s) in `desktop.py`; offene Tasks vor Ablauf ins Log schreiben (E-4). b) Danach `runner.shutdown` **immer** ausführen und testen, ob Kindprozesse (Claude Code, Ollama-Anfragen) beendet sind. c) Ursache des Hängers (I-1) auf separatem Port mit einer DB-Kopie reproduzieren (faulthandler oder py-spy) | 1 | nein (keine Live-DB) |
| 3 | **WS-Test stabilisieren** | `test_websocket_backlog_skips_to_newest` (I-3): Hypothese prüfen, dass Hintergrundschleifen Ereignisse einschieben; Test deterministisch machen, **ohne** ihn abzuschwächen (z. B. Hintergrundschleifen im Test-App-Fixture abschalten) | 2 (Lebenszyklus) | nein |
| 4 | **Globaler Session-Manager** | Sitzungsregister erweitern: `start_source`, `display_name`, `client_kind` (Migration); auto-allow/`defaultMode` lesend als Status anzeigen; Prüfung, ob http-Hooks `additionalContext` können (Q-1) | 1 | Migration auf Live-DB: ja |
| 5 | **Agenten-Erkennung und -Verteilung** | Umsetzung über [PHASE2_PLAN](PHASE2_PLAN.md) und ADR 0030. Rollen-Agenten als Konfiguration anlegen (Research, Testing, Database, Backend, Frontend); Benchmark um Aufgaben für testing, architecture und security erweitern; Fortschritt je Oberaufgabe aus den Teilaufgaben ableiten | 4 | AUTONOMOUS-Stufen nur durch den Benutzer |
| 6 | **Modell-Routing** | Umsetzung über [PHASE2_PLAN](PHASE2_PLAN.md) Etappe 2/3. Eskalationsregeln aus [MODEL_ROUTING.md](MODEL_ROUTING.md) §3 dokumentieren und in `route_task` als Hinweis zurückgeben (`model_hint`); Entscheidung zum globalen `model` (Sonnet als Standard) | 5 | globale Settings: ja |
| 7 | **Projektübergreifende Konfiguration** | Abgrenzung global/Projekt (GLOBAL_ORCHESTRATOR §1) in der Oberfläche anzeigen, nur lesend; Projektkontext beim Sitzungsstart, falls Q-1 positiv ausfällt | 4 | Hook-Änderungen: ja |
| 8 | **Token- und Kostenoptimierung** | Kosten je Projekt (Gruppierung, Endpunkt); Modellvergleich (Kosten je erledigter Aufgabe); Heuristik für prüfenswerte Opus-Nutzung (Grenzwerte vom Benutzer) | 4, 6 | nein |
| 9 | **Dashboard-Integration** | Sitzungsansicht laut GLOBAL_ORCHESTRATOR §6: Name, Modell, Eskalationen, Fehlerliste, Auto-Accept-Badge, Projektfilter | 4, 6, 8 | nein |
| 10 | **Erweiterte Automatisierung** | Erst wenn die Schritte 1–9 stehen: z. B. ein gezielter PreToolUse-Schutzhook (SECURITY §4); automatische Zerlegung nach `decompose` | 1–9 | globale Settings: ja |

## Nicht geplant (bewusst)

- Kein Wrapper um `claude`, der Sitzungen startet oder steuert. Das AICC bleibt beobachtend (E-1).
- Keine Steuerung von Claude Web oder des Desktop-Chats, weil es dafür keine Schnittstelle gibt.
- Keine eigene Preistabelle. Die Kosten kommen aus der Telemetrie, und CLI-Agenten bleiben „nicht verfügbar“ (ADR 0004).
- Kein Entfernen, Abschalten oder Ersetzen von auto-allow.
