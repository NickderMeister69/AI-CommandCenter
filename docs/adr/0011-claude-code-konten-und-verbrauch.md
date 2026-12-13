# ADR 0011 – Claude-Code-Konten, Kontowechsel und Tokenverbrauch

**Status:** angenommen, 08.12.2026
**Ergänzt:** ADR 0010 (Live-Beobachtung über Hooks)

## Kontext
Der Benutzer arbeitet mit zwei Claude-Code-Konten. Er will sehen, welches Konto angemeldet ist, mit einem Klick
wechseln und je Sitzung sehen, wie viele Tokens gerade verbraucht werden – verknüpft mit Sitzungen und Agenten.
Hooks (ADR 0010) liefern weder Tokens noch das angemeldete Konto.

## Geprüfte Grundlage (offizielle Dokumentation, 08.12.2026)
- `claude auth status` gibt den Anmeldestatus als JSON aus; Exitcode 0 = angemeldet, 1 = nicht angemeldet.
  Dokumentierte Felder u. a. `authMethod`, `configDirectory`, `loginExpiresAt`
  (https://code.claude.com/docs/en/cli-reference).
- `CLAUDE_CONFIG_DIR` legt den Konfigurationsordner fest, darf nicht in Projekt-Einstellungen stehen
  (https://code.claude.com/docs/en/env-vars).
- OpenTelemetry (https://code.claude.com/docs/en/monitoring-usage):
  - `CLAUDE_CODE_ENABLE_TELEMETRY=1`, `OTEL_LOGS_EXPORTER=otlp`, `OTEL_EXPORTER_OTLP_PROTOCOL=http/json`,
    `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT`, `OTEL_EXPORTER_OTLP_LOGS_HEADERS`; Export alle 5 s (Standard).
  - Ereignis `claude_code.api_request` mit `input_tokens`, `output_tokens`, `cache_read_tokens`,
    `cache_creation_tokens`, `cost_usd` („Estimated cost“), `model`, `duration_ms`, `client_request_id`;
    bei Subagenten `agent_id` und `agent.name`.
  - Standardattribute `session.id` (entspricht der Hook-`session_id`) und `user.email` (bei OAuth-Anmeldung;
    geht nur an den konfigurierten Endpunkt).
  - Inhalte (Prompts, Antworten, Werkzeugdetails) sind ohne `OTEL_LOG_*`-Schalter nicht enthalten.
  - OTEL-Variablen werden in Projekt-/Local-Settings ignoriert, in den Benutzer-Einstellungen beachtet.

## Entscheidung
1. **Konto = Konfigurationsordner.** Ein Profil im Command Center besteht aus Bezeichnung, Ordner (leer =
   `~/.claude`) und Erfassungsstufe. Anmelden muss sich der Benutzer selbst (`claude auth login` bzw. `/login`).
2. **Anmeldestatus** nur über `claude auth status` mit gesetztem `CLAUDE_CONFIG_DIR`. Aus der Ausgabe werden nur
   freigegebene Felder übernommen (Methode, E-Mail, Organisation, Ablauf, Ordner); 60 s Zwischenspeicher.
   Zusätzlich zeigt jede Sitzung die E-Mail aus der Telemetrie („angemeldet als …“).
3. **Kontowechsel per Klick** setzt die Benutzer-Umgebungsvariable `CLAUDE_CONFIG_DIR` (Windows-Registry
   `HKCU\Environment` + `WM_SETTINGCHANGE`) bzw. entfernt sie für den Standardordner. Wirkung: neu geöffnete
   Terminals; laufende Sitzungen behalten ihr Konto. Nur unter Windows (sonst HTTP 501 mit Hinweis).
4. **Starten per Klick** öffnet ein neues Konsolenfenster mit `claude` und dem Konto, nur im Benutzerordner oder in
   einem angelegten Projektordner. Fester Befehl, keine Benutzereingabe im Befehl.
5. **Keine Manipulation von Anmeldesitzungen:** Anmeldedaten werden nie gelesen, kopiert oder getauscht.
6. **Verbrauch über OTLP/HTTP-JSON** auf `POST /api/otel/v1/logs`. Ausgewertet werden nur `api_request` und
   `api_error`, alles andere wird verworfen. Doppelte Exporte zählen nur einmal (`client_request_id`/
   `request_id`). Protobuf wird mit 415 abgelehnt, damit Fehlkonfiguration auffällt.
7. **Verknüpfung:** `session.id` = Hook-Sitzung; `agent_id` = Subagent. Summen je Sitzung und je Agent; Einzel-
   aufrufe in `observed_api_requests`. Sitzungen nur mit Telemetrie erhalten die Kontobezeichnung einer Sitzung
   mit derselben E-Mail.
8. **Kennzeichnung:** Tokens „vom Anbieter gemeldet“, Kosten „geschätzt“; Summen mit fehlenden Kosten als
   „unvollständig“. Keine eigene Hochrechnung.
9. **Kein Token für den OTLP-Endpunkt.** Der Endpunkt ist wie die übrige API durch Loopback, Host-Prüfung,
   Origin-Prüfung und Pflicht-Header `X-AICC-Client` geschützt. Ein Token müsste im Klartext in `settings.json`
   oder als globale Umgebungsvariable stehen (OTEL-Header unterstützen keine Variablen) und schützt nicht gegen
   Prozesse desselben Benutzers, die das Token ohnehin lesen könnten.
10. **Einrichtung** (`aicc hooks install` bzw. Knopf „Anbindung einrichten“) schreibt Hooks und die
    Telemetrie-Variablen in `settings.json` des Kontos, mit Sicherungskopie. Eine vorhandene fremde
    OpenTelemetry-Konfiguration wird nicht überschrieben (Abbruch mit Hinweis, `--no-telemetry` möglich).
11. **„Offen“** heißt: nicht beendet und in den letzten 12 Stunden gemeldet.

## Folgen
- Neue Tabellen `observed_api_requests`, `claude_profiles`; Zusatzspalten an `observed_sessions/agents`
  (Migration 0004, Datenerhalt getestet).
- Die E-Mail des Kontos wird lokal in der Datenbank gespeichert (personenbezogen, nur lokal; Aufbewahrung wie
  beobachtete Sitzungen, 30 Tage; in den Tagessummen des Verbrauchs unbefristet, ADR 0023).

## Nicht möglich
- Claude-App (Chat): keine offizielle Schnittstelle, weder Konto noch Verbrauch.
- Laufende Sitzungen umzuschalten: Das Konto einer Sitzung wird beim Start festgelegt.
- Abrechnungsgenaue Kosten: Claude Code liefert nur Schätzwerte.
