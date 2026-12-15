# PHASE 2 – Globaler Claude-Orchestrator: Prüfung und Umsetzungsplan

Stand 14.12.2026. Ergänzt [ROADMAP.md](ROADMAP.md), ersetzt sie nicht. Fakten: [CURRENT_STATE.md](CURRENT_STATE.md).
Kennzeichnung wie dort: `[Code: datei:zeile]`, `[UNBELEGT]`.

## 1. Ergebnis der Architekturprüfung

| Bereich | Vorhanden | Lücke für Phase 2 |
|---|---|---|
| MCP-Server `aicc` | 10 Werkzeuge, global geladen, Server-Anweisungen gehen in jede Sitzung [Code: mcp_server.py:103] | Die Anweisungen beschreiben nur den Ablauf der Delegation, nicht wann Unteragenten, Opus oder lokale Modelle zum Einsatz kommen |
| `route_task` | `policy.recommend`: self/delegate/decompose/ask, nach Stufe, Wilson-Grenze, Korrekturquote, Kosten und Laufzeit [Code: services/policy.py:105] | Kein Modellhinweis, keine Eskalationsgründe, keine Rolle; die Entscheidung wird **nicht gespeichert** [Code: api/routes.py:943] |
| Agentenverwaltung | 4 AICC-Agenten (3 Ollama, 1 Claude Code „Sonnet“), Modell je Agent | Keine Rollen. `~/.claude/agents/` ist leer |
| Benchmark und Freigaben | ADR 0017/0020/0021, durchgesetzt in `delegate_task` | Für programming, debugging, testing und architecture hat **kein** Agent eine Freigabe; testing hat 1 Aufgabe, architecture und security keine |
| Läufe | Versuche, Abbruch, Wiederholung, Limits (ADR 0026–0028), `MAX_PARALLEL_RUNS=2`, GPU-Slot 1 | – |
| Sitzungserfassung | Hooks → `ObservedSession`, `ObservedAgent` (Unteragenten mit `agent_type`), `ObservedDelegation` | Keine Projekt-Spalte (nur `cwd`, Zuordnung über `match_project` [Code: services/observe.py:594]) |
| Token und Kosten | OTEL `api_request` je Anfrage mit `model`, `query_source` und **`agent_id` des Unteragenten** [Code: services/telemetry.py:273-292]; Tageswerte (ADR 0023) | Keine Gruppierung je Projekt; kein Modellwechsel-Verlauf (ableitbar aus `ObservedApiRequest.model`) |
| Modellkonfiguration | Global `model=sonnet`, `advisorModel=opus` (MODEL_ROUTING §2) | Keine Regeln, wann eskaliert wird (nur Vorschlag in MODEL_ROUTING §3) |
| Schutz | Schutz-Hook (PreToolUse-deny) aktiv, auto-allow aktiv, Freigaben für Worktree-Merge | – |

**Veraltete Doku (nebenbei gefunden):**
- OPEN_ISSUES I-5: Der Arbeitsstand ist mit `2a6b8f5` committet.
- I-1/I-2 und ROADMAP Schritt 2: `a4f2135` hat Shutdown und Runner-Bereinigung samt Tests (`test_ws_shutdown.py`, `test_runner_shutdown.py`) geändert.

Beides ist in Etappe 1 abgeglichen (OPEN_ISSUES, ROADMAP).

## 2. Kernbefund: zwei Arten von Agenten

Das Ziel „Analysiere und behebe den Fehler im Backend“ mit parallelen Agenten lässt sich **heute nur mit den Unteragenten von Claude Code** (Agent-Werkzeug, Modell je Aufruf oder je Definition) erreichen. Die AICC-Arbeiter haben keine Freigabe für Programmierung.

| | A: Unteragenten in der Sitzung | B: AICC-Arbeiter (`delegate_task`) |
|---|---|---|
| Laufen | im Prozess der Sitzung, parallel | als eigener Lauf (Ollama, Claude Code im Worktree) |
| Modelle | haiku, sonnet, opus | gemma3, qwen3, qwen3.5, sonnet |
| Rechte | die der Sitzung, einschränkbar über `tools:` | ADR 0014: kein MCP, `dontAsk`, Worktree |
| Qualitätsnachweis | keiner (Urteil des Koordinators) | Benchmark, Stufe, Korrekturquote (ADR 0017/0020) |
| Kosten | gemessen je `agent_id` (OTEL) | gemessen (`UsageRecord`), Ollama 0 |
| Erfasst | `ObservedAgent` | `Task`, `Run`, `ObservedDelegation` |

