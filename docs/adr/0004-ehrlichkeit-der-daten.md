# ADR 0004 – Ehrlichkeit der Daten

**Status:** angenommen · 08.12.2026

## Entscheidung
1. Über die API können nur Benutzernachrichten angelegt werden. Agentennachrichten entstehen ausschließlich im
   Adapterpfad (`record_agent_message`). DB-Constraint: Absender „agent“ ⇔ Agent-ID gesetzt.
2. Nachrichtenstatus `delivered` setzt nur ein Adapter mit Zustellnachweis; sonst `stored`.
   Der Nachweis ist das erste fachliche Ausgabeereignis des Adapters (`RunRequest.on_delivered`): Ollama beim ersten
   gültigen Antwort-Chunk (HTTP 200, kein Fehlerfeld), Claude Code beim ersten `assistant`-Ereignis des Stream-Parsers
   (`OutputParser.delivered`). `on_line` ist kein Nachweis (auch Fehler- und Rauschzeilen). Ohne Nachweis (Abbruch,
   Shutdown, Adapterfehler, CLI ohne Parser) bleibt die Nachricht `stored`. Die Markierung ist idempotent
   (`UPDATE … WHERE status='stored'`) und fehlertolerant (Fehler nur geloggt, Lauf läuft weiter; Folge: erneute
   Zustellung, begrenzt durch `MAX_AUTO_RUNS`). Nur direkt an einen Agenten adressierte Nachrichten werden markiert.
   `team.advance` stellt Nachrichten ab dem Stichtag nur zu, solange sie `stored` sind.
   *Übergangslogik (ohne Migration):* Beim ersten Lauf bzw. `team.advance` mit dieser Logik wird einmalig das Ereignis
   `team.delivery_tracking` angelegt; sein Zeitpunkt ist der Stichtag. Für ältere Nachrichten gilt weiter die frühere
   Zeitregel (später gestarteter Lauf ⇒ zugestellt). Sie läuft von selbst aus, weil `advance` nur Nachrichten der
   letzten zwei Tage betrachtet; danach kann der Code-Zweig entfallen.
3. Jeder Verbrauchswert trägt seine Herkunft (gemessen, vom Anbieter gemeldet, berechnet, geschätzt, nicht verfügbar);
   DB-Constraint `Wert NULL ⇔ nicht verfügbar`. Aggregate übernehmen die schwächste Herkunft und zählen Lücken.
4. Fortschritt ist `NULL` (unbekannt), solange kein Agent ihn meldet.
5. Agentenstatus wird nach Neustart auf „offline“ gesetzt.
6. Prüfergebnisse speichern, wer sie gemeldet hat.

## Konsequenzen
Die Oberfläche zeigt anfangs viel „nicht verfügbar“. Das ist beabsichtigt.
