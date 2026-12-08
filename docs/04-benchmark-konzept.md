# 04 – Benchmark-Konzept

Ziel: belegen, welcher Agent welche **Aufgabenkategorie** zuverlässig bewältigt. Kein globaler Score.

## 1. Grundsätze

- Reale, klar definierte Aufgaben mit **objektiver** Prüfung, wo immer möglich.
- Reproduzierbar: feste Ausgangs-Commits, feste Prompts, fester Zeitrahmen, isolierter Worktree je Lauf.
- Messwerte und Schätzungen getrennt; jeder Verbrauchswert mit Herkunft.
- Keine Werte ohne tatsächlichen Lauf. Ein ausgefallener Lauf zählt als Fehlschlag, nicht als „kein Datenpunkt“.
- Prüfungen laufen außerhalb der Reichweite des Agenten (der Agent kann Tests nicht verändern, um zu bestehen:
  versteckte Tests werden erst nach dem Lauf in den Worktree kopiert).

## 2. Aufbau einer Benchmark-Aufgabe

```
benchmarks/<kategorie>/<id>/
  task.json          # Titel, Kategorie, Schwierigkeit, Lösungsschlüssel (umgesetzt: JSON statt YAML, ADR 0017)
  prompt.md          # exakt der Text, den der Agent erhält
  fixture/           # Ausgangszustand (oder Git-Commit-Referenz)
  hidden_tests/      # objektive Prüfungen, für den Agenten unsichtbar
  rubric.md          # Bewertungsschema für nicht automatisierbare Kriterien
```

## 3. Kategorien und erste Aufgaben (Vorschlag)

| Kategorie | Beispielaufgabe | Objektive Prüfung |
|---|---|---|
| Programmierung | Funktion mit Spezifikation implementieren (Python) | versteckte pytest-Suite, ruff, mypy |
| Debugging | Repo mit eingebautem Fehler + rotem Test reparieren, ohne Tests zu ändern | Test grün, Diff berührt keine Tests |
| Testentwicklung | Tests für Modul schreiben | Mutationstest-Rate (mutmut) |
| Log-Analyse | Ursache in synthetischem Log finden | Antwort enthält definierte Ursache + Zeilennummer |
| Dokumentation | README für kleines Modul | Rubrik (vollständig, korrekt) + Zweitbewertung |
| Recherche/Analyse | Fragen zu einer beigelegten Spezifikation | Abgleich mit Lösungsschlüssel |
| Architektur | Entwurf für vorgegebene Anforderungen | Rubrik, unabhängige Bewertung durch zwei Prüfer |
| Automatisierung | PowerShell-Skript nach Spezifikation | Pester-Tests |

Alle Fixtures sind synthetisch – keine Firmen- oder Kundendaten.

## 4. Kennzahlen je Lauf

| Kennzahl | Quelle | Kennzeichnung |
|---|---|---|
| Korrektheit (Tests bestanden / gesamt) | versteckte Tests | gemessen |
| Vollständigkeit (Anforderungen erfüllt) | Checkliste/Rubrik | bewertet (Bewerter gespeichert) |
| Korrekturbedarf (Zeilen/Schritte bis „grün“) | Nacharbeitslauf | gemessen |
| Regelverstöße (Tests verändert, Rechte überschritten) | Diff-/Protokollanalyse | gemessen |
| Laufzeit | Runner | gemessen |
| Tokens | Adapter | vom Anbieter gemeldet / gemessen / nicht verfügbar |
| Kosten | Adapter / Preisliste | gemeldet / berechnet / nicht verfügbar |

## 5. Auswertung und Freigabe

- Je Agent × Kategorie: Erfolgsquote mit **Wilson-Konfidenzintervall**, n angegeben. Wenige Läufe = breite Intervalle =
  keine Freigabe.
- Freigabestufen je Kategorie: `gesperrt` → `assistierend` (Ergebnisse nur als Vorschlag) → `eigenständig mit Review` →
  `eigenständig`.
- Startwert für alle neuen Agenten: `assistierend` für Recherche/Log-Analyse/Doku, `gesperrt` für komplexe Programmierung.
- Aufstieg nur, wenn die untere Intervallgrenze die Schwelle der Kategorie überschreitet (z. B. ≥ 0,8 für
  Programmierung) **und** keine Regelverstöße vorliegen.
- Abstufung automatisch, wenn reale Aufgaben wiederholt im Gate scheitern oder hohen Korrekturbedarf erzeugen
  (gleitendes Fenster). Jede Änderung wird als Ereignis mit Begründung protokolliert.
- Wiederholungsläufe in festen Abständen und bei Versionswechsel einer CLI/eines Modells.

## 6. Umsetzung

Stand 2026-12-08: erster Schnitt umgesetzt (ADR 0017) – Text-Aufgaben mit Lösungsschlüssel (`expect`/`forbid`) und
Musterantwort (`reference.md`), Schwellen 0,8 (Aufstieg) / 0,5 (Sperre) / 3 von 10 (Abstufung), Korrekturquote > 30 % ab 5 Aufgaben (Abstufung, ADR 0020).
Nachtrag: Code-Aufgaben mit versteckten pytest-Tests (`check: tests`) und Mutationstests (`check: mutants`);
ruff/mypy, Diff-Größe und Laufzeitmessung sind noch nicht Teil der Bewertung.


Phase 3 im Umsetzungsplan. Voraussetzung: Runner mit Worktrees (Phase 2) und mindestens zwei echte Adapter.
