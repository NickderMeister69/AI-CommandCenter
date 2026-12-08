# ADR 0021 – Kosten und Laufzeit in der Orchestrator-Policy

Status: angenommen (2026-12-08) · Bezug: ADR 0018, Projektanweisung „Quality First – Efficiency Second“

## Kontext

ADR 0018 hat Kosten und Laufzeit als offenen Faktor der Verteilung offengelassen. Gemessen werden beide schon je Lauf
(`usage_records`):
- Lokale Modelle: Kosten 0 € (keine API-Kosten, Strom nicht eingerechnet), Dauer gemessen.
- Claude Code: geschätzte Kosten in USD laut `total_cost_usd`.

## Entscheidung

- `route_task` zeigt je Kandidat diese Werte aus seinen Läufen derselben Kategorie:
  - `cost_per_task`: mittlere Kosten je Aufgabe, mit `currency`.
  - `median_s`: Median der Laufzeit.
  - `measured_runs`: Zahl der gemessenen Läufe.

  Fehlende Messwerte bleiben leer (`null`); geschätzt wird nichts.
- Kosten und Laufzeit entscheiden **nur zwischen gleich geeigneten** Agenten. Gleich geeignet heißt gleiche Stufe
  und eine untere Wilson-Grenze, die höchstens `QUALITY_TOLERANCE` = 0,05 unter der des besten liegt.
  Unter diesen gewinnt in dieser Reihenfolge: frei vor belegt, dann günstiger, dann schneller.
  Agenten ohne Messwert kommen ans Ende dieser Gruppe.
- Die Begründung der Empfehlung nennt die typische Laufzeit und die Kosten des gewählten Agenten.

## Alternativen

- Gewichtete Gesamtpunktzahl aus Qualität, Kosten und Zeit: würde Qualität gegen Ersparnis tauschen, was die
  Projektanweisung ausschließt.
- Kosten in eine Währung umrechnen: Ein Wechselkurs ist nicht gemessen. Solange lokal 0 kostet, genügt der Vergleich
  der Beträge. Das ist im Code als Shortcut markiert.

## Konsequenzen

- Bei gleicher Eignung gehen Aufgaben an das schnellere bzw. kostenlose lokale Modell. Ein deutlich besser
  belegter Agent bleibt erste Wahl, auch wenn er teurer oder langsamer ist.
- Die Laufzeit hängt davon ab, wie lang die Aufgaben einer Kategorie sind. Der Median glättet Ausreißer, ersetzt aber keinen
  Vergleich auf identischen Aufgaben (Benchmark).
- Die Schwelle ist ein Startwert; Änderung nur mit neuer ADR.
