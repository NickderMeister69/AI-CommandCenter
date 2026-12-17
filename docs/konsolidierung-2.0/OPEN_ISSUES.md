# OPEN_ISSUES – Fehler, technische Schulden, offene Architekturfragen

Prioritäten:
- **P1:** blockiert den Betrieb oder die Verlässlichkeit
- **P2:** wichtig
- **P3:** Verbesserung

Kennzeichnung der Belege:
- **[Code]:** am Quelltext belegt
- **[Log]:** am Protokoll belegt
- **[UNBELEGT]:** Hypothese

## 1. Fehler

### I-1 Shutdown hängt beim Warten auf Hintergrund-Tasks (P1 → weitgehend behoben)
- **Stand 2026-12-17 (R1):** `timeout_graceful_shutdown` ist jetzt in `desktop.py` und `aicc serve` über `SHUTDOWN_TIMEOUT` gesetzt; der Lifespan-Shutdown läuft in `try/finally`, `runner.shutdown` in einem Thread, die Schleifen werden abgewartet (Tests in `test_ws_shutdown.py`). Die Ursache des ursprünglichen Hängers bleibt unbelegt.
- **Stand 2026-12-14:** `a4f2135` behebt die WebSocket-Hypothese: Der Handler liest jetzt bis zur Trennung und bemerkt so den Shutdown (`routes._until_disconnect`, Test `test_ws_shutdown.py`). Nicht umgesetzt: `timeout_graceful_shutdown` in `desktop.py` als Absicherung; der Hänger wurde nicht am Live-System nachgestellt.
- **Befund:**
  - `desktop.py:277-300` startet uvicorn ohne `timeout_graceful_shutdown` [Code].
  - uvicorn wartet in `_wait_tasks_to_complete` daher unbegrenzt auf `server_state.tasks`.
  - Im Log steht „Waiting for background tasks to complete“ (14:55:28,438), danach fehlt jede Spur von „Waiting for connections“ [Log].
- **Folge:** Der Lifespan-Shutdown (`main.py:85-106`, inklusive `runner.shutdown(15s)`) wird nie erreicht (siehe I-2).
- **Ursache:** [UNBELEGT]. Zwei Hypothesen:
  - Eine Anfrage hängt in `to_thread` bzw. im Threadpool, z. B. die OTLP- oder Hook-Aufnahme beim Warten auf die DB (busy_timeout 5000).
  - Ein Sonderfall bei WebSocket-Verbindungen.
- **Vorschlag:**
  - 10 s Graceful-Limit.
  - Vor Ablauf die offenen Tasks ins Log schreiben.
  - Reproduktion auf separatem Port mit einer DB-Kopie (faulthandler oder py-spy).
  - Danach die Ursache beheben (ROADMAP Schritt 2).

### I-2 Runner-Bereinigung wird beim Shutdown übersprungen (P1 → weitgehend behoben)
- **Stand 2026-12-17 (R2):** Eigene Frist `RUNNER_SHUTDOWN_TIMEOUT` (15 s) neben `SHUTDOWN_TIMEOUT` (5 s, uvicorn); Gesamtdauer also rund 20 s plus Bereinigung. `RunManager` führt eine In-Memory-Registry `run_id → Popen` (unter `_lock`, im `finally` bereinigt). Nach Ablauf der Frist wird je verspätetem Lauf nur über dieses Popen-Objekt beendet, und nur wenn `poll() is None`; Run-ID, PID und Ergebnis stehen im Log. Die in der DB gespeicherte `Run.pid` wird nie zum Beenden benutzt (PID-Wiederverwendung). `taskkill` hat ein Zeitlimit (8 s, Rückfall `Popen.kill()` nur für den Elternprozess); ein Prozess, der sich nicht beenden lässt, ergibt ein kontrolliertes Ergebnis mit Fehlertext statt `INTERNAL_ERROR`. Tests: `test_runner_kill.py`.
- **Weiter offen (nicht R2):** (R2b) Worker, die an `_slots` oder der GPU-Semaphore warten, sind nicht abbrechbar. Kills laufen nacheinander (je bis etwa 8 s plus 3 s Wartezeit), bei mehreren verspäteten Läufen kann das die Frist überschreiten. Unter Windows kann `taskkill /T` abgekoppelte Enkelprozesse verfehlen. Die DB hält keine Prozessidentität (PID plus Startzeit); das gehört zu R3. Prüfthreads (`checks-…`) bei `_closing` sind nicht untersucht. Verhalten von `taskkill` und PID-Vergabe am Live-System nicht nachgestellt.
- **Stand 2026-12-14:** `a4f2135`: `RunManager.shutdown` nutzt eine gemeinsame Frist, meldet verspätete Threads und startet keine Nachlauf-Aktionen mehr (Test `test_runner_shutdown.py`). Offen: Nachweis an einem echten Hänger, dass keine Kindprozesse übrig bleiben.
- **Befund:**
  - `RunManager.shutdown` [Code: runner/manager.py:417-439] und `_kill_tree` (taskkill /T /F) [Code: runner/process.py:68] sind schlüssig.
  - Sie laufen aber nur, wenn der Lifespan-Shutdown erreicht wird (I-1).
  - Beim nächsten Start markiert `recover_on_startup` [Code: manager.py:375] hängengebliebene Läufe als INTERRUPTED. Die Daten bleiben also konsistent.
