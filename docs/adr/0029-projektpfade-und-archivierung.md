# ADR 0029 – Mehrere Projektordner, Archivierung und Sitzungszuordnung (R9)

Status: angenommen (2026-12-14) · Bezug: ADR 0004, ADR 0017 (Benchmark), ADR 0026 (Migration 0010) · Migration 0011, 0012

## Kontext

Bisher hatte ein Projekt genau einen Ordner (`projects.path`). Zwei Projekte konnten denselben Ordner tragen, es gab
keinen Projektstatus, und Benchmark-Projekte erschienen zwischen den echten Projekten. Beobachtete Claude-Code-Sitzungen
ließen sich keinem Projekt zuordnen. Sitzungen in Worktrees liegen außerhalb des Projektordners.

## Entscheidung

1. **Mehrere Ordner je Projekt.** Die neue Tabelle `project_paths` (`id`, `project_id`, `path`, `path_key`,
   `is_primary`) nimmt alle Ordner eines Projekts auf. `projects.path` bleibt der primäre Ordner und damit
   rückwärtskompatibel für alle bisherigen Leser (Runner, Worktrees, Prüfbefehle, Startordner). Ein
   `before_flush`-Listener (`models._sync_primary_path`) hält `projects.path` und den primären Eintrag in
   `project_paths` in jeder Sitzung synchron, auch wenn der Pfad über PATCH geändert wird.
2. **Ein Ordner gehört zu höchstens einem Projekt.** `path_key` ist in der Datenbank eindeutig (Unique-Index),
   außerdem gibt es höchstens einen primären Eintrag je Projekt (partieller Unique-Index). Archivierte Projekte
   behalten ihre Ordner, der Ordner bleibt also belegt. Verschachtelte Projekte (ein Projekt in einem Unterordner
   eines anderen) sind erlaubt.
3. **Normalisierung** (`domain/paths.path_key`): Präfixe `\\?\` und `\\?\UNC\` entfernen, `.` und `..` auflösen,
   Schrägstriche vereinheitlichen, abschließende Trenner entfernen, Groß-/Kleinschreibung angleichen (immer nach
   Windows-Regeln über `ntpath`, auch unter Linux).
   Rein textuell, ohne Dateisystemzugriff, damit Migration und Anwendung dasselbe Ergebnis liefern. Die Migration
   enthält eine eingefrorene Kopie der Funktion; ein Test sichert die Gleichheit.
4. **Zusätzliche Ordner** müssen absolute, existierende Verzeichnisse sein (422 sonst). Den primären Ordner entfernt
   man nicht über `DELETE …/paths/{id}` (409), sondern ändert ihn über PATCH; ein zusätzlicher Ordner kann so zum
   primären werden.
5. **Archivierung.** `projects.status` ist `active` oder `archived` (`POST /api/projects/{id}/archive` bzw.
   `/reactivate`, Ereignisse werden protokolliert). Archivieren mit laufendem Lauf → 409. Ein archiviertes Projekt
   erhält keine neuen Aufgaben (auch nicht über den Orchestrator), keine verschobenen Aufgaben und keine neuen Läufe.
   Bestehende Aufgaben bleiben lesbar und bearbeitbar. Archivierte Projekte stehen nicht in den erlaubten
   Startordnern der Claude-Konten.
6. **Benchmark-Ausnahme (eng).** Benchmark-Projekte werden archiviert angelegt. Nur der Benchmark-Dienst legt dort
   Aufgaben an (`allow_archived_project=True`, kein API-Parameter). Der Runner startet in einem archivierten Projekt
   nur, wenn der Benchmark-Dienst selbst startet (`start_run(..., benchmark=True)`, kein API-Parameter) und zur
   Aufgabe eine `BenchmarkRun`-Zeile existiert (`attempts.is_benchmark_task`). Benutzer- und Orchestrator-API
   bleiben auch für Benchmark-Aufgaben gesperrt. Normale Aufgaben in
   diesen Projekten bleiben gesperrt; das ist getestet.
   Nachtrag (Migration 0012): Arbeitsprojekte des Benchmarks tragen `projects.benchmark = true`, gesetzt beim
   Anlegen im selben Speichervorgang wie der Status „archiviert“. Die Spalte ist nur lesbar (kein Feld in
   `ProjectCreate`/`ProjectUpdate`); `reactivate` lehnt solche Projekte mit 409 ab, die Oberfläche blendet die
   Schaltfläche aus. Ein Benutzerprojekt mit dem Namen eines Benchmark-Arbeitsprojekts wird nicht übernommen
   (409). Die Kennzeichnung ersetzt den Status nicht, sie sperrt nur die Reaktivierung.
   Altdaten: 0012 kennzeichnet Projekte, deren Aufgaben ausschließlich Benchmark-Aufgaben sind (mindestens eine
   mit Benchmark-Durchgang, keine andere), und archiviert sie sofort (0011 hatte alle Projekte auf „aktiv“
   gesetzt). Gemischte Projekte bleiben unmarkiert und aktiv, damit ein Benutzerprojekt reaktivierbar bleibt.
   Das Zurückstufen entfernt nur die Spalte; der Status „archiviert“ bleibt stehen.
7. **Zuordnung beobachteter Sitzungen** (`observe.match_project`, beim Lesen berechnet, nicht gespeichert):
   zuerst über `task_worktrees` (Sitzungsordner im Worktree einer Aufgabe → Projekt der Aufgabe), dann über den
   tiefsten passenden Projektordner aller aktiven Projekte. Archivierte Projekte ordnen nichts zu; solche Sitzungen
   erscheinen unter „Nicht zugeordnet“. Beobachtete Sitzungen bleiben observe-only: Es entstehen keine Agenten und
   keine Läufe.
8. **`repo_url`** (optional): nur `https://`, `http://`, `ssh://`, `git://` oder `git@host:pfad`, ohne Zugangsdaten und ohne
   Secrets (422 sonst).
