# ADR 0009 – Ausführungsschicht (Runner), CLI-Adapter, API-Schutz

**Status:** angenommen · 08.12.2026

## Kontext
Für echte Agenten muss das System Prozesse starten, überwachen und abbrechen sowie Prüfungen selbst ausführen.
Das muss unabhängig vom konkreten Anbieter funktionieren und ab dem ersten Tag sicher sein.

## Entscheidung
1. **Prozess-Adapter.** `ProcessAdapter` beschreibt nur *was* gestartet wird (`plan`), ob der Agent erreichbar ist
   (`health`) und welche Verbrauchsdaten die Ausgabe enthält (`usage`). Starten, Überwachen, Abbrechen und
   Protokollieren übernimmt der Runner. Der erste implementierte Adapter ist der allgemeine **CLI-Adapter**
   (jedes Kommandozeilenprogramm; Aufgabe über stdin oder als Argument). Claude Code, Codex usw. folgen als
   spezialisierte Adapter mit Ereignisstrom und Verbrauchsangaben.
2. **Threads statt asyncio-Subprozesse** – unabhängig von der Event-Loop (unter Windows unterstützt nur die
   Proactor-Loop Subprozesse).
3. **Abbruch beendet den gesamten Prozessbaum** (Windows: `taskkill /T /F`, POSIX: Prozessgruppe). Durch Test belegt
   (POSIX): Ein vom Agenten gestarteter Enkelprozess endet mit.
4. **Ehrliche Ergebnisse.** Ergebnis = Ende der tatsächlichen Ausgabe; Laufzeit gemessen; Tokens/Kosten „nicht
   verfügbar“, solange der Adapter sie nicht liefert. Ein Lauf setzt die Aufgabe höchstens auf „In Prüfung“ –
   abgeschlossen wird nur über das Qualitätsgate. Fehler/Timeout → „Blockiert“, Abbruch → „Wartend“.
5. **Ausgabe wird vor jeder Speicherung auf Secrets bereinigt** (Protokolldatei, Ereignisse, Ergebnis, Nachricht).
6. **Begrenzte Parallelität** (`AICC_MAX_PARALLEL_RUNS`, Standard 2) – keine aggressive Parallelisierung.
7. **Voraussetzungen für einen Lauf:** Agent aktiv, Adapter implementiert, Berechtigung `exec.shell`, Aufgabe mit
   Projekt (Arbeitsordner), kein anderer aktiver Lauf der Aufgabe oder des Agenten.
8. **Wiederherstellung:** Nach Neustart werden offene Läufe „unterbrochen“, ihre Aufgaben „blockiert“; laufende
   Systemprüfungen werden als „Fehler“ markiert. Nie automatisch „erfolgreich“.
9. **Automatische Prüfungen.** Prüfbefehle sind je Projekt als Argumentliste (ohne Shell) hinterlegt; das System
   führt sie aus und meldet sie als `system`. Diese Ergebnisse sind im UI nicht manuell überschreibbar.
10. **API-Schutz** (`api/security.py`): Host-Prüfung gegen DNS-Rebinding, Pflicht-Header `X-AICC-Client` für
    schreibende Anfragen (erzwingt CORS-Preflight), Origin-Prüfung für WebSockets. Nötig, weil jede im Browser
    geöffnete Webseite Anfragen an `127.0.0.1` schicken kann.
11. **Migrationen unter SQLite** laufen mit deaktivierten Fremdschlüsseln und anschließendem `foreign_key_check`,
    weil der Batch-Modus Tabellen neu aufbaut und `ON DELETE CASCADE` sonst abhängige Daten löschen würde
    (durch Test mit Altdaten belegt).
12. **Selector-Ereignisschleife für den Server** (`SERVER_LOOP`, ergänzt 30.12.2026) für `aicc desktop` und
    `aicc serve`. Die Windows-Standardschleife (Proactor) schließt den Port, wenn eine Verbindung beim Annehmen
    abbricht (`Accept failed on a socket`, WinError 64). Der Prozess lief dann ohne Port weiter und hielt die
    Datenbanksperre (aufgetreten am 24. und 28.12.2026). Asyncio-Subprozesse, die Proactor bräuchten, nutzt das
    Backend nicht (Punkt 2).

## Grenzen
- Der CLI-Adapter kann während eines Laufs keine Nachrichten zustellen und liefert keine Tool-Aufrufe.
- Berechtigungen außer `exec.shell` setzt der Runner noch nicht technisch durch; ein CLI-Programm hat die Rechte
  des Benutzerkontos. Feinere Durchsetzung folgt über die Permission-Mechanismen der jeweiligen Agenten-CLI
  und isolierte Git-Worktrees.
- Prozessbaum-Abbruch unter Windows (`taskkill`) ist noch nicht unter Windows getestet.
