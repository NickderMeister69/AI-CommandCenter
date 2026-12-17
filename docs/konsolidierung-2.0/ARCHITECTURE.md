# ARCHITECTURE – Bestehende und Zielarchitektur

Die Fakten zum Ist-Stand stehen in [CURRENT_STATE.md](CURRENT_STATE.md). Dieses Dokument beschreibt Struktur, Datenflüsse und Zielbild.

## 1. Bestehende Architektur

```
 Claude-Code-Sitzung (Terminal / VS Code / Desktop-Code-Tab)
   │  HTTP-Hooks (12 Ereignisse) ──────────────► POST /api/observe/claude-code ─┐
   │  OTLP-Logs (Tokens/Kosten) ──────────────► POST /api/otel/v1/logs ─────────┤
   │  MCP stdio: aicc ─► HTTP /api/orchestrator/* (Token) ──────────────────────┤
   ▼                                                                            ▼
 Orchestrator = die laufende Claude-Code-Sitzung       FastAPI-Backend (127.0.0.1:8765)
                                                       ├─ services/ (tasks, orchestrator, policy,
                                                       │  benchmark, observe, telemetry, team …)
                                                       ├─ domain/ (Zustandsautomat, Gate, Enums)
                                                       ├─ runner/ (Threads, Prozessbaum, Semaphoren)
                                                       │   ├─ Adapter claude_code (claude -p, Worktree)
                                                       │   ├─ Adapter ollama (HTTP /api/chat)
                                                       │   └─ Adapter cli
                                                       ├─ SQLite WAL + Append-only-Ereignisse
                                                       └─ WebSocket /ws/events ─► React-Frontend
 Tray-Launcher (C#) ─► /api/health, /api/system/shutdown
```

**Grundsätze, die gelten und erhalten bleiben (ADRs):**
- Ein Append-only-Ereignisprotokoll. Ereignisse gehen erst nach dem Commit an den WebSocket (0003).
- Ehrlichkeit: keine erfundenen Werte, und jeder Messwert hat eine Herkunftsstufe (0004).
- Deterministisches Qualitätsgate (0005).
- Nur Loopback (0006).
- Kommunikation zwischen Agenten nur über den Orchestrator (0007, 0019).
- Der Orchestrator ist die interaktive Claude-Code-Sitzung. AICC-Arbeiter haben keine MCP-Werkzeuge (0014).

## 2. Datenflüsse

1. **Beobachtung:**
   - Ein Hook schickt ein Ereignis an `observe.ingest`. Es landet in `ObservedSession`, `ObservedToolCall`, `ObservedAgent` und `Event`, dann über den Hub im WebSocket.
   - OTLP-Daten gehen an `telemetry.ingest_logs` (über `asyncio.to_thread`). Sie landen in `ObservedApiRequest`, in den Summen je Sitzung und Sub-Agent und in `ObservedUsageDay`.
2. **Delegation:**
   - Die Sitzung ruft `route_task` auf und erhält eine Empfehlung.
   - `delegate_task` legt die Aufgabe an und weist sie zu. `release.ensure_release` lehnt gesperrte Kategorien und zu niedrige Stufen ab (ADR 0031); dieselbe Prüfung läuft bei Zuweisung und Laufstart. Die Komplexität wird an der Aufgabe gespeichert (`tasks.complexity`, Migration 0014); nicht eingestuft (`NULL`) gilt als „complex“ und verlangt `review`, simple/normal reichen mit `assisted`.
   - Der Runner startet einen Thread mit dem passenden Adapter. Das Ergebnis wird gespeichert und der Verbrauch in `UsageRecord` geschrieben.
   - `get_task` und `review_task` bilden den Abschluss: Das Gate setzt SUCCEEDED, oder es gibt eine Ablehnung bzw. FAILED.
3. **Team:** Eine Oberaufgabe mit Teilaufgaben. Erkannte Marker erzeugen Nachrichten und automatische Folgeläufe (maximal 6).
4. **Benchmark:** Läufe liefern Ergebnisse je Agent und Kategorie. Daraus folgt die Stufe, und die Stufe steuert `policy` und `release.ensure_release`.
5. **Desktop:** `aicc desktop` startet uvicorn in einem Daemon-Thread und öffnet ein Fenster. Der Tray steuert den Start, die Health-Prüfung und das Beenden.

## 3. Lebenszyklus und Beenden (Problemzone)

Der aktuelle Ablauf:
1. `/api/system/shutdown` → nach 0,5 s `server.should_exit=True` [Code: desktop.py:277-300].
2. uvicorn schließt alle Verbindungen.
3. Danach wartet uvicorn höchstens `SHUTDOWN_TIMEOUT` (5 s, `aicc/config.py`) auf noch laufende Request-Tasks und bricht sie dann ab. Das gilt für `aicc desktop` und (seit R1) auch für `aicc serve`.
4. Danach läuft der Lifespan-Shutdown (`main.py`, `_running`) in einem `try/finally`, auch wenn der Lauf mit einer Exception endet: Überwachungsschleifen abbrechen und mit `gather(..., return_exceptions=True)` abwarten, `runner.shutdown(RUNNER_SHUTDOWN_TIMEOUT = 15 s)` in `asyncio.to_thread` (die Ereignisschleife bleibt frei; getrennt von `SHUTDOWN_TIMEOUT = 5 s` für uvicorn), danach immer `engine.dispose()`. Nach der gemeinsamen Frist beendet der Runner verspätete Läufe über die In-Memory-Registry `run_id → Popen` (nur `poll() is None`, nie über die DB-PID); verspätete `_finalize_run`-Aufrufe setzen den Lauf auf `INTERRUPTED` und starten keine Folgeläufe. Ein Fehler im Runner-Shutdown wird protokolliert und überspringt `engine.dispose()` nicht.

