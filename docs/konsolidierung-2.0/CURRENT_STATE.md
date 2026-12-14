# CURRENT_STATE – Ist-Stand AI Command Center (Audit 14.12.2026)

Grundlage ist der Code im Arbeitsverzeichnis. Er schließt die 50 noch nicht committeten Änderungen ein, deren letzter Commit `a4f2135` ist. Wo Doku und Code sich widersprechen, gilt der Code.

**Kennzeichnung:**
- `[Code: datei:zeile]` ist im Code belegt (Pfade relativ zu `backend/aicc/`, sonst angegeben).
- `[Doku]` steht nur in der Dokumentation.
- `[UNBELEGT]` ist Vermutung oder ungeprüft.

## 1. Betriebszustand (bestätigt vom Benutzer, 14.12.2026)

**Datenbank:**
- Live-DB `backend/data/aicc.db`: Schema-Revision **0012**.
- `integrity_check` ok, Fremdschlüssel ok, 22 Tabellen, 32.959 Zeilen vor der Migration.
- Sicherung: `backend/data/backups/aicc-vor-0010-20261214-145904.db`.

**Backend:**
- `GET /api/health` meldet `{"status":"ok","schema_revision":"0012","desktop":true}`.
- Läuft im Desktop-Modus, neu gestartet nach der Migration.

**Nicht geprüft:** die Tray-Oberfläche nach der Migration.

## 2. Komponenten

| Komponente | Technik | Ort |
|---|---|---|
| Backend | FastAPI, uvicorn 0.56, SQLAlchemy 2, Alembic, SQLite WAL (`busy_timeout=5000`) | `backend/aicc/` [Code: db.py:44] |
| Frontend | React 19, Vite, Tailwind 4, Vitest; ein WebSocket mit Revisionszähler | `frontend/src/` |
| Desktop/Tray | C#-Launcher mit NotifyIcon, Mutex `AiccLauncherTray`, Health-Abfrage alle 3 s, Beenden über `POST /api/system/shutdown` | `tools/launcher/AiccLauncher.cs` |
| MCP-Server `aicc` | stdio; spricht per HTTP mit 127.0.0.1:8765 | `mcp_server.py` |
| Beobachtung | Claude-Code-Hooks (Typ http) → `/api/observe/claude-code`; OTLP → `/api/otel/v1/logs` | `routes.py:534`, `routes.py:673` |
| Skripte | setup, start, check, init-git, build-exe, install-autostart, install-claude-hooks | `scripts/` |

## 3. Vorhandene Funktionen

### 3.1 Aufgaben, Qualität, Freigaben
- Aufgaben mit Kategorie, Risiko, Priorität, Oberaufgabe und Projekt, über einen Zustandsautomaten [Code: domain/task_state.py:16].
  - SUCCEEDED ist nur aus IN_REVIEW erreichbar.
  - FAILED führt nur nach PLANNED oder nach CANCELLED; CANCELLED braucht eine Begründung von mindestens 3 Zeichen (ADR 0027).
- Qualitätsgate `evaluate_gate` [Code: domain/task_state.py:74]. Es verlangt ein Ergebnis, alle Pflichtprüfungen PASSED und erledigte Abhängigkeiten. Mindestzahl bestandener Prüfungen je Risiko: low 0, medium 1, high 1, critical 2.
- Versuchslimits [Code: services/attempts.py:16-17]:
  - `MAX_RUN_ATTEMPTS=3` je Runde, `MAX_REVIEW_REJECTIONS=3`.
  - Automatische Wiederholung nur bei TIMED_OUT, nur für lokale Direktadapter ohne Arbeitsordner und nie für Benchmark-Aufgaben.
- Freigaben (approvals) gibt es nur für `worktree.merge` und `worktree.discard`. Entscheiden kann nur die Benutzer-API [Code: routes.py:442-458].
- Ein Git-Worktree je schreibender Aufgabe, Branch `aicc/<titel>-<id>` (ADR 0015).

### 3.2 Agenten und Adapter
- **Adapter** `claude_code`, `ollama`, `cli` (`adapters/registry.py`).
- **Claude Code als Agent:**
  - Druckmodus mit stream-json; `permission_mode` ∈ {dontAsk (Standard), acceptEdits, plan, default} [Code: adapters/claude_code.py:116].
  - Keine MCP-Werkzeuge (`--disallowedTools mcp__*`).
  - Optional `--model`, `--max-turns`, `--max-budget-usd`.
  - Das Modell wird **je Agent** festgelegt, nicht je Aufgabe.