- **Risiko:** Kindprozesse (Claude Code, Ollama) laufen weiter, bis das Fenster bzw. der Prozessbaum endet [UNBELEGT: an einem echten Hänger nicht beobachtet].
- **Vorschlag:** Nach I-1 testen, dass `runner.shutdown` immer läuft und keine Kindprozesse übrig bleiben.

### I-3 `test_websocket_backlog_skips_to_newest` ist instabil (P2)
- **Befund:** Der Test liegt in `tests/test_events_ws.py:29-36`. Mit `WS_BACKLOG=2` erwartet er die IDs [2,3] [Code].
- **Ursache:** [UNBELEGT]. Hypothese: Hintergrundschleifen (`_every`) oder Ereignisse des Hubs verschieben die Ereignis-IDs.
- **Vorschlag:** Den Test deterministisch machen (Hintergrundschleifen im Fixture aus). **Nicht abschwächen.**

### I-4 Tray-UI nach Migration 0012 nicht geprüft (P2)
- Das Backend ist gesund (Health 0012, integrity ok).
- Der C#-Tray-Launcher (Statusanzeige, Öffnen, Beenden) wurde nach der Migration nicht von Hand geprüft.
- **Vorschlag:** Die Prüfung von Hand übernimmt der Benutzer. Sie gehört zu ROADMAP Schritt 1.

## 2. Technische Schulden

### I-5 Großer, nicht committeter Arbeitsstand (erledigt)
- **Stand 2026-12-14:** mit `2a6b8f5` committet (Migrationen 0010–0012, ADR 0026–0029).
- 50 Einträge im Git-Status, darunter die Migrationen 0010–0012 und die ADRs 0026–0029.
- Die Live-DB läuft bereits mit 0012, das Repository auf `main` enthält diese Migrationen aber noch nicht.
- **Vorschlag:** Nach grünem `check.ps1` in sinnvollen Schritten committen, nach Freigabe durch den Benutzer.
- `Claude outputs/` und `prompt*.txt` **nicht** committen; das Repository ist öffentlich.

### I-6 Die Dokumentation weicht vom Code ab (P2)
- Einzelheiten und Korrekturvorschläge stehen in [ARCHITECTURE.md](ARCHITECTURE.md) §6. Kurzfassung:
  - `03-architektur.md` ist veraltet (v1.4, Revision 0004).
  - Die ADR-Übersicht führt 0007 als „vorgeschlagen“.
  - README:17 nennt „Live-DB 0009“.
  - Die Testzahlen in README und 00-stand widersprechen sich.
  - Es gibt vier verschiedene Phasenschemata.
- README und bestehende Dokumente wurden in diesem Audit **nicht** geändert, wie im Auftrag festgelegt.

### I-7 Zu wenige Benchmark-Aufgaben (P2)
- Für testing gibt es 1 Aufgabe, für architecture und security keine.
- Programmierfreigaben fehlen deshalb für alle Agenten (siehe [AGENT_SYSTEM.md](AGENT_SYSTEM.md) §8).

### I-8 Kosten je Projekt fehlen (P3)
- Die Projektanweisung fordert Kosten je Projekt.
- Die Daten sind vorhanden, Gruppierung und Endpunkt fehlen (ROADMAP Schritt 8).

## 3. Offene Architekturfragen (Entscheidung durch den Benutzer)

| # | Frage | Vorschlag |
|---|---|---|
| A-1 | Globales `model=opus` gegen Sonnet als Standard-Koordinator | `model: sonnet`, Opus über `/model`, `opusplan` oder den Advisor (Änderung an den globalen Settings, braucht Freigabe) – **erledigt 2026-12-14** (MODEL_ROUTING §2) |
| A-2 | auto-allow + `defaultMode auto`: Freigabegrenzen sind nicht technisch erzwungen | gezielter PreToolUse-Deny-Hook für wenige Muster; auto-allow bleibt (braucht Freigabe; S-2 vorher testen) – **erledigt 2026-12-14** (SECURITY_AND_PERMISSIONS §4) |
| A-3 | Rolle von Sonnet: Orchestrator (Projektanweisung) oder Arbeiter (ADR 0014, CLAUDE.md) | Sonnet als **interaktive Sitzung** = Koordinator; der **AICC-Agent** „Sonnet“ = Arbeiter. Beide Texte entsprechend präzisieren |
| A-4 | Globale CLAUDE.md „Sonnet: einfache Code-Aufgaben“ gegen fehlende Programmierfreigabe | Die Policy gilt; die CLAUDE.md um „nach Benchmark-Freigabe“ ergänzen (globale Datei, braucht Freigabe) – **erledigt 2026-12-14** |
| A-5 | Was ist „unnötige Opus-Nutzung“? | Heuristik aus [MODEL_ROUTING.md](MODEL_ROUTING.md) §5 als Hinweis; Grenzwerte legt der Benutzer fest |
| A-6 | Sitzungen vor und nach `/clear` als eine logische Sitzung? | Getrennt lassen und in der Oberfläche gruppiert anzeigen, falls sich das ableiten lässt [UNBELEGT] |
| A-7 | Liefern http-Hooks bei SessionStart `additionalContext` aus? | Vor Schritt 7 in einer Testsitzung prüfen |
| A-8 | Hebt auto-allow ein `ask` aus PreToolUse wieder auf? | Vor A-2 testen |

## 4. Hinweis zur Prüfung

Die Doku-Auswertung hat den Begriff „bypass-permissions“ gemeldet. Er stammt aus ADR 0014, das ihn für Arbeiter **ausschließt**. Es handelt sich um keinen Befund.
