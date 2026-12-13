"""Abgeleitete Zustände einer beobachteten Claude-Code-Sitzung (ADR 0025).

Werden bei jeder Abfrage aus gespeicherten Ereignissen und Zeitstempeln berechnet, nie gespeichert.
„gemessen“ = durch ein Ereignis belegt; „geschätzt“ = aus Zeit oder fehlenden Ereignissen gefolgert.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from aicc.domain.enums import ObservedStatus

# Zentrale Schwellwerte (in ADR 0025 und README dokumentiert).
ACTIVE_WINDOW = timedelta(minutes=15)  # letzte Meldung jünger → „Aktiv“, sonst „Existiert“
STALE_AFTER = timedelta(hours=12)  # nicht beendet, aber so lange keine Meldung → „Veraltet“
# Enden, die nur aus ausbleibenden Meldungen gefolgert sind (siehe observe.end_lost_sessions).
ESTIMATED_END_REASONS = frozenset({"heartbeat_timeout"})

Phase = Literal["exists", "active", "request", "inference", "ended", "stale"]
Basis = Literal["measured", "estimated"]


@dataclass(frozen=True)
class SessionState:
    phase: Phase
    basis: Basis
    reason: str


def derive(
    status: ObservedStatus,
    last_event_at: datetime,
    end_reason: str | None,
    open_tool: str | None,
    now: datetime,
) -> SessionState:
    """open_tool: Name eines gerade laufenden Werkzeugs (PreToolUse ohne Abschluss), sonst None."""
    if status is ObservedStatus.ENDED:
        basis: Basis = "estimated" if end_reason in ESTIMATED_END_REASONS else "measured"
        return SessionState("ended", basis, f"beendet ({end_reason or 'Grund nicht gemeldet'})")
    silent = now - last_event_at
    if silent > STALE_AFTER:
        hours = int(STALE_AFTER.total_seconds() // 3600)
        return SessionState(
            "stale", "estimated", f"seit über {hours} Stunden keine Meldung – Zustand unbekannt"
        )
    if status is ObservedStatus.WAITING_USER:
        return SessionState("request", "measured", "Anfrage läuft, wartet auf Freigabe")
    if status is ObservedStatus.ACTIVE:
        if open_tool:
            return SessionState("request", "measured", f"Anfrage läuft, Werkzeug: {open_tool}")
        # Telemetrie (api_request) kommt erst nach Abschluss einer Modellanfrage – live nur gefolgert.
        return SessionState(
            "inference", "estimated", "Anfrage läuft, kein Werkzeug offen – Modell rechnet vermutlich"
        )
    minutes = int(ACTIVE_WINDOW.total_seconds() // 60)
    if silent <= ACTIVE_WINDOW:
        return SessionState("active", "measured", f"letzte Meldung vor weniger als {minutes} Minuten")
    return SessionState("exists", "measured", f"bekannt, aber seit über {minutes} Minuten keine Meldung")