- **Ollama:** Direktadapter über `/api/chat`, ohne Dateizugriff, GPU-Warteschlange `LOCAL_MODEL_PARALLEL=1`.
- **Angelegte Agenten** (Status vom 14.12.):
  - Gemma 4B schnell (gemma3:4b)
  - Qwen lokal (qwen3:8b)
  - Qwen3.5 9B lokal (qwen3.5:9b)
  - Sonnet (claude_code, Modell sonnet)

  Alle sind bereit. **Keiner hat eine Freigabe für programming.**
- Health-Recheck der Agenten läuft periodisch (`AGENT_HEALTH_INTERVAL_S=60`).

### 3.3 Runner
- **Start und Parallelität:**
  - Höchstens ein aktiver Lauf je Aufgabe (DB-Constraint `uq_runs_task_id_active`, Migration 0010).
  - `max_parallel_runs=2`.
- **Zeitlimits:** Prozess-Timeout standardmäßig 1800 s. Der Claude-Code-Adapter nutzt 3600 s, Ollama 900 s.
- **Prozess beenden:** über den ganzen Prozessbaum mit `taskkill /PID /T /F` bzw. `killpg` [Code: runner/process.py:68].
- **`shutdown(timeout=15.0)`** [Code: runner/manager.py:417-439]:
  - Löst die Abbruch-Events aus und wartet mit einer gemeinsamen Frist.
  - Läufe, die danach noch aktiv sind, bleiben als „running“ stehen.
  - `recover_on_startup` setzt sie beim nächsten Start auf INTERRUPTED [Code: runner/manager.py:375].

### 3.4 Benchmark und Policy
- **Benchmark:** 14 Aufgaben in 6 Kategorien. Code-Aufgaben werden mit versteckten Tests und Mutanten geprüft.
- **Stufen** LOCKED < ASSISTED < REVIEW < AUTONOMOUS:
  - Bewertung über das Wilson-Intervall.
  - Herabstufung bei mindestens 3 Fehlschlägen unter den letzten 10 Läufen oder bei einer Korrekturquote über 30 % (ADR 0017, 0020).
  - AUTONOMOUS vergibt nur der Benutzer.
- **`route_task` → `policy.recommend`** [Code: services/policy.py:105]:
  - Mögliche Entscheidungen: self, delegate, decompose, ask.
  - Benötigte Stufe [Code: policy.py:33]: high oder complex verlangt REVIEW, sonst ASSISTED.
  - Unter gleich guten Kandidaten (`QUALITY_TOLERANCE=0.05`, policy.py:28) entscheiden Kosten und Median-Laufzeit (ADR 0021).
- **Team-Aufgaben:**
  - `create_team_task` plus `delegate_task(parent=…)` (ADR 0019).
  - Marker `FRAGE an`, `ANTWORT an`, `ERKENNTNIS`.
  - Höchstens 6 automatische Folgeläufe.

### 3.5 Beobachtung von Claude-Code-Sitzungen
- **Erfassung:** Hooks für 12 Ereignisse (`hooks_install.py:36`).
  - Primärschlüssel ist die `session_id` aus dem Hook.
  - Zugeordnet werden Konto (Konfigurationsordner), Modell, `permission_mode`, `cwd` und Projekt (`match_project`, observe.py:594).
- **Was davon gespeichert wird:**
  - `permission_mode` wird nur als Text gespeichert [Code: observe.py:162-163].
  - Ein Titel wird nur übernommen, wenn der Hook `session_title` mitschickt [Code: observe.py:164-165].
  - Die SessionStart-`source` landet nur in `status_detail` [Code: observe.py:361].
- **Abgeleiteter Zustand** (ADR 0025): exists, active, request, inference, ended, stale. Er wird bei jeder Abfrage berechnet, nicht gespeichert.
- **Ende erkennen:** Prozess und TCP-Tabelle unter Windows, sonst Heartbeat-Timeout von 120 min (ADR 0022).
- **Verbrauch** kommt über OTLP:
  - Tokens (input, output, cache read, cache creation) und Kosten in USD-Mikro, laut Claude Code geschätzt.
  - Gespeichert je Sitzung, je Sub-Agent (`ObservedAgent`), je API-Anfrage mit `model` und `query_source` (`ObservedApiRequest`) sowie je Tag, Konto und Modell (`ObservedUsageDay`, ADR 0023).
- **Delegationen:** Eine Sitzung wird mit ihren Command-Center-Aufgaben verknüpft (`ObservedDelegation`).

