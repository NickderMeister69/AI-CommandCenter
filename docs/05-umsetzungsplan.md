# 05 – Umsetzungsplan

Reihenfolge nach Vorgabe: Fundament → erster echter Agent → Kommunikation → Benchmark/Qualität → Dashboard →
weitere Integrationen. Jede Phase endet erst, wenn ihre Abnahmekriterien **tatsächlich** geprüft sind.

## Offene Punkte (vor Phase 2 zu klären)

| Nr. | Frage | Warum wichtig |
|---|---|---|
| O-1 | ✅ geklärt (08.12.2026): Das Command Center läuft auf dem **Heim-PC**. | – |
| O-2 | ✅ geklärt (08.12.2026): **rein privat**. Die petaFuel-Freigaben für Agenten/MCP-Server betreffen das Projekt nicht. | – |
| O-3 | Wo liegt der Agentbus (Pfad/Repository)? Ordnerfreigabe oder Kopie nötig | Analyse vor Integration |
| O-4 | GitHub-Repository: Name, privat/öffentlich, Remote-URL | Commit & Push nach grünen Tests |
| O-5 | Welche Abos/Modelle sind verfügbar (Claude-Plan, OpenAI-Plan, lokale Modelle)? | Kosten-Kennzeichnung, Benchmark-Auswahl |
| O-6 | Python unter Windows installiert? (Inventur zeigt es) | Backend-Laufzeit |

## Phase 1 – Fundament

**Ziel:** lauffähiger, getesteter Kern mit minimaler Oberfläche; noch kein echter Agent.

| | |
|---|---|
| Module | Domäne, Persistenz, Services, API, WebSocket, Frontend-Grundgerüst |
| Schritte | 1a ✅ Backend-Kern (Agenten, Aufgaben, Zuweisung mit Begründung, Zustandsautomat, Qualitätsgate, Nachrichten, Ereignisse, Verbrauch mit Herkunft, Secret-Guard, Migrationen) · 1b ⏳ Inventur unter Windows ausführen und auswerten (Skript bereit) · 1c ⏳ Prüfungen unter Windows (`scripts/check.ps1` bereit) · 1d ⏳ Git-Repository + erster Commit (`scripts/init-git.ps1` bereit) · 1e ✅ Frontend (Vite + React + TS + Tailwind): Dashboard, Agent Manager, Task Manager mit Detail, Live Monitor, Usage & Economy; klare Kennzeichnung „kein Adapter verbunden“ |
| Abhängigkeiten | O-6 (Python), O-4 (für Push) |
| Tests | Backend: pytest (78 ✅, Linux, Py 3.10 + 3.12), ruff, mypy strict ✅ · Frontend: Vitest (14 ✅), tsc, ESLint, Build ✅ · Browser-Durchlauf „Agent registrieren → Aufgabe anlegen → zuweisen → Status → Gate-Ablehnung → Nachricht → Live-Ereignisse“ gegen echtes Backend ✅ (manuell ausgelöst; als automatisierter E2E-Test noch offen) |
| Abnahme | Backend und Frontend starten unter Windows mit je einem Befehl; Agent registrieren, Aufgabe erstellen, zuweisen, Status verfolgen, Nachricht speichern, Ergebnis anzeigen, Ereignisse live sehen |
| Risiken | Windows-Pfade/Encoding; SQLite-Datei im OneDrive-Ordner (nicht empfohlen) |

## Phase 2a – Ausführungsschicht ✅ (08.12.2026)

Projekte (Arbeitsordner, Prüfbefehle), Läufe als echte Prozesse (Live-Ausgabe, Timeout, Abbruch des Prozessbaums,
Protokolldatei, Wiederherstellung nach Neustart), allgemeiner CLI-Adapter, automatische Prüfungen, API-Schutz gegen
fremde Webseiten, Migration 0002 mit Datenerhalt. Siehe ADR 0009. Getestet mit echten Prozessen (Linux);
Windows-Abnahme offen (`06-zuhause-erledigen.md`).

## Phase 2b – Erster anbieterspezifischer Agent (Claude Code)

**Ziel:** Claude Code führt eine Aufgabe über das Command Center aus; Ergebnis, Aktivität und Verbrauch sind echt.

