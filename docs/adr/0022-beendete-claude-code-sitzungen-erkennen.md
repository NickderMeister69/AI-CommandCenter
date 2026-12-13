# ADR 0022 – Beendete Claude-Code-Sitzungen erkennen

Status: angenommen (2026-12-09) · Bezug: ADR 0010 (Beobachtung über HTTP-Hooks)

## Kontext

Eine beobachtete Sitzung endet nur, wenn Claude Code den Hook `SessionEnd` sendet. Wird ein VS-Code-Fenster
geschlossen oder stürzt es ab, kommt dieser Hook oft nicht an; die Sitzung blieb dann dauerhaft „aktiv“.
Die Hooks enthalten keine Prozess-ID.

## Entscheidung

- **Prozess über die Hook-Verbindung:** Beim ersten Hook einer Sitzung (bzw. bei `SessionStart`) ermittelt das Backend
  über die lokale TCP-Tabelle (`GetExtendedTcpTable`), welchem Prozess die eingehende Verbindung gehört. Das ist der
  `claude.exe`-Prozess des jeweiligen Fensters. PID und Startzeit werden gespeichert (`process_id`,
  `process_started`; die Startzeit schützt vor wiederverwendeten PIDs). Keine neue Abhängigkeit, keine Änderung an
  den Hooks, kein Netzwerkzugriff nach außen.
- **Überwachung:** Eine Hintergrundprüfung (`AICC_OBSERVE_WATCH_INTERVAL_S`, Standard 15 s, 0 = aus) prüft rein lokal,
  ob die Prozesse offener Sitzungen noch laufen. Ist er beendet, endet die Sitzung mit `end_reason = process_exited`.
- **Heartbeat-Timeout:** Ist kein Prozess bekannt oder nicht prüfbar (z. B. anderes Betriebssystem, fehlende Rechte),
  endet eine Sitzung ohne Hook-Ereignis seit `AICC_OBSERVE_HEARTBEAT_TIMEOUT_MIN` (Standard 120 min) mit
  `heartbeat_timeout`. Eine Sitzung mit laufendem Prozess bleibt auch bei langer Pause offen.
- Das Ereignis `observed.SessionLost` aktualisiert die Oberfläche über den WebSocket.
- Meldet sich eine automatisch beendete Sitzung wieder, wird sie fortgesetzt. Eine regulär beendete Sitzung
  (`SessionEnd`) öffnet nur ein neues `SessionStart` (z. B. `--resume`); verspätete Ereignisse werden aufgezeichnet,
  ändern den Status aber nicht. *Ergänzt durch ADR 0024:* nach `SessionEnd` mit Grund `other` setzt neue Aktivität
  die Sitzung fort (`SessionStart` kommt über HTTP-Hooks nicht an).
- Nichts wird gelöscht: Verlauf, Agenten und Werkzeugaufrufe bleiben; offene Werkzeugaufrufe werden „unbekannt“.

## Folgen

- Schließen eines Fensters wird nach höchstens einem Prüfintervall erkannt, je Fenster einzeln.
- Prozessprüfung nur unter Windows (`shortcut:` in `services/procwatch.py`); andere Systeme nutzen den Timeout.
- Sitzungen, die vor dieser Änderung begonnen haben, erhalten ihre PID mit dem nächsten Hook-Ereignis.