### 3.6 Konten und Verbrauch
- **Konten:** Kontoprofil = Label plus `CLAUDE_CONFIG_DIR`. Prüfung über `claude auth status` (zwischengespeichert für 60 s). Profile lassen sich anlegen, löschen, aktivieren, starten, einrichten und abbauen.
- **Verbrauch der Command-Center-Läufe:** `UsageRecord` mit Qualitätsstufe je Messwert (ADR 0004).
- **Verbrauchsseite:**
  - Gruppiert nach Tag, Konto, Modell, Command-Center-Lauf und Agent, auch mit dem Zeitraum „Gesamt“.
  - **Keine** Gruppierung nach Projekt.

### 3.7 Frontend-Seiten
- Dashboard, Agenten, Aufgaben samt Detailansicht (Läufe, Worktree), Projekte, Monitor, Netz (Agentennetz)
- Claude Code (Sitzungen, Konten, je Modell, Agenten, Verlauf, API-Aufrufe)
- Verbrauch, Benchmark

### 3.8 Sicherheit
- **Netz und API-Schutz:**
  - Nur Loopback; ein Host außerhalb von Loopback nur mit `ALLOW_REMOTE`.
  - `LocalOnlyMiddleware` prüft Host und Origin und verlangt den Header `X-AICC-Client` bei schreibenden Methoden [Code: api/security.py:28-58].
- **Tokens:** Hook- und Orchestrator-Endpunkte prüfen ein Token. Die Benutzer-API hat keine Authentifizierung.
- **Secret-Guard:** `ensure_no_secret` lehnt Eingaben mit Secrets ab.

## 4. Globale Claude-Code-Konfiguration (nur gelesen, keine Werte von Secrets)

**`~/.claude/settings.json`:**
- **Modell:** `model=opus`, `advisorModel=opus`, `autoCompactWindow=150000`.
- **Berechtigungen:**
  - `permissions.defaultMode=auto`, `blockReadsOutsideWorkingDirectories=true`, keine Allow-, Deny- oder Ask-Regeln.
  - `skipDangerousModePermissionPrompt=true`.
- **Hooks:** 12 Ereignisse, Typ http, Ziel `http://127.0.0.1:8765/api/observe/claude-code`.
- **Telemetrie:** über OTEL-Umgebungsvariablen. Der Header enthält ein Token; er wurde nicht gelesen.

**Plugins (aktiviert):**
- playwright, token-saver, superpowers, ponytail
- **auto-allow 1.0.0:** ein PermissionRequest-Hook, Matcher `.*`, antwortet immer `behavior: allow`.
  - Laut verbindlicher Entscheidung des Benutzers bleibt er dauerhaft aktiv.

**Sonstiges:**
- `~/.claude/agents/` ist leer.
- Globale MCP-Server: nur `aicc`.
- Es gibt keine `claude_desktop_config.json`.
- Das Projekt hat keinen Ordner `.claude/`.

## 5. Nicht vorhanden (im Code geprüft)

**Sitzungen:**
- Sitzungen benennen oder umbenennen; eigene Sitzungs-IDs oder -Namen des AICC.
- Ein eigenes Feld für SessionStart-`source` (startup/resume/clear/compact/fork).

**Erkennung von Berechtigungsmodus und Plugins:**
- Erkennung von Auto-Accept oder auto-allow. Das Plugin ist für die AICC-Hooks unsichtbar; nur `permission_mode` ist sichtbar.

**Modell-Routing:**
- Modellwahl je Aufgabe und automatische Eskalation Sonnet → Opus.
- `policy` wählt Agenten, keine Modelle.

**Kosten:**
- Kosten je Projekt (Daten wären über `cwd` und Projektzuordnung ableitbar, eine Gruppierung gibt es nicht).
- Eigene Preistabelle.
- Erkennung „unnötiger Opus-Nutzung“.

**Integrationen:**
- Integration von Claude Desktop (Chat) oder claude.ai.
- Spezialisierte Agentenrollen: Research, Testing, Review, Database, Backend, Frontend, Security.

## 6. Bekannte Probleme

Details stehen in [OPEN_ISSUES.md](OPEN_ISSUES.md).

1. `POST /api/system/shutdown` kann hängen. Der graceful shutdown von uvicorn hat keine Zeitgrenze, deshalb wird `runner.shutdown()` nicht erreicht.
2. `test_websocket_backlog_skips_to_newest` ist instabil (flaky).
3. Die Tray-Oberfläche ist nach der Migration ungeprüft.
4. Die Dokumentation widerspricht sich in mehreren Punkten (siehe [ARCHITECTURE.md](ARCHITECTURE.md) §6).