**Entschieden (ADR 0030, Benutzer 2026-12-14):**
- Unteragenten der Art A gelten als **„selbst erledigen“** des Koordinators. Sie sind keine Delegation im Sinne von ADR 0017.
- Der Koordinator prüft jedes Ergebnis selbst (Diff, Tests), wie heute.
- ADR 0017 gilt unverändert für B.
- Bedingungen:
  - Rollen, die nur lesen (Review, Security, Research), bekommen nur lesende Werkzeuge.
  - Der Schutz-Hook gilt auch für Unteragenten [UNBELEGT: in Etappe 4 nachweisen].

Ohne diese Entscheidung bleiben die Rollen Backend, Frontend und Database ohne Wirkung.

## 3. Rollen: Abbildung auf Vorhandenes

Es entstehen keine neuen AICC-Agentenprozesse. Rollen sind Definitionen von Unteragenten (Markdown mit `model:` und `tools:`) oder Kategorien für `route_task`.

| Rolle | Mechanismus | Modell | Werkzeuge | Kategorie |
|---|---|---|---|---|
| Backend | Unteragent (neu) | sonnet | lesen, bearbeiten, Bash | programming |
| Frontend | Unteragent (neu) | sonnet | lesen, bearbeiten, Bash | programming |
| Database | Unteragent (neu) | sonnet → opus bei Migrationen mit Datenrisiko | lesen, bearbeiten, Bash; **nie** Live-DB migrieren | programming |
| Testing | Unteragent (neu) | sonnet | lesen, bearbeiten, Bash | testing |
| Performance | Unteragent (neu) | sonnet | lesen, Bash | debugging |
| Review | Unteragent (neu) | opus | **nur lesen** | – (bleibt Koordinator-Verantwortung) |
| Security | Unteragent (neu) | opus | **nur lesen** | – |
| Research | **vorhanden**: `Explore` bzw. lokales Modell über `delegate_task` (Freigabe research ASSISTED) | haiku/sonnet bzw. qwen | lesen | research |

Logs, Doku, Zusammenfassungen und Commit-Texte laufen weiter über B, also über die lokalen Modelle mit Freigabe.

## 4. Modellverteilung (Regeln für `route_task`)

`policy.recommend` liefert zusätzlich zwei Felder:
- `model_hint`: `local`, `haiku`, `sonnet` oder `opus`
- `escalation_reasons`: Liste der Gründe

Die Regeln sind deterministisch und folgen MODEL_ROUTING §3:

| Bedingung | model_hint |
|---|---|
| Ein lokaler Agent mit Freigabe ist geeignet (`decision=delegate`, lokal) | local |
| Kategorie architecture, `risk` high oder critical (Sicherheit läuft über `risk`, es gibt keine Kategorie security), oder `complexity=complex` mit debugging | opus (+ Grund) |
| sonst | sonnet |

Mechanische Teilaufgaben (suchen, Tests laufen lassen) bekommen `haiku`. Das steht als Text in den MCP-Anweisungen, `route_task` legt es nicht fest.

Opus wird auf drei Wegen eingesetzt:
- als Advisor (vorhanden),
- als Unteragent mit `model: opus` (Review, Security und Analyse),
- als Sitzungsmodell nur über `/model`; das tut der Benutzer selbst.

Nach der Entscheidung durch Opus geht die Umsetzung an Sonnet zurück.

## 5. Etappen

Jede Etappe endet mit grünem `scripts/check.ps1`, aktualisierter Doku und einem Commit.

