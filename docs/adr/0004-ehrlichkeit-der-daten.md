# ADR 0004 – Ehrlichkeit der Daten

**Status:** angenommen · 08.12.2026

## Entscheidung
1. Über die API können nur Benutzernachrichten angelegt werden. Agentennachrichten entstehen ausschließlich im
   Adapterpfad (`record_agent_message`). DB-Constraint: Absender „agent“ ⇔ Agent-ID gesetzt.
2. Nachrichtenstatus `delivered` setzt nur ein Adapter mit Zustellnachweis; sonst `stored`.
3. Jeder Verbrauchswert trägt seine Herkunft (gemessen, vom Anbieter gemeldet, berechnet, geschätzt, nicht verfügbar);
   DB-Constraint `Wert NULL ⇔ nicht verfügbar`. Aggregate übernehmen die schwächste Herkunft und zählen Lücken.
4. Fortschritt ist `NULL` (unbekannt), solange kein Agent ihn meldet.
5. Agentenstatus wird nach Neustart auf „offline“ gesetzt.
6. Prüfergebnisse speichern, wer sie gemeldet hat.

## Konsequenzen
Die Oberfläche zeigt anfangs viel „nicht verfügbar“. Das ist beabsichtigt.