Damit ist Schritt 4 nicht mehr von einem hängenden Schritt 3 abhängig. Siehe [OPEN_ISSUES.md](OPEN_ISSUES.md), I-1 und I-2.

## 4. Zielarchitektur 2.0 (Vorschlag, nichts davon umgesetzt)

Erweiterungen auf der bestehenden Struktur, ohne Neuschreiben:

| Baustein | Ziel | Aufbauend auf |
|---|---|---|
| Robustes Beenden | Zeitgrenze für den graceful shutdown, Ausgabe hängender Tasks, Runner-Bereinigung unabhängig vom Erfolg des graceful shutdown | `desktop.py`, `main.py`, `runner/manager.py` |
| Sitzungsregister | ObservedSession wird zum „globalen Sitzungsregister“: Feld `source`, Name, Herkunft des Clients, Sichtbarkeit des Berechtigungsstatus | `observe.py`, Migration |
| Modell-Routing | Empfehlung des Modells (Sonnet/Opus/lokal) als Teil von `route_task` | `policy.py` |
| Rollen-Agenten | Rollen als Agentenkonfiguration (Modell, Werkzeuge, Kategorien) statt neuer Adapter | `Agent.config`, Benchmark-Kategorien |
| Kosten je Projekt | Gruppierung nach `project_id` für Sitzungen, API-Anfragen und `UsageRecord` | `telemetry.usage_overview`, `usage.py` |
| Dashboard 2.0 | Zusätzliche Spalten und Filter (siehe [GLOBAL_ORCHESTRATOR.md](GLOBAL_ORCHESTRATOR.md) §6) | bestehende Seiten |

Komponenten, die ausdrücklich **nicht** neu gebaut werden:
- kein eigener Sitzungsprozess oder Wrapper um `claude`;
- keine Steuerung von Claude Web oder Desktop-Chat (es gibt keine offizielle Schnittstelle);
- keine eigene Preistabelle, solange OTEL Kosten liefert.

## 5. Architekturentscheidungen (Vorschläge, brauchen ADRs)

- **E-1:** Das Sitzungsregister bleibt reine Beobachtung, und die Hooks bleiben die einzige Quelle. Das AICC startet keine interaktiven Sitzungen selbst; der Start über Kontoprofile bleibt wie bisher.
- **E-2:** Das Modell-Routing liefert nur eine Empfehlung und erzwingt nichts (analog zu ADR 0018). Die interaktive Sitzung wählt ihr Modell selbst.
- **E-3:** Rollen-Agenten sind konfigurierte Agenten, keine neue Agentenart. Freigaben laufen weiter ausschließlich über Benchmark und Stufen.
- **E-4:** Die Grenze für den graceful shutdown wird fest im Code gesetzt (Vorschlag 10 s). Danach wird `runner.shutdown()` in jedem Fall ausgeführt.
- **E-5:** Der Status von auto-allow und Auto-Accept wird über `permission_mode` aus den Hooks und eine *lesende* Prüfung der globalen Einstellungen angezeigt. Das AICC schreibt niemals in globale Einstellungen.

## 6. Widersprüche in der bestehenden Dokumentation

Das sind Korrekturvorschläge. Die Dateien wurden nicht geändert.

| Stelle | Widerspruch | Vorschlag |
|---|---|---|
| README vs. `00-stand` | Testzahlen (267/470 Backend, 50/57 Frontend); Windows „ungetestet“ vs. Windows-Abnahme erledigt; echtes Ollama „noch nicht“ vs. getestet | Testzahlen aus `check.ps1` übernehmen; den Windows- und Ollama-Status nach `00-stand` vereinheitlichen |
| Phasen | Vier Zählweisen (Projektanweisung §21, Teil 3 §12, 05, 00-stand) | [ROADMAP.md](ROADMAP.md) ersetzt die Phasenzählung durch nummerierte Meilensteine |
| `03-architektur.md` | Steht auf v1.4; nennt Worktrees, Orchestrator und Benchmark als „geplant“, Revision 0004, eine unvollständige MCP-Liste | Durch dieses Dokument ersetzen oder darauf verweisen |
| `docs/adr/README.md` | Führt 0007 als „vorgeschlagen“, die Datei sagt „abgelöst durch 0019“ | Indexzeile korrigieren |
| `00-stand` | Kopfzeile „Stand 08.12.“, „ADR 0001–0021“ (tatsächlich 0001–0029) | Kopfzeile aktualisieren |
| README:17 | „Live-DB noch auf 0009“ | Ist überholt: Die Live-DB steht auf 0012 |