| | |
|---|---|
| Module | `adapters/claude_code.py`, Tabellen `approvals`, `worktrees` |
| Schritte | ✅ Adapter für Print-Modus mit Ereignisstrom (Tool-Aufrufe live) · ✅ Verbrauch aus dem Abschlussereignis mit Kennzeichnung · ✅ Berechtigungen → `--tools`/`--allowedTools`/`dontAsk` (ADR 0014) · ✅ Git-Worktree je schreibender Aufgabe · ✅ Freigabeworkflow für kritische Aktionen (ADR 0015) |
| Abhängigkeiten | Phase 1, O-1, O-2, installierte Claude-Code-CLI |
| Tests | Kontrakttests mit aufgezeichneten echten Ausgaben; Runner-Tests (Timeout, Abbruch, Absturz); ein manuell ausgelöster Live-Test gegen die echte CLI (nicht in CI) |
| Abnahme | Aufgabe „Fixture-Bug beheben“ läuft durch; Live-Monitor zeigt echte Tool-Aufrufe; Abbruch funktioniert; Neustart während eines Laufs führt zu `blocked`, nie zu `succeeded` |
| Risiken | R-1, R-3, Abo- vs. API-Kosten (Kennzeichnung) |

## Phase 3 – Zweiter Agent und echte Zusammenarbeit

**Ziel:** zwei Agenten arbeiten an einer Aufgabe; Nachrichten laufen ohne manuelles Kopieren.

| | |
|---|---|
| Stand 08.12.2026 (v0.8.0) | ✅ Ollama-Adapter (ADR 0012) · ✅ MCP-Server `aicc`: Claude Code legt lokale Agenten an, delegiert, sendet Nachrichten, prüft (ADR 0013) · ✅ Delegationslinien im Agentennetz · ⏳ Abnahme mit echtem Ollama und echtem Claude Code auf dem Heim-PC · ⏳ Agentbus-Analyse |
| Module | zweiter Adapter (Ollama ✅; Kiro CLI oder Codex), MCP-Server des Command Centers ✅, Mailbox, Agentbus-Analyse |
| Schritte | Agentbus analysieren (Code, MCP-Konfig, Start, Fehlerbild) und Entscheidung „weiterverwenden/anbinden/ersetzen“ als ADR · MCP-Server mit Werkzeugen `read_inbox`, `post_message`, `report_finding`, `submit_result`, authentifiziert je Lauf · Orchestrator übergibt Nachrichten beim nächsten Lauf · Teilaufgaben |
| Abhängigkeiten | Phase 2, O-3 (O-2 geklärt: privat) |
| Tests | Integrationstest mit zwei echten Agenten an einer Log-Analyse-Aufgabe; Tests, dass Agent A nicht als Agent B schreiben kann |
| Abnahme | Szenario aus Projektanweisung §7 (Performanceproblem) läuft mit realen Agenten durch, vollständig nachvollziehbar |
| Risiken | R-4 (Prompt-Injection zwischen Agenten), Zustellsemantik |

## Phase 4 – Benchmark, Qualitätsgate, Orchestrator-Policy

**Ziel:** Delegation basiert auf gemessener Leistung je Kategorie.

| | |
|---|---|
| Module | `benchmark/`, `benchmarks/`, `orchestrator/`, deterministische Prüfungen im Runner |
| Schritte | Benchmark-Harness nach `04-benchmark-konzept.md` · 2–3 Aufgaben je Kategorie · Runner führt pytest/ruff/mypy/Build/Secret-Scan selbst aus · Leistungsprofile mit Konfidenzintervallen · Policy: selbst / delegieren / zerlegen / parallel / rückfragen, mit gespeicherter Begründung · unabhängiges Review bei hohem Risiko · Abstufung bei schlechter Leistung |
| Abhängigkeiten | Phase 2 + 3 |
| Tests | Policy-Unit-Tests (gesperrte Kategorie wird nie delegiert, auch wenn billiger); Reproduzierbarkeit des Benchmarks |
| Abnahme | Benchmarkbericht mit realen Werten je Agent × Kategorie; Delegationsentscheidungen im UI begründet sichtbar |
| Risiken | geringe Stichproben → konservative Freigabe |

## Phase 5 – Dashboard und Live-Monitoring

Dashboard, Live-Monitor, Agentendetail, Usage & Economy, Benchmark-Ansicht. Jede Anzeige aus Backend-Daten; fehlende
Daten werden als „nicht verfügbar“ dargestellt. Abnahme: Barrierefreiheitsprüfung, E2E-Tests, keine Mock-Daten im
Produktivpfad.

## Phase 6 – Weitere Integrationen und Automatisierung

Codex, OpenCode, Ollama (✅ seit v0.8.0, inkl. GPU-Warteschlange; RAM-/VRAM-Prüfung folgt), GitHub (Commits, PRs, Branches/Worktrees), Discord
(serverseitige Rechteprüfung), Workflow-Engine und visueller Builder, Memory & Knowledge, abgesicherter Fernzugriff.
Jede Integration einzeln getestet und freigegeben.
