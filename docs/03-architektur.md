# 03 – Architektur

Status: Entwurf v1.5 (14.12.2026: Werkzeuge, Module und Datenbankstand aktualisiert, Rollenmodell nach ADR 0031) · Grundlage für Phase 1–4 · Entscheidungen begründet in `docs/adr/`

## 1. Systemübersicht

```
┌──────────────────────────── Frontend (React + TS + Tailwind) ────────────────────────────┐
│ Dashboard · Agents · Tasks · Team-Kommunikation · Live-Monitor · Usage · Benchmark · …   │
└──────────────▲─────────────────────────────────────────────▲─────────────────────────────┘
               │ REST (/api)                                  │ WebSocket (/ws/events)
┌──────────────┴──────────────────── Backend (FastAPI) ──────┴─────────────────────────────┐
│  API-Schicht  →  Service-Schicht  →  Domäne (Zustandsautomat, Qualitätsgate, Secret-Guard)│
│                         │                                                                 │
│   Orchestrator-Policy ─ route_task: selbst / delegieren / zerlegen / rückfragen (ADR 0018)│
│                         │                                                                 │
│   Runner ─ Prozess-/HTTP-Ausführung, Timeouts, Abbruch, Worktrees, Ressourcen             │
│                         │                                                                 │
│   Adapter: cli │ claude_code │ ollama  (weitere über den allgemeinen CLI-Adapter)        │
│                         │                                                                 │
│   Persistenz: SQLAlchemy → SQLite (WAL) · Alembic-Migrationen · Append-only Event-Log     │
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

Grundsätze: Der Orchestrator ist **ein austauschbares Modul**, kein fest verdrahteter Anbieter. Claude Code ist
anfangs nur der *bevorzugte* verantwortliche Agent – nicht Teil des Kerns.

## 2. Modulstruktur

| Modul | Ordner | Verantwortung | Status |
|---|---|---|---|
| Domäne | `backend/aicc/domain` | Enums, Zustandsautomat, Qualitätsgate, Secret-Guard – ohne DB | ✅ umgesetzt |
| Persistenz | `backend/aicc/db.py`, `models.py`, `migrations/` | Schema, Migrationen, Sessions | ✅ umgesetzt |
| Services | `backend/aicc/services` | Agenten, Aufgaben, Nachrichten, Ereignisse, Verbrauch | ✅ umgesetzt |
| API | `backend/aicc/api` | REST + WebSocket | ✅ umgesetzt |
| Adapter | `backend/aicc/adapters` | Einheitliche Schnittstelle + Katalog | 🟡 Prozess-Adapter (allgemeiner CLI-Adapter) und direkter Adapter (Ollama, ADR 0012); anbieterspezifische folgen |
| Orchestrator-Zugang + MCP-Server | `aicc/services/orchestrator.py`, `aicc/mcp_server.py` | Claude Code legt lokale Agenten an, delegiert, prüft (ADR 0013) | ✅ |
| Runner | `backend/aicc/runner` | Läufe, Prozessbaum-Abbruch, Timeout, Protokolle, Wiederherstellung, Prüfungsausführung (ADR 0009) | ✅ umgesetzt |
| Worktrees und Freigaben | `services/worktrees.py`, `services/approvals.py` | Worktree je Aufgabe, Übernehmen/Verwerfen nur durch den Benutzer (ADR 0015) | ✅ umgesetzt |
| Versuche und Team | `services/attempts.py`, `services/team.py` | Versuchslimits, Abbruch, Wiederholung (ADR 0026–0028); Agent-zu-Agent über Marker (ADR 0019) | ✅ umgesetzt |
| Projekte | `backend/aicc/services/projects.py` | Arbeitsordner (mehrere, `project_paths`), Prüfbefehle, Archivierung (ADR 0029) | ✅ umgesetzt; Git-Anbindung folgt |
| API-Schutz | `backend/aicc/api/security.py` | Host-, Origin-, Header-Prüfung | ✅ umgesetzt |
| Beobachtung | `backend/aicc/services/observe.py`, `hooks_install.py` | Normal gestartete Claude-Code-Sitzungen über HTTP-Hooks (ADR 0010) | ✅ umgesetzt |
| Verbrauch Claude Code | `backend/aicc/services/telemetry.py` | Tokens, geschätzte Kosten, angemeldetes Konto über OpenTelemetry (OTLP/HTTP-JSON), verknüpft über `session.id`/`agent_id` (ADR 0011) | ✅ umgesetzt |
| Konten | `backend/aicc/services/claude_accounts.py` | Konfigurationsordner je Konto, `claude auth status`, Standardkonto (`CLAUDE_CONFIG_DIR`), Starten (ADR 0011) | ✅ umgesetzt, Windows-Teil ungetestet |
| Orchestrator-Policy | `backend/aicc/services/policy.py` | Empfehlung über `route_task`: selbst, delegieren, zerlegen, rückfragen; Modellhinweis und Eskalationsgründe; Speicherung je Sitzung (ADR 0018, 0021, 0030) | ✅ umgesetzt, beratend |
| Benchmark | `services/benchmark.py`, `services/benchmark_code.py`, `benchmarks/` | Text- und Code-Aufgaben, Freigabestufen je Agent × Kategorie (ADR 0017, 0020) | ✅ umgesetzt; Rubrik-Bewertung offen |
| Rollendateien (Entwurf) | `claude-config/agents/` | Rollen research, qa-review, security, testing für Claude-Code-Unteragenten; nicht installiert (ADR 0031) | 🟡 Entwurf |
| Frontend | `frontend/` | Oberfläche (Dashboard, Agenten, Aufgaben, Live Monitor, Claude Code, Usage), Gestaltung „Leitstand“ mit Kontowahlschalter | 🟡 umgesetzt, weitere Bereiche geplant (ADR 0008) |
| Integrationen | – | GitHub, Discord | geplant (Phase 6), noch kein Code |

## 3. Datenbankmodell (Revision 0014; live bis zur Freigabe 0013)

```
agents ─┬─< task_assignments >─┬─ tasks ─┬─< quality_checks
        │                      │         ├─< task_dependencies (task_id, depends_on_id)
        │                      │         ├─< messages (sender/recipient: user|orchestrator|agent|team)
        ├─< usage_records >────┘         └── parent_id → tasks (Teilaufgaben)
        ├─< runs >─────────── tasks (ein Ausführungsversuch: Prozess, PID, Exitcode, Protokolldatei)
        └─ events (append-only; task_id/agent_id als Referenz, ohne FK)
