# ADR 0015 – Git-Worktree je schreibender Aufgabe, Freigaben für kritische Aktionen

**Status:** angenommen, 08.12.2026
**Ergänzt:** ADR 0009 (Ausführungsschicht), ADR 0005 (Qualitätsgate), ADR 0014 (Claude Code als Agent)

## Kontext
Seit ADR 0014 kann Claude Code als Agent Dateien ändern. Laut Projektanweisung (§11, §15) dürfen Agenten bei
paralleler Codearbeit nicht unkontrolliert dieselben Dateien verändern. Zusammenführungen müssen kontrolliert
erfolgen, und kritische Aktionen brauchen eine ausdrückliche Freigabe.

## Entscheidung
1. **Worktree je Aufgabe.** Ein eigener Worktree entsteht, wenn alle drei Bedingungen erfüllt sind:
   - Der Agent hat ein Schreibrecht (`fs.write`, `fs.create`, `fs.delete`, `exec.shell` oder `git.commit`).
   - Der Projektordner liegt in einem Git-Repository mit mindestens einem Commit.
   - Das Projekt hat `use_worktrees` eingeschaltet (Standard: an).

   Dann legt das System beim ersten Lauf an:
   - einen Branch `aicc/<titel>-<aufgaben-id>` (`git worktree add -b …` auf dem aktuellen `HEAD`)
   - einen Ordner unter `AICC_WORKTREES_DIR` (Standard `backend/data/worktrees/<aufgaben-id>`)

   Liegt das Projekt in einem Unterordner des Repositorys, wird derselbe Unterordner im Worktree genutzt.
   Weitere Läufe und die Projektprüfungen laufen dort. Lesende Agenten und Projekte ohne Git arbeiten wie bisher
   direkt im Projektordner.
2. **Ansehen:** `GET /api/tasks/{id}/worktree` liefert Branch, Zielbranch, geänderte Dateien und Commits.
   `GET …/worktree/diff` liefert den Diff gegen den Ausgangsstand, inklusive einer Liste neuer Dateien.
3. **Übernehmen und Verwerfen sind kritische Aktionen** (`approvals`):
   - Anfragen dürfen der Benutzer und Claude Code. Claude Code nutzt dafür das MCP-Werkzeug `request_approval`
     bzw. `POST /api/orchestrator/tasks/{id}/approvals`.
   - **Entscheiden kann nur der Benutzer** (`POST /api/approvals/{id}/decide`). Diese Route gibt es im
     Orchestrator-Zugang nicht.
   - Die Aktion läuft erst bei der Freigabe. Scheitert sie, steht der Grund an der Freigabe und nichts wird
     halb verändert.
4. **Übernehmen** setzt eine erfolgreich abgeschlossene Aufgabe voraus (Qualitätsgate bestanden). Ablauf:
   - offene Änderungen im Worktree committen (`aicc: <titel>`, Git-Identität des Benutzers, keine Co-Autor-Zeile)
   - prüfen, dass der Projektordner keine nicht committeten Änderungen an versionierten Dateien hat
   - `git merge --no-ff` in den aktuellen Branch des Projekts; bei Konflikten `git merge --abort` und Meldung der
     betroffenen Dateien
   - Worktree entfernen, Branch löschen
5. **Verwerfen** entfernt Worktree und Branch. Danach kann in dieser Aufgabe nicht mehr weitergearbeitet werden,
   sondern nur in einer neuen Aufgabe.
6. Alle Git-Aufrufe laufen als feste Argumentlisten ohne Shell, mit `GIT_TERMINAL_PROMPT=0`. Jeder Schritt landet
   im Ereignisprotokoll: `worktree.created`, `approval.requested`, `approval.decided`, `worktree.merged` bzw.
   `worktree.discarded`.

## Alternativen
- **Kopie des Projektordners statt Worktree:** Langsamer, ohne Git-Historie und mit schwierigem Zusammenführen.
  Verworfen.
- **Agent committet und merged selbst (`git.push`/`git.destructive`):** Widerspricht dem Freigabegebot. Verworfen.
- **Rebase statt Merge:** Würde die Historie umschreiben. Der Merge-Commit macht die Übernahme sichtbar.

## Konsequenzen
- Schreibende Agenten können den Projektstand nie direkt verändern. Was sie tun, ist vor der Übernahme als Diff
  sichtbar.
- Zwei Aufgaben können parallel am selben Projekt arbeiten. Konflikte zeigen sich erst beim Übernehmen und werden
  dann gemeldet, nicht automatisch gelöst.
- Getestet mit echtem Git: Ablauf, Konflikt, verschmutzter Projektordner, Unterordner, Ablehnung und Verwerfen.