| # | Etappe | Inhalt | Freigabe |
|---|---|---|---|
| 1 | Doku-Abgleich + ADR 0030 | I-1/I-2/I-5 als erledigt kennzeichnen; ADR 0030 (Unteragenten = selbst erledigen, Rollen, Modellregeln) | ADR-Inhalt: **ja** (Abschnitt 2) |
| 2 | `route_task`: Modellhinweis ✅ | `model_hint`, `escalation_reasons` in `policy.recommend`; Unit-Tests je Regel; MCP-Beschreibung angepasst. `role` entfällt: Die Kategorie programming deckt Backend, Frontend und Database ab, eine Rolle ließe sich nicht eindeutig ableiten | nein |
| 3 | Routing-Entscheidungen erfassen ✅ | Tabelle `routing_decisions` (Migration 0013): `/route` speichert jede Empfehlung (Eingaben, Entscheidung, model_hint, Gründe, empfohlener Agent; offene Fragen nur als Anzahl) und gibt `routing_id` zurück; die Hook-Meldung von `route_task` ordnet Sitzung und Agent zu. Lesen: `GET /api/orchestrator/routing-decisions` | Migration nur auf Test-DB; Live-DB: seit ADR 0032 nur ausdrücklich mit `python -m aicc migrate --target <rev>`; der Start migriert nicht, er verweigert bei abweichender Revision |
| 4 | Koordinator-Protokoll + Rollen-Definitionen | Die MCP-Server-Anweisungen werden zum Koordinator-Protokoll: wann selbst, wann ein Unteragent, wann parallel, wann Opus, wann lokal; „kleine Aufgaben ohne Agenten“. Rollen-Dateien unter `claude-config/agents/` im Repository. Installationsskript nach dem Muster von `install-claude-hooks.ps1`. Nachweis in einer Testsitzung: Der Schutz-Hook greift auch im Unteragenten | Installation nach `~/.claude/agents/`: **ja** (globale Einstellung; der Benutzer führt sie aus) |
| 5 | Kosten je Projekt, Modell, Agent | Gruppierung über die Projektzuordnung je Sitzung. Modellwechsel je Sitzung aus `ObservedApiRequest`. Kosten je Unteragent/Rolle aus `ObservedAgent`. Endpunkte in `/api/observe/usage` | nein |
| 6 | Dashboard „Orchestrierung“ | Auf der Seite Claude Code, Sitzungsdetail: Modell und Wechsel, aktive Unteragenten/Rollen mit Tokens und Kosten, Delegationen mit Fortschritt (aus den Teilaufgaben abgeleitet), Routing-Entscheidungen mit Eskalationsgründen, fehlgeschlagene Aufgaben und Läufe | nein |
| 7 | Benchmark erweitern | Aufgaben für testing (+2), debugging, programming nachlegen, damit der Arbeiter „Sonnet“ eine Programmierfreigabe nach ADR 0017 erreichen kann | Stufe AUTONOMOUS: nur der Benutzer |
| 8 | Globale CLAUDE.md kürzen | Verweis auf das Koordinator-Protokoll im MCP-Server statt eigener Regeln (eine Quelle) | **ja** (globale Datei) |

Bewusst nicht enthalten:
- **ROADMAP Schritt 4** (`start_source`, `display_name`, `client_kind`): Das Ziel von Phase 2 hängt nicht davon ab.
- **Modell je Aufgabe für AICC-Arbeiter:** Opus eskaliert über Unteragenten. Die Modellwahl der AICC-Arbeiter (B) bleibt durch den Benchmark abgesichert.
- **Automatische Synthese durch das Backend:** Zusammenführen und Review bleiben beim Koordinator (AGENT_SYSTEM §5).

## 6. Sicherheit (unverändert)

- auto-allow und der Schutz-Hook bleiben unverändert.
- Freigaben für Live-Migrationen, Force-Push, Releases, Deployments, endgültiges Löschen und globale Einstellungen bleiben bestehen.
- Rollen bekommen höchstens die Rechte der Sitzung. Lesende Rollen bekommen weniger.
- AICC-Arbeiter behalten ADR 0014 (keine MCP-Werkzeuge, keine Weiterdelegation).

## 7. Offene Punkte

- **[UNBELEGT]** Ob PreToolUse-Hooks (Schutz-Hook) auch Werkzeugaufrufe von Unteragenten erfassen. Nachweis in Etappe 4, **vor** der Installation der schreibenden Rollen.
- Wie zuverlässig Sonnet als Koordinator das Protokoll befolgt, ist erst nach einigen echten Sitzungen messbar: aus den Daten von Etappe 3 und 6 (Anteil der Aufgaben mit `route_task`, Opus-Anteil).
