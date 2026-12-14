# ADR 0027 – Abbruch fehlgeschlagener Aufgaben (FAILED → CANCELLED)

Status: angenommen (2026-12-14) · Bezug: ADR 0017 (Benchmark/Stufen), ADR 0020 (Korrekturquote), ADR 0026 (Versuche) · keine Migration

## Kontext

Eine fehlgeschlagene Aufgabe konnte bisher nur neu geplant werden (FAILED → PLANNED). Aufgaben, die nach einem
Fehlschlag nicht mehr gebraucht werden, blieben dauerhaft auf FAILED. Ein Abbruch darf aber Benchmark-Ergebnisse,
historische Fehlschläge und die Agentenbewertung (Herabstufung, Korrekturquote) nicht verfälschen. Bisher zählte die
Bewertung nur Aufgaben mit aktuellem Status SUCCEEDED oder FAILED – ein abgebrochener Fehlschlag wäre verschwunden.

Prüfung der Ereignishistorie (Live-Datenbank, nur lesend, 2026-12-13): Status wird ausschließlich in
`tasks.apply_status` geschrieben, das immer ein Ereignis `task.status_changed` mit `{from, to, reason}` und Akteur
schreibt. Alle 71 FAILED-Aufgaben haben ein Ereignis mit `to = failed`; bei keiner Aufgabe weicht der Status vom
letzten Statusereignis ab. Ereignisse werden von keinem Codepfad gelöscht (keine FK, kein DELETE). Die Historie
erkennt einen Fehlschlag also zuverlässig. `attempts` (ADR 0026) ist dafür ungeeignet: es zählt Versuche, nicht
deren Ausgang.

## Entscheidung

1. **Übergang FAILED → CANCELLED** ist im Zustandsautomaten erlaubt, aber nur mit Begründung von mindestens
   `MIN_REASON_CANCEL_FAILED = 3` Zeichen (ohne führende/folgende Leerzeichen). Sonst `422`.
2. **Benchmark-Aufgaben** (Aufgabe mit `BenchmarkRun`) dürfen diesen Übergang nicht durchführen: `409` mit
   Begründung. Diese Prüfung kommt vor der Begründungsprüfung. Das Benchmark-Ergebnis bleibt unverändert.
3. **Akteur und Ereignis:** wie jeder Statuswechsel über `apply_status` – Ereignis `task.status_changed` mit
   `from = failed`, `to = cancelled`, `reason` und `actor_kind` (API: USER).
4. **`completed_at` bleibt** beim Wechsel FAILED → CANCELLED der Zeitpunkt des Fehlschlags, damit die Reihenfolge im
   Herabstufungsfenster (letzte 10 Aufgaben nach `completed_at`) gleich bleibt.
5. **Bewertung:** Herabstufung (`_real_failures`, Profilfeld `real_failed`) und Korrekturquote (`corrections`)
   zählen eine abgebrochene Aufgabe als abgeschlossen und – bei der Herabstufung – als gescheitert, wenn ein Ereignis
   `failed → cancelled` existiert. Abbrüche ohne vorherigen Fehlschlag zählen weiterhin nicht.
6. **Keine Schemaänderung, keine Datenänderung:** bestehende Datensätze bleiben unverändert.

## Folgen

- Die Korrektheit hängt davon ab, dass Ereignisse nur angehängt und nie gelöscht werden. Eine spätere
  Bereinigung des Ereignisprotokolls muss Statusereignisse erhalten oder vorher eine dauerhafte Markierung einführen.
- **Entschieden in ADR 0028 (R7):** Eine echte Aufgabe, die jemals FAILED war, bleibt für Herabstufung und
  Korrekturquote ein Fehlschlag – auch nach FAILED → PLANNED und späterem Erfolg. Benchmark-Aufgaben zählen dort nie.
- Die Oberfläche bietet den Übergang an; die Mindestlänge prüft nur das Backend (Fehlermeldung `422`).
