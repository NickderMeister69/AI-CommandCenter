# CLAUDE.md – Arbeitsregeln für KI-Agenten in diesem Repository

Die vollständige, verbindliche Projektanweisung liegt im claude.ai-Projekt „AI CommandCenter“ und lokal in
`AI_Command_Center_Projektanweisung_und_Master_Prompts.txt` (Stand 08.12.2026, Teil 1 Projektanweisung,
Teil 2/3 Master-Prompts). Bei neuen Aufgaben dort nachlesen.
Dies ist die operative Kurzfassung für die Arbeit im Code. Bei Widerspruch gilt die Projektanweisung.

## Grundsatz
Quality First – Efficiency Second. Keine Qualitätsreduzierung für Token-, Kosten- oder Zeitersparnis.

## Bevor du etwas änderst
1. `README.md`, `docs/00-stand-und-naechste-schritte.md`, `docs/03-architektur.md` und die betroffenen ADRs lesen.
2. Vorhandenen Code untersuchen; funktionierende Komponenten erhalten.
3. Bei Architekturkonflikten, destruktiven oder irreversiblen Aktionen: zuerst den Benutzer fragen.

## Nicht verhandelbar
- Keine erfundenen APIs, Flags, Leistungswerte, Tokenzahlen oder Kosten.
- Keine simulierte Agentenkommunikation, die als echt erscheint (ADR 0004). Mock-Daten nur klar gekennzeichnet und nie im Produktivpfad.
- Keine Nutzung oder Manipulation interner Anmeldesitzungen von Anbietern.
- Keine Secrets in Code, Logs, Tests, Commits. Testwerte künstlich erzeugen (z. B. `"ghp_" + "x" * 30`).
- Tests nie entfernen oder abschwächen, um grün zu werden.
- Das Qualitätsgate (`domain/task_state.py`) nicht umgehen oder aufweichen ohne neue ADR.
- Jede Schemaänderung = neue Alembic-Migration; `test_migrations_match_models` muss grün bleiben.

## Prüfungen vor jedem Commit
Alles auf einmal: `scripts/check.ps1` (Exitcode 0 nur wenn alles grün). Einzeln:
```
cd backend;  uv run pytest; uv run ruff check .; uv run ruff format --check .; uv run mypy
cd frontend; npm run typecheck; npm run lint; npm test; npm run build
```
Alle grün → committen und pushen. Eine rot → kein Commit; Fehler beheben.

## Git
- Aussagekräftige Commit-Nachrichten auf Deutsch, Präfix nach Bereich (z. B. `backend:`, `docs:`).
- Keine `Co-Authored-By`-Zeile für Claude – als Autor erscheint nur der Benutzer.
- Keine destruktiven Git-Operationen, Releases, Veröffentlichungen oder Deployments ohne ausdrückliche Freigabe.
- README bei jeder relevanten Änderung mit aktualisieren.

## Git-Repository
- Eigenes Repository im Projektordner, `origin` = `https://github.com/NickderMeister69/AI-CommandCenter`, Branch `main`.
  Vor jedem Git-Befehl `git rev-parse --show-toplevel` prüfen – nie ein Repository oberhalb des Projektordners nutzen.
- „Committen“ heißt: `scripts/check.ps1` grün → Commit → `git push`.
- Ordner `Claude outputs/` (Screenshots) nicht committen ohne Rückfrage – das Repository ist öffentlich.

## Agenten im Command Center (Delegation über die MCP-Werkzeuge `aicc`)
Vor dem Verteilen `route_task` fragen (ADR 0018), dann `delegate_task` → `get_task` → `review_task`; Ergebnis immer selbst prüfen:
- **Gemma 4B schnell** (gemma3:4b): Zusammenfassen, Umformulieren, Übersetzen, Commit-Nachrichten.
- **Qwen3.5 9B lokal** (qwen3.5:9b): Dokumentation, kleinere Code-Änderungen, Analysen, Routine.
- **Qwen lokal** (qwen3:8b): Log- und Fehlermeldungsanalyse.
- **Sonnet** (Claude Code): einfache Code-Aufgaben nach entsprechender Benchmark-Freigabe, direkt im Projekt (Worktree, Übernahme nur nach Freigabe).
- Architektur, schwierige Fehlersuche und Reviews: selbst erledigen.
Lokale Modelle können keine Dateien lesen – den nötigen Kontext in die Aufgabe schreiben. Hardware: RTX 4060 (8 GB).
Diese Rollen sind **vorläufig** (je ein Funktionstest, 08.12.2026): Laut Projektanweisung keine Delegation ohne
nachgewiesene Kompetenz – komplexe Programmierung erst nach Benchmark (Phase 4) an andere Agenten geben.
Durchgesetzt (ADR 0017, 0031): `delegate_task` verlangt `risk_level` und `complexity` und lehnt gesperrte Kategorien
sowie zu niedrige Stufen ab (hohes/kritisches Risiko oder „complex“ → mindestens `review`, simple/normal → `assisted`).
Die Komplexität wird gespeichert (Migration 0014; Datei liegt vor, live erst nach Freigabe). Aufgaben ohne Einstufung
(`NULL`) gelten weiter als „complex“, außerhalb von Benchmarks also `review`; `status` zeigt je Agent die `freigaben`.
Stufen und Erfolgsquoten: Seite „Benchmark“ bzw. `GET /api/benchmark/profiles`.
Orchestrator ist die laufende Claude-Code-Sitzung (mit `aicc`-Werkzeugen); der Agent „Sonnet“ ist ein Arbeiter ohne
MCP-Werkzeuge (ADR 0014) und kann selbst nicht weiterdelegieren.

## Offene Punkte laut Projektanweisung (Abgleich 08.12.2026)
- Agent-zu-Agent-Kommunikation steht (ADR 0019, `create_team_task` + `delegate_task(parent=…)`); offen: belegen,
  wie zuverlässig die Modelle die Marker nutzen.
- Benchmark: Text- und Code-Aufgaben (versteckte Tests, Mutanten) stehen (ADR 0017); die Korrekturquote setzt die
  Stufe herab (ADR 0020); offen: Rubrik-Bewertung.
- Orchestrator-Policy: Empfehlung über `route_task` (ADR 0018); Kosten/Laufzeit entscheiden unter gleich
  geeigneten Agenten (ADR 0021).

## Organisation
Falls das Projekt dienstlich (petaFuel) genutzt wird: keine personenbezogenen oder vertraulichen Firmendaten,
keine Infrastrukturdetails; neue KI-Tools und MCP-Server nur nach Freigabe und Inventar-Eintrag.