projects ─< tasks.project_id      (Arbeitsordner + Prüfbefehle als Argumentlisten)
observed_sessions ─< observed_agents, observed_tool_calls   (beobachtete Claude-Code-Sitzungen, getrennt vom Rest)
                  └─< observed_api_requests                   (Tokens/Kosten je API-Aufruf aus OpenTelemetry; Summen an Sitzung und Agent)
claude_profiles                                              (Konto = Konfigurationsordner; Bezug zu Sitzungen über die Kontobezeichnung)
projects ─< project_paths                                    (mehrere Arbeitsordner je Projekt, ADR 0029)
tasks ─< task_worktrees, approvals                           (Worktree je Aufgabe, Freigaben des Benutzers, ADR 0015)
agents ─< agent_category_levels, benchmark_runs              (Freigabestufen und Benchmark-Läufe, ADR 0017/0020)
observed_delegations, observed_usage_daily, routing_decisions (Delegationslinien, Tagesverbrauch, route_task-Empfehlungen)
```

- **tasks.version**: optimistische Sperre; jede Änderung verlangt `expected_version` → keine verlorenen Updates,
  Basis für „keine doppelte Ausführung“.
- **tasks.progress = NULL** bedeutet „unbekannt“. Kein Wert wird geraten.
- **tasks.complexity** (Migration 0014): `simple|normal|complex` oder `NULL` = nicht eingestuft. `NULL` gilt bei
  Freigaben als „complex“ (mindestens `review`, ADR 0031 Nachtrag 4d); kein Backfill bestehender Aufgaben.
  REST: `POST /api/tasks` und `PATCH /api/tasks/{id}` nehmen `complexity` an (PATCH mit `null` setzt zurück),
  `GET` liefert es; ungültige Werte → 422. Orchestrator: `delegate_task` (Pflicht), `create_team_task` (optional).
- **task_assignments.reason** ist Pflicht: beantwortet „Warum wurde dieser Agent gewählt?“ dauerhaft.
- **messages**: DB-Constraint erzwingt `sender_kind='agent' ⇔ sender_agent_id gesetzt`. Über die API kann
  nur der Benutzer schreiben; Agentennachrichten entstehen nur im Adapterpfad.
- **usage_records**: Jeder Wert hat eine Herkunftsspalte; DB-Constraint `Wert NULL ⇔ unavailable`.
- **events**: Wird nie verändert; dient als Audit-Log und als Quelle für den Live-Monitor.

Geplant: `artifacts`.

## 4. Agentenadapter-Konzept

`aicc/adapters/base.py` definiert `ProcessAdapter` mit `validate_config()`, `health()`, `plan()` (welcher Prozess mit
welcher Eingabe) und `usage()` (Verbrauch aus der Ausgabe, Standard: nicht verfügbar). Ausführung, Abbruch und
Protokoll übernimmt der Runner (ADR 0009). Jeder Adapter deklariert seine `AdapterCapabilities`; die Oberfläche
zeigt für jede nicht deklarierte Fähigkeit „nicht verfügbar“. Implementiert: allgemeiner CLI-Adapter (`cli`).

Prozessadapter können einen `OutputParser` liefern, der die Rohausgabe in lesbare Zeilen übersetzt und das
Ergebnis (Antwort, Fehler, Verbrauch) ergänzt. Das nutzt der Claude-Code-Adapter (`claude_code`, ADR 0014) für den
`stream-json`-Ereignisstrom. Seine Werkzeuge ergeben sich aus den Berechtigungen des Agenten, alles andere verweigert
`dontAsk`, MCP-Werkzeuge sind entfernt.

Schreibende Agenten arbeiten in Git-Projekten in einem eigenen Worktree je Aufgabe (`services/worktrees.py`).
Übernehmen und Verwerfen laufen über Freigaben (`services/approvals.py`), über die nur der Benutzer entscheidet
(ADR 0015). Für den Alltag liefert das Backend die gebaute Oberfläche selbst aus. `python -m aicc desktop` öffnet
sie als App-Fenster auf dem gewählten Monitor, gestartet von `AI Command Center.exe` bzw. dem Autostart
(ADR 0016).

Daneben gibt es `DirectAdapter` für Agenten, die nicht als Prozess laufen. Er hat `execute(request, on_line, cancel)`
und gibt ein `DirectOutcome` mit Text, Dauer und Verbrauch zurück. Implementiert ist der Ollama-Adapter (`ollama`,
ADR 0012): HTTP an die lokale Ollama-API, Tokens laut Ollama, ohne Berechtigungen und ohne Arbeitsordner. Adapter mit
`uses_local_gpu` laufen über eine Warteschlange (`AICC_LOCAL_MODEL_PARALLEL`, Standard 1). Der Katalog
(`GET /api/adapters`) nennt je Typ die nötige Berechtigung (`required_permission`).

Regeln:
1. Nur offiziell dokumentierte Schnittstellen. Keine Session-Dateien lesen, keine Tokens extrahieren.
2. Adapter speichern keine Secrets. Zugangsdaten verwaltet die jeweilige CLI selbst bzw. der Windows-Credential-Store.
3. Jeder Adapter hat Kontrakttests gegen aufgezeichnete, echte Ausgaben der installierten Version.
4. Ein Adapter darf nie ein Ergebnis erfinden: kein Output ⇒ `success=False` mit Fehlerbeschreibung.

## 5. Kommunikationsmodell

- Jede Nachricht gehört zu genau einer Aufgabe (`task_id`), hat Absender, Empfänger, Typ, Inhalt, Artefakte, Status.
- Typen: instruction, question, answer, finding, result, handover, status, note.
- Status `stored` = gespeichert; `delivered` setzt ausschließlich ein Adapter, der die Nachricht nachweislich
  an den Empfänger übergeben hat.
- Agent → Agent (ADR 0019): im gemeinsamen Aufgabenbereich (`create_team_task`, `delegate_task(parent=…)`) über
  Marker in der Antwort (`FRAGE an …`, `ANTWORT an …`, `ERKENNTNIS:`). Das System stellt sie nach dem Lauf zu und
  startet höchstens 6 automatische Folgeläufe je Oberaufgabe.
- **Claude Code als Orchestrator (ADR 0013):** Der MCP-Server `aicc` (stdio, `python -m aicc mcp`) gibt Claude Code
  diese Werkzeuge:
  - `status`, `list_local_models`, `create_local_agent`
  - `route_task` (Empfehlung, ADR 0018/0030), `delegate_task`, `get_task`, `send_message`, `start_run`, `review_task`
  - `create_team_task` (ADR 0019), `request_approval`

  Er spricht das Backend unter `/api/orchestrator/*` mit dem lokalen Token an. Alle Aktionen laufen als Akteur
  „orchestrator“ durch Ereignisprotokoll und Qualitätsgate. Claude Code darf nur lokale Modelle ohne Rechte
  anlegen. Hook-Meldungen dieser Werkzeuge ergeben die Delegationslinien im Agentennetz
  (`observed_delegations`). Empfehlungen von `route_task` werden in `routing_decisions` gespeichert; die
  Hook-Meldung ordnet sie Sitzung und Agent zu (ohne Fremdschlüssel, überdauert das Aufräumen alter Sitzungen;
  offene Fragen nur als Anzahl, ADR 0030). Das Projekt ist privat, daher keine Freigabe nötig (O-2).
- Projektzuordnung beobachteter Sitzungen (ADR 0029, `observe.match_project`): beim Lesen berechnet – zuerst über
  `task_worktrees`, dann tiefster passender Ordner eines aktiven Projekts; archivierte Projekte ordnen nichts zu.
  Beobachtete Sitzungen bleiben observe-only.
- AICC-Arbeiter haben keine MCP-Werkzeuge und können nicht weiterdelegieren (ADR 0014). Einen Echtzeit-Dialog
  innerhalb eines Laufs gibt es nicht; jede Rückfrage kostet einen weiteren Lauf (ADR 0019).
- Kontext-Weitergabe: Ein Agent erhält nur Aufgabenbeschreibung, relevante Nachrichten und referenzierte Artefakte –
  keine kompletten Verläufe.

## 6. Aufgabenmodell

Status und erlaubte Übergänge (`domain/task_state.py`):

```
new ──► planned ──► assigned ──► in_progress ──► in_review ──► succeeded
 │        ▲  │         ▲  │          │  ▲  │          │
 │        │  ▼         │  ▼          ▼  │  ▼          ▼
 └──► waiting ◄────────┘  └─────── blocked   waiting   in_progress (Nacharbeit)
failed ──► planned (neuer Versuch)      cancelled: aus jedem nicht-terminalen Status
failed ──► cancelled (nur mit Begründung ≥ 3 Zeichen, nicht für Benchmark-Aufgaben; zählt weiter als Fehlschlag, ADR 0027)
```

Versuchslimits (ADR 0028, `services/attempts.py`): je Arbeitsrunde höchstens 3 Runner-Versuche; eine Runde beginnt
neu nach einer Review-Ablehnung (`in_review → in_progress`) oder nach `failed → planned`. Zeitüberschreitungen lokaler
Modelle ohne Arbeitsordner werden automatisch mit demselben Agenten wiederholt (`run.retry`); andere Fehler nicht.
Höchstens 3 Review-Ablehnungen; die dritte setzt die Aufgabe auf `failed`.

- `succeeded` ist nur aus `in_review` erreichbar und nur, wenn das Qualitätsgate besteht.
- `failed`, `cancelled`, `blocked` verlangen eine Begründung.
- `in_progress` verlangt einen verantwortlichen Agenten und erfolgreich abgeschlossene Abhängigkeiten.
- Verantwortlicher Agent kann nur vor Beginn oder nach Pausieren (`waiting`) gewechselt werden.

## 7. Berechtigungsmodell

Berechtigungen je AICC-Agent (gespeichert und auditiert; der Claude-Code-Adapter leitet daraus die erlaubten
Werkzeuge ab, `TOOLS_BY_PERMISSION`):

`fs.read`, `fs.write`, `fs.create`, `fs.delete`, `exec.tests`, `exec.shell`, `git.read`, `git.commit`, `git.push`,
`git.destructive`, `net.access`, `project.cross`

- Effektive Rechte eines Laufs = Agentenrechte ∩ Aufgabenbedarf ∩ Projektgrenzen.
- Umgesetzte Freigaben des Benutzers: `worktree.merge`, `worktree.discard` (ADR 0015). Weitere freigabepflichtige
  Aktionen (`git.destructive`, `git.push` auf Hauptzweige, Sicherheitskonfiguration, Releases, Deployments,
  Veröffentlichungen) führt kein Agent des Command Centers aus.
- Umsetzung über die nativen Permission-Mechanismen der CLIs (z. B. erlaubte Werkzeuge/Befehle), plus isolierte
  Worktrees. Das Command Center erweitert nie Rechte über eine Nachricht.
- Discord und künftiger Fernzugriff nutzen dieselbe serverseitige Prüfung.

**Rollenmodell (ADR 0031).** Maßgeblich für Rechte ist allein das Freigabesystem: Freigabestufen je Agent ×
Kategorie (ADR 0017/0020), Agentenberechtigungen und Freigaben des Benutzers.

- **Typ A – Claude-Code-Unteragenten** (Rollendateien in `claude-config/agents/`, Entwurf, nicht installiert):
  Arbeit des Koordinators (ADR 0030), höchstens die Rechte der Sitzung. `tools:` ist Pflicht und schränkt nur ein;
  andere Schlüssel als `name`, `description`, `tools`, `model` sind verboten. qa-review und security nur `Read`,
  `Grep`, `Glob`. Einheitliches Ergebnisformat: ERGEBNIS, ANNAHMEN, OFFEN, BELEGE, VERTRAUEN.
  Geprüft durch `backend/tests/test_role_files.py`.
- **Typ B – AICC-Arbeiter** über `delegate_task`: Werkzeuge aus den Agentenberechtigungen, kein MCP,
  `bypassPermissions` und `auto` ausgeschlossen (ADR 0014); gesperrte Kategorien werden abgelehnt (ADR 0017).
  Die Mindeststufe (hohes/kritisches Risiko oder „complex“ → `review`) erzwingt `release.ensure_release` bei
  Delegation, Zuweisung und jedem Laufstart; `delegate_task` verlangt `risk_level` und `complexity` (ADR 0031).
  Die Komplexität wird gespeichert (Migration 0014); nicht eingestufte Aufgaben gelten als „complex“.
- Sonnet koordiniert, Opus nur mit Eskalationsgrund; lokale Modelle zuerst, wenn sie eine ausreichende Freigabe
  haben. Externe Claude-Code-Sitzungen bleiben observe-only.

## 8. Qualitätsgate

Umgesetzt in `domain/task_state.py::evaluate_gate`:

1. Dokumentiertes Ergebnis vorhanden.
2. Alle verpflichtenden Prüfungen `passed` (`skipped` zählt als nicht bestanden).
3. Mindestanzahl bestandener Pflichtprüfungen nach Risiko: low 0 · medium 1 · high 1 · critical 2.
4. Alle Abhängigkeiten erfolgreich.

Jede Prüfung speichert, **wer** das Ergebnis gemeldet hat (user / system / agent). Der Runner führt die
Prüfbefehle des Projekts selbst aus (`POST /api/tasks/{id}/checks/run`); vom Benutzer gemeldete Ergebnisse bleiben
als solche erkennbar. Für Risiko `high/critical` wird zusätzlich ein unabhängiges Review durch einen
anderen Agenten als den Bearbeiter verlangt (Phase 4).

## 9. Echtzeit und Wiederherstellung

- Ereignisse werden in derselben Transaktion wie die Änderung gespeichert und **erst nach Commit** verteilt.
- WebSocket-Clients können mit `after_id` verpasste Ereignisse nachladen; bei Überlauf erhalten sie ein Signal.
- Nach Neustart werden alle Agenten auf „offline“ gesetzt (kein veralteter „beschäftigt“-Status), offene `runs`
  werden „unterbrochen“, ihre Aufgaben `blocked` mit Grund – nie automatisch `succeeded`.

## 10. Sicherheit (bereits umgesetzt)

- Backend lauscht nur auf Loopback; Fernzugriff wird ohne Authentifizierung abgelehnt.
- Secret-Guard lehnt Eingaben mit erkannten Secrets ab (Agentenkonfiguration, Aufgaben, Nachrichten, Prüfdetails).
- Strukturierte JSON-Logs mit Redaktion.
- CORS nur für das lokale Frontend.
- Schutz vor fremden Webseiten: Host-Prüfung, Pflicht-Header `X-AICC-Client` für schreibende Anfragen,
  WebSocket-Origin-Prüfung.
- Agentenprozesse nur mit Berechtigung `exec.shell`, ohne Shell, mit Zeitlimit; Ausgabe wird auf Secrets bereinigt.
