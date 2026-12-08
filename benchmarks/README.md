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
