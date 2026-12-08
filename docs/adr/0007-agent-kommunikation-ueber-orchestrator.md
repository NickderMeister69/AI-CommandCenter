# ADR 0007 – Agentenkommunikation über den Orchestrator

**Status:** beim Transportweg abgelöst durch ADR 0019 (Marker statt MCP-Server für Agenten); der Grundsatz „alle
Nachrichten über das Command Center“ gilt weiter.

## Kontext
CLI-Agenten laufen meist als Batch-Prozesse; eine direkte Live-Verbindung zwischen zwei Agenten gibt es nicht.
Ein vorhandener Agentbus soll geprüft und nach Möglichkeit weiterverwendet werden.

## Vorschlag
- Alle Nachrichten laufen über das Command Center (Mailbox je Aufgabe), damit sie gespeichert, berechtigt und
  nachvollziehbar sind.
- Agenten greifen über einen MCP-Server des Command Centers zu (`read_inbox`, `post_message`, `report_finding`,
  `submit_result`), authentifiziert mit einem kurzlebigen Token je Lauf.
- Der Agentbus wird – falls tragfähig – als Transport-Adapter angebunden, nicht als zweite Wahrheit.

## Offene Punkte
Agentbus-Quellcode (O-3); Freigabe für MCP-Server (O-2).
