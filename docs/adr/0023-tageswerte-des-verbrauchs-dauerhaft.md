# ADR 0023 – Tageswerte des Claude-Code-Verbrauchs dauerhaft speichern

Status: angenommen (13.12.2026, vom Benutzer freigegeben) · Bezug: ADR 0010, ADR 0011

## Kontext
Beobachtete Sitzungen werden nach 30 Tagen samt ihren API-Aufrufen gelöscht (ADR 0010, Punkt 7). Damit
verschwand auch der Verbrauch; „Verbrauch → Gesamt“ reichte nie weiter als die Aufbewahrungsfrist.

## Entscheidung
- Neue Tabelle `observed_usage_daily` (Migration 0009): je UTC-Tag, Konto (Bezeichnung und E-Mail) und Modell
  eine Zeile mit den vier Token-Zahlen, den geschätzten Kosten, der Zahl der Aufrufe und dem Kennzeichen, ob
  für alle Aufrufe Kosten gemeldet wurden.
- Gefüllt wird sie beim Löschen (`purge_old`), in derselben Transaktion. Ein Aufruf steht dadurch immer genau
  an einer Stelle; die Auswertung addiert beide Tabellen.
- Sitzungen, Agenten, Werkzeugaufrufe und einzelne API-Aufrufe werden weiterhin gelöscht.

## Alternativen
- `AICC_OBSERVE_RETENTION_DAYS=0` (nichts löschen): behält auch alle Sitzungsdetails.
- Tagessummen schon beim Empfang mitschreiben: jeder Aufruf stünde doppelt, die Auswertung müsste trennen.
- Claude-Code-Verlaufsdateien importieren: nicht Teil dieser Entscheidung.

## Konsequenzen
- **Datenschutz:** Kontobezeichnung und E-Mail bleiben in den Tagessummen unbefristet lokal gespeichert
  (ADR 0011 nannte 30 Tage). Sitzungs-IDs, Prompts und Projektpfade stehen dort nicht.
- Verbrauch von vor der Einrichtung der Telemetrie fehlt weiterhin.
- Für gelöschte Sitzungen gibt es keine Aufschlüsselung je Sitzung oder Agent mehr, nur Tag, Konto, Modell.
