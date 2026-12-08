# ADR 0018 – Orchestrator-Policy: selbst erledigen, delegieren, zerlegen oder Rückfrage

Status: angenommen (2026-12-08) · Bezug: ADR 0014, ADR 0017, Projektanweisung Abschnitte 5 und „Router und Delegation“

## Kontext

Die Projektanweisung verlangt einen Router, der entscheidet: selbst erledigen, delegieren, parallelisieren,
zerlegen oder Rückfrage – nach nachgewiesener Qualität, Korrekturbedarf, Risiko und Verfügbarkeit, nicht reihum.
Bisher lag diese Entscheidung allein beim Orchestrator (laufende Claude-Code-Sitzung); das System sperrte nur
gesperrte Kategorien (ADR 0017).

## Entscheidung

1. `services/policy.py` berechnet eine **Empfehlung** nach festen Regeln, nur aus gemessenen Daten. Zugriff über
   `POST /api/orchestrator/route` und das MCP-Werkzeug `route_task`. Eingaben: Kategorie, Risiko, Komplexität
   (`simple`/`normal`/`complex`), Anzahl unabhängiger Teilaufgaben, offene Fragen.
2. Regeln in dieser Reihenfolge:
   - offene Fragen → `ask` (erst Rückfrage beim Benutzer);
   - Risiko `critical` → `self` (nicht delegieren, mit dem Benutzer abstimmen);
   - geeignet ist ein Agent nur, wenn er aktiv ist, einen ausführbaren Adapter hat, nicht pausiert/gestoppt ist,
     mindestens die nötige Stufe hat (`assisted`; bei Risiko `high` oder Komplexität `complex`: `review`) und
     seine Korrekturquote nicht über 30 % liegt (erst ab 5 abgeschlossenen echten Aufgaben);
   - kein geeigneter Agent → `self`;
   - mindestens 2 Teilaufgaben → `decompose` mit Anzahl sinnvoll paralleler Läufe; lokale Modelle (Ollama) teilen
     sich eine GPU und zählen zusammen als ein Platz;
   - sonst → `delegate` an den besten Kandidaten (Stufe, untere Wilson-Grenze, Korrekturquote, frei vor belegt).
   - `review_required` ist wahr, solange der Agent nicht `autonomous` ist.
3. Die Antwort nennt alle Kandidaten mit Stufe, Benchmark, Korrekturquote, Auslastung und Ausschlussgründen.
4. Die Empfehlung ist **beratend**: Der Orchestrator darf begründet abweichen. Durchgesetzt bleibt nur die Sperre
   aus ADR 0017. Kosten und Tokenverbrauch fließen nicht ein, solange dafür keine belastbaren Messwerte je
   Kategorie vorliegen (Qualität geht ohnehin vor).

## Folgen

- Entscheidungen sind nachvollziehbar und reproduzierbar; ohne Messdaten fällt die Policy konservativ auf `self`.
- Schwellen (30 %, 5 Aufgaben, Stufenanforderungen) sind Startwerte; Änderung nur mit neuer ADR.
- Kosten/Laufzeit: seit ADR 0021 als Entscheider unter gleich geeigneten Agenten. Offen: automatische Zerlegung selbst (bleibt Aufgabe des Orchestrators).