9. **R10/R11** sind nur vorgedacht: `project_paths` und `status` lassen Platz für Repository-Anbindung und weitere
   Zuordnungsquellen, ohne dass diese hier umgesetzt werden.

## Migration 0011

`down_revision = 0010`. Vor jeder Änderung liest die Migration alle Projekte, berechnet `path_key` und bricht bei
doppelten Ordnern mit einer Fehlermeldung ab, die die betroffenen Projekte nennt. Dann ändert sie nichts (Revision
bleibt 0010). Ohne Konflikt: Spalten `status` (Standard `active`) und `repo_url`, Tabelle `project_paths`, je Projekt
ein primärer Eintrag. Downgrade entfernt Tabelle und Spalten wieder. Getestet auf temporären SQLite-Datenbanken
(Upgrade, Downgrade, erneutes Upgrade, Konfliktabbruch, verschachtelte Projekte).

## Migration 0012

`down_revision = 0011`. Neue Spalte `projects.benchmark` (Standard `0`). Bestehende Projekte mit einer Aufgabe,
zu der eine `benchmark_runs`-Zeile gehört, werden auf `1` gesetzt, nicht über den Namen. Downgrade entfernt
die Spalte. Getestet auf einer temporären SQLite-Datenbank (Upgrade von 0011, Downgrade).

## Alternativen

- Pfade als JSON-Liste in `projects`: keine Eindeutigkeit durch die Datenbank möglich.
- `projects.path` entfernen: bricht alle bisherigen Leser; abgelehnt.
- Normalisierung mit `os.path.realpath`: hängt vom Dateisystem ab, Migration und Anwendung könnten auseinanderlaufen.
- Benchmark-Projekte über ein eigenes Kennzeichen ausblenden statt archivieren: zweiter Sonderweg neben dem Status.
  (Das Kennzeichen aus Migration 0012 ist etwas anderes: Es ersetzt den Status nicht, sondern sperrt nur die
  Reaktivierung der ohnehin archivierten Arbeitsprojekte.)
- Sitzungszuordnung speichern: veraltet bei jeder Pfadänderung; Berechnen beim Lesen ist billig genug.

## Konsequenzen

- Ein zweites Projekt auf einem bereits belegten Ordner wird abgelehnt (409), auch wenn das andere archiviert ist.
- Der nächste reguläre Backend-Start führt Migration 0010, 0011 und 0012 automatisch aus. Bestehen dann doppelte
  Projektordner, startet das Backend nicht, bis sie bereinigt sind.
- Die Normalisierung kennt keine symbolischen Links oder Junctions; zwei Schreibweisen desselben Ordners über einen
  Link gelten als verschiedene Ordner.
