# ADR 0017 – Benchmark und Freigabestufen je Agent × Kategorie

Status: angenommen (2026-12-08) · Bezug: `04-benchmark-konzept.md`, ADR 0005, Projektanweisung Abschnitt 6

## Kontext

Die Projektanweisung verlangt: keine Delegation ohne nachgewiesene Kompetenz, keine erfundenen Leistungswerte,
Bewertung getrennt nach Kategorien. Bisher gab es nur das Konzept; delegiert wurde nach vorläufigen Rollen.

## Entscheidung

1. **Aufgaben** liegen in `benchmarks/<kategorie>/<id>/` (`task.json`, `prompt.md`, `reference.md`). Statt YAML
   wird JSON verwendet – keine zusätzliche Abhängigkeit. Der Lösungsschlüssel (`expect`/`forbid`, reguläre Ausdrücke)
   geht nie an den Agenten; ein Test belegt für jede Aufgabe, dass die Musterantwort besteht und „weiß nicht“ scheitert.
2. **Durchführung** als echte Aufgabe mit echtem Lauf (gleicher Weg wie im Betrieb). Je Agent läuft immer nur ein
   Benchmark zugleich; die Warteschlange rückt nach jedem Lauf weiter (`RunManager.after_run`) und nach einem Neustart.
   Ein gescheiterter oder nicht startbarer Lauf zählt als Fehlschlag. Die Benchmark-Aufgabe wird über das reguläre
   Qualitätsgate abgeschlossen (Prüfung „Benchmark-Schlüssel“), nie daran vorbei.
3. **Kennzahl** je Agent × Kategorie: bestanden/gesamt mit Wilson-Intervall (95 %). Kein globaler Score.
4. **Freigabestufen** `gesperrt` → `assistierend` → `eigenständig mit Review` → `eigenständig`:
   - Startwert: `assistierend` für Recherche, Log-Analyse, Dokumentation; sonst `gesperrt`.
   - Aufstieg auf `eigenständig mit Review`, wenn die untere Grenze ≥ 0,8 ist (alle Kategorien gleich).
   - Sperre, wenn die obere Grenze < 0,5 ist.
   - Abstufung um eine Stufe, wenn 3 der letzten 10 abgeschlossenen echten Aufgaben der Kategorie gescheitert sind.
   - `eigenständig` vergibt nur der Benutzer. Benutzerfestlegungen haben Vorrang vor der Automatik, nicht aber vor der
     Abstufung wegen gescheiterter echter Aufgaben. Jede Änderung → Ereignis `agent.level_changed` mit Begründung.
5. **Policy**: Die Orchestrator-Delegation (`delegate_task`) lehnt gesperrte Kategorien ab – auch wenn es billiger wäre.
   Zuweisungen durch den Benutzer in der Oberfläche bleiben frei (der Mensch entscheidet).

## Folgen

- Programmierung, Debugging, Architektur, Testentwicklung, Automatisierung und Sonstiges sind für alle Agenten
  zunächst gesperrt, bis ein Benchmark sie freigibt oder der Benutzer sie bewusst freischaltet.
- Erste Fassung: nur Text-Aufgaben (Log-Analyse, Recherche, Dokumentation) für Agenten ohne Arbeitsordner (lokale
  Modelle). Code-Benchmarks mit versteckten Tests im Worktree folgen; erst dann sind Claude-Code-Agenten messbar.
- Der Schlüsselabgleich belegt Schlüsselfakten, nicht Stil oder Vollständigkeit im Detail (Rubrik/Zweitbewertung offen).
- Schwellen sind Startwerte; Änderung nur mit neuer ADR.
