# CLAUDE.md – Arbeitsregeln für KI-Agenten in diesem Repository

Die vollständige, verbindliche Projektanweisung liegt im claude.ai-Projekt „AI CommandCenter“.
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

## Organisation
Falls das Projekt dienstlich (petaFuel) genutzt wird: keine personenbezogenen oder vertraulichen Firmendaten,
keine Infrastrukturdetails; neue KI-Tools und MCP-Server nur nach Freigabe und Inventar-Eintrag.
