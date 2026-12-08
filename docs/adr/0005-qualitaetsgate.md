# ADR 0005 – Risikobasiertes Qualitätsgate im Domänenkern

**Status:** angenommen · 08.12.2026

## Entscheidung
`succeeded` ist nur aus `in_review` erreichbar und nur, wenn `evaluate_gate` besteht: Ergebnis vorhanden, alle
Pflichtprüfungen bestanden (übersprungen = nicht bestanden), Mindestzahl bestandener Pflichtprüfungen nach Risiko
(low 0 / medium 1 / high 1 / critical 2), Abhängigkeiten erfüllt. Abgelehnte Abschlussversuche werden protokolliert.

## Konsequenzen
Weder Benutzer-UI noch Orchestrator noch Agent können das Gate umgehen. Die Mindestzahlen sind bewusst einfach und
werden mit Benchmark-Erfahrung angepasst (neue ADR).
