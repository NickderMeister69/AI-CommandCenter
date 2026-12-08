# Benchmark-Aufgaben

Feste, synthetische Aufgaben je Kategorie (keine Firmen- oder Kundendaten). Konzept: `docs/04-benchmark-konzept.md`.

```
benchmarks/<kategorie>/<id>/
  task.json      Titel, Kategorie, Schwierigkeit, Lösungsschlüssel (expect/forbid als reguläre Ausdrücke)
  prompt.md      exakt der Text, den der Agent erhält
  reference.md   Musterantwort – nur für den Test, dass der Schlüssel erfüllbar ist; geht nie an den Agenten
```

- `expect`: Liste `{label, any: [regex, …]}` – jeder Eintrag muss zutreffen (ohne Groß-/Kleinschreibung).
- `forbid`: gleiche Form – kein Eintrag darf zutreffen (z. B. ein typischer Fehlschluss).
- Prüfung ist objektiv, aber grob: sie belegt Schlüsselfakten, nicht Stil oder Vollständigkeit im Detail.
- Änderungen an Prompt oder Schlüssel ändern den Fingerabdruck; alte Ergebnisse bleiben ihrer Fassung zugeordnet.

## Code-Aufgaben (`"kind": "code"`)

```
benchmarks/<kategorie>/<id>/
  task.json      kind "code", target (Datei, die der Agent liefert), check "tests" | "mutants",
                 optional protected (Dateien, die unverändert bleiben müssen), module (bei "mutants")
  prompt.md      Aufgabentext
  fixture/       Ausgangszustand – Agenten ohne Arbeitsordner bekommen ihn im Aufgabentext,
                 Agenten mit Arbeitsordner (Claude Code) in einem eigenen, vor jedem Lauf zurückgesetzten Ordner
  hidden_tests/  versteckte pytest-Tests (check "tests") – gehen nie an den Agenten
  mutants/       fehlerhafte Fassungen von `module` (check "mutants") – die Tests des Agenten müssen alle erkennen
  reference/     Musterlösung (Pfade wie im fixture) – nur für den Selbsttest
```

- Prüfung in einem frischen Temp-Ordner: fixture kopieren, Ergebnis des Agenten einsetzen (Datei aus dem
  Arbeitsordner oder letzter Python-Codeblock der Antwort), dann pytest mit 60 s Zeitlimit.
- `tests`: bestanden, wenn alle versteckten und sichtbaren Tests grün sind und keine geschützte Datei verändert wurde.
- `mutants`: bestanden, wenn die Tests am korrekten Code grün sind und jede Mutante mindestens einen Test rot macht.
- Achtung: Dabei läuft vom Agenten erzeugter Code – ohne die Umgebungsvariablen des Command Centers, aber ohne
  weitere Abschottung. Nur synthetische Aufgaben verwenden.
