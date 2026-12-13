# ADR 0025 – Abgeleitete Zustände beobachteter Claude-Code-Sitzungen

Status: angenommen (2026-12-13) · Bezug: ADR 0010 (Beobachtung über HTTP-Hooks), ADR 0022, ADR 0024

## Kontext

Die Seite „Claude Code“ zeigte je Sitzung nur den rohen Hook-Status (`active`, `waiting_user`, `idle`, `ended`,
`error`). Er sagt nicht, ob eine Sitzung noch lebt, ob gerade ein Werkzeug läuft oder das Modell rechnet, und er
unterscheidet nicht zwischen belegten und nur gefolgerten Aussagen. Zwei Einschränkungen der Quellen:

- Hooks melden Werkzeugbeginn (`PreToolUse`), Werkzeugende, Freigaben, `Stop` und `SessionEnd`, aber keinen Beginn
  oder Abschluss einer einzelnen Modellanfrage.
- Die Telemetrie (`api_request`, Feld `last_usage_at`) kommt erst **nach Abschluss** einer Modellanfrage. Eine
  laufende Inferenz ist daher nie gemessen, sondern höchstens gefolgert.

## Entscheidung

Die API liefert je Sitzung ein Feld `state` mit `phase`, `basis` und `reason`. Es wird bei jeder Abfrage aus
gespeicherten Feldern berechnet (`aicc/domain/session_state.py`, `derive`) und nicht gespeichert; es gibt daher keine
Migration. Die erste zutreffende Regel gilt:

| Phase | Anzeige | Bedingung | Basis |
|---|---|---|---|
| `ended` | Beendet | Status `ended` | gemessen; **geschätzt** bei `end_reason = heartbeat_timeout` |
| `stale` | Veraltet | nicht beendet und letzte Meldung älter als `STALE_AFTER` | geschätzt |
| `request` | Anfrage läuft | Status `waiting_user` oder Status `active` mit offenem Werkzeug | gemessen |
| `inference` | Inferenz läuft | Status `active` ohne offenes Werkzeug | **geschätzt** |
| `active` | Aktiv | letzte Meldung höchstens `ACTIVE_WINDOW` alt | gemessen |
| `exists` | Existiert | sonst | gemessen |

Die Schwellwerte stehen zentral in `session_state.py`:

- `ACTIVE_WINDOW = 15 min`: Grenze zwischen „Aktiv“ und „Existiert“.
- `STALE_AFTER = 12 h`: ab hier „Veraltet“. Dieser Wert war schon zuvor in `observe.py` definiert und wird dort jetzt
  aus `session_state.py` übernommen, damit es nur eine Quelle gibt.

„Offenes Werkzeug“ heißt, dass ein nicht beendeter Agent der Sitzung ein `current_tool` hat (gesetzt bei
`PreToolUse`, gelöscht bei Werkzeugende, `Stop` und Sitzungsende).

Zusätzlich liefert die API `project`, den Namen des registrierten Projekts, in dessen Ordner `cwd` liegt (der tiefste
Treffer gewinnt; Vergleich ohne Groß- und Kleinschreibung unter Windows).

Die Oberfläche zeigt je Sitzung Projekt („Projekt nicht zugeordnet“), Modell („nicht verfügbar“), die Zeit der
letzten Aktivität und den Zustand. Geschätzte Zustände tragen den Zusatz „(geschätzt)“. Die letzte Modellanfrage
erscheint mit „gemeldet nach Abschluss“, ohne Telemetrie als „nicht verfügbar“.

## Alternativen

- **Zustand speichern und bei Ereignissen fortschreiben:** Das wäre redundant zu den Zeitstempeln, würde eine Migration
  brauchen und würde mit der Zeit veralten (zum Beispiel „Aktiv“ ohne neue Ereignisse). Verworfen.
- **Inferenz aus `last_usage_at` messen:** Das ist nicht möglich, weil der Wert erst nach Abschluss gesetzt wird.
  Verworfen.

## Konsequenzen

- Bleibt nach einem `UserPromptSubmit` das `Stop` aus (Absturz ohne erkennbaren Prozess), zeigt die Sitzung bis zum
  Ende durch `end_lost_sessions` (`AICC_OBSERVE_HEARTBEAT_TIMEOUT_MIN`) oder bis „Veraltet“ „Inferenz läuft
  (geschätzt)“. Der Zusatz macht die Unsicherheit sichtbar.
- Die Projektzuordnung braucht registrierte Projekte. Sitzungen außerhalb davon erscheinen als „Projekt nicht
  zugeordnet“.
- Ältere Clients ignorieren die neuen Felder, und das Frontend behandelt ein fehlendes `state` als „nicht verfügbar“.
