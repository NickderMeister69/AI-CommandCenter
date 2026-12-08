# ADR 0006 – Lokaler Betrieb, Loopback-Bindung, Secret-Guard

**Status:** angenommen · 08.12.2026

## Entscheidung
- Das Backend lauscht nur auf Loopback; andere Adressen werden beim Start abgelehnt, solange keine Authentifizierung
  existiert (`AICC_ALLOW_REMOTE` nur als bewusste Ausnahme).
- Eingaben mit erkannten Secrets werden abgelehnt (nicht still bereinigt), damit der Vorfall bemerkt und das Secret rotiert wird.
- Konfigurationsschlüssel wie `token`, `password`, `api_key` sind in der Agentenkonfiguration verboten; Zugangsdaten
  verwalten die CLIs selbst bzw. der Windows-Credential-Store (Phase 2).
- Logs sind strukturiert (JSON) und werden redigiert.

## Konsequenzen
Fernsteuerung (Discord, Remote) erst mit Authentifizierung und serverseitiger Rechteprüfung.
Die Secret-Erkennung ist heuristisch; zusätzlich ist ein Secret-Scanner (z. B. gitleaks) als Pre-Commit vorgesehen.
