# ADR 0003 – Append-only-Ereignisprotokoll, Verteilung nach Commit

**Status:** angenommen · 08.12.2026

## Entscheidung
Jede fachliche Änderung schreibt in derselben Transaktion ein Ereignis (`events`). Ereignisse werden nie verändert.
Nach erfolgreichem Commit verteilt ein Session-Hook sie an WebSocket-Abonnenten; bei Rollback werden sie verworfen.
Clients holen Verpasstes mit `after_id` nach.

## Alternativen
Event-Sourcing als einzige Wahrheit (zu komplex für den Start); Message-Broker (Redis/NATS – zusätzlicher Dienst
ohne Bedarf bei lokalem Einzelbetrieb).

## Konsequenzen
Vollständiger Audit-Trail („wer, wann, warum“); Live-Monitor zeigt nie Ereignisse, die nicht stattgefunden haben.
Bei mehreren Backend-Prozessen wäre ein Broker nötig – aktuell nicht vorgesehen.
