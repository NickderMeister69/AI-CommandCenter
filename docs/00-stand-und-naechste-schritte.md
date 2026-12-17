# 00 – Stand und nächste Schritte

Stand: 08.12.2026, v0.11.0: Phase 1, Ausführungsschicht, Claude Code (Beobachtung, Konten, Verbrauch, Agentennetz), lokale Modelle (Ollama) als Agenten, Claude Code steuert Agenten (MCP), Claude Code als Agent, Worktrees und Freigaben, Desktop-App mit Autostart. Code fertig, Windows-Abnahme offen

➡ Was auf dem Firmengerät nicht geklappt hat und zuhause zu tun ist: [`06-zuhause-erledigen.md`](06-zuhause-erledigen.md)

Dieses Dokument ist der Einstiegspunkt: Was ist erledigt, was ist geprüft, was fehlt, was ist als Nächstes zu tun.

## 1. Was erledigt ist

| Bereich | Inhalt | Geprüft |
|---|---|---|
| Bestandsaufnahme | Projektordner, sichtbare Installationen, Grenzen der Untersuchung → `01-bestandsaufnahme.md` | ✅ |
| Machbarkeit | Schnittstellen je Agent, verifiziert/Annahme/offen, Risiken → `02-machbarkeit.md` | Annahmen gekennzeichnet |
| Architektur | System, Module, Datenmodell, Adapter, Kommunikation, Aufgaben, Rechte, Gate → `03-architektur.md` + ADR 0001–0021 | – |
| Benchmark-Konzept | Aufbau, Kategorien, Kennzahlen, Freigabestufen → `04-benchmark-konzept.md` | – |
| Umsetzungsplan | Phasen mit Zielen, Tests, Abnahme, Risiken → `05-umsetzungsplan.md` | – |
| Backend | Agenten, Aufgaben, Zuweisung mit Begründung, Zustandsautomat, Qualitätsgate, Prüfungen, Nachrichten, Ereignisse, WebSocket, Verbrauch mit Herkunft, Secret-Guard, Migrationen, JSON-Logs | ✅ 267 Tests, ruff, mypy strict – Linux, Python 3.10 + 3.12; Windows 11, Python 3.12 |
| Claude Code live (ADR 0010) | Normal gestartete Claude-Code-Sitzungen über offizielle HTTP-Hooks: Haupt-Agent, Subagenten, Werkzeuge, Freigaben live; zwei Konten; Erfassungsstufe je Konto; Installationsbefehl mit Sicherungskopie | ✅ Vertrag Installation ↔ Backend ↔ UI getestet (dokumentationsgetreue Testdaten); **mit echtem Claude Code noch nicht** |
| Claude-Code-Konten und Verbrauch (ADR 0011) | Angemeldetes Konto (E-Mail), Standardkonto per Klick wechseln, Claude Code mit Konto starten, Anbindung per Klick; Tokens und geschätzte Kosten je Sitzung, Agent, Konto, Modell, Tag über OpenTelemetry | ✅ Backend und UI mit dokumentationsgetreuen Testdaten; **Kontowechsel/Starten unter Windows und echte Telemetrie noch nicht** |
| Lokale Modelle (ADR 0012) | Ollama als Agent: Modellauswahl aus `/api/tags`, Rolle, Läufe ohne Projekt und ohne Shell-Recht, Live-Ausgabe, Tokens laut Ollama, Kosten 0 EUR, GPU-Warteschlange | ✅ gegen Ollama-Test-Server (Protokoll laut Doku); ✅ mit echtem Ollama 0.40.18 unter Windows (Aufgabe delegiert, gelaufen, abgenommen) |
| Claude Code steuert Agenten (ADR 0013) | MCP-Server `aicc`: lokale Agenten anlegen, Aufgaben delegieren, Ergebnis lesen, Nachrichten, Review über das Qualitätsgate; Einrichtung per Klick / Skript (`claude mcp add --scope user`); Delegationslinien im Agentennetz | ✅ alle Werkzeuge über die echte App getestet; **mit echtem Claude Code noch nicht** |
| Claude Code als Agent (ADR 0014) | Print-Modus mit Ereignisstrom: Werkzeuge nach Berechtigungen, `dontAsk`, keine MCP-Werkzeuge, Konto je Agent, Live-Protokoll, Tokens und geschätzte Kosten (USD), Grenzen für Schritte und Kosten, Verbindung prüfen (Version und Anmeldung) | ✅ gegen gekennzeichneten Test-Prozess; **mit echtem Claude Code noch nicht** |
| Worktrees und Freigaben (ADR 0015) | Schreibende Agenten arbeiten im eigenen Git-Worktree; Diff in der Aufgabe; Übernehmen/Verwerfen nur nach Freigabe durch dich; Claude Code kann anfragen, nicht freigeben | ✅ mit echtem Git (Ablauf, Konflikt, verschmutzter Ordner, Unterordner) und im Browser |
| Desktop-App (ADR 0016) | `AI Command Center.exe` ohne Konsole, App-Fenster maximiert auf dem linken Monitor, Autostart bei der Anmeldung, Oberfläche direkt vom Backend, Beenden aus der Seitenleiste | ✅ Tests, Browser, Starter kompiliert; ✅ Windows 11: Build, Autostart unsichtbar mit Tray-Symbol, Oberfläche im Standardbrowser; **Fensterplatzierung (nur noch ohne `--no-window`) unter Windows noch nicht** |
| Ausführungsschicht (ADR 0009) | Projekte, Läufe als echte Prozesse (Live-Ausgabe, Timeout, Abbruch des Prozessbaums, Protokoll, Wiederherstellung), allgemeiner CLI-Adapter, automatische Prüfungen, API-Schutz | ✅ mit echten Prozessen getestet (Linux) |
| Frontend | Dunkles, futuristisches Design (Nachtblau, Glasflächen, Leuchtfarben), Kontowahlschalter oben rechts. Agentennetz als Mindmap (Kern „Du“, Sitzungen als Kugeln in Kontofarbe, Worker als Kapseln, live animiert, Details per Klick, Zoomen/Verschieben). Dashboard (inkl. Claude Code gerade und Verbrauch heute), Agent Manager (inkl. CLI-Konfiguration, Verbindung prüfen), Task Manager inkl. Detail (Zuweisen, Status, Läufe mit Live-Ausgabe, Ergebnis, Prüfungen, Gate, Nachrichten, Verlauf), Project Hub, Live Monitor, Claude Code live, Usage & Economy | ✅ 50 Tests, tsc, ESLint, Build; Browser-Durchläufe: Projekt → Skript-Agent → Lauf → Prüfungen → Gate → Abschluss; Claude Code mit zwei Konten, Kontowechsel, Agentennetz; Desktop und Handybreite |
| Routing-Seite und Ausführungsverlauf | Seite „Routing“ (`GET /api/routing-decisions`), Karten öffnen eine Detailansicht (Dialog; Aufgaben der Session über `GET /api/observe/sessions/{id}`, ausdrücklich keine Zuordnung der Entscheidung); Läufe zeigen Fehlerklasse, Versuch n/3, Wiederholungskette und Grund einer nicht gestarteten Wiederholung (`GET /api/tasks/{id}/runs`, `GET /api/tasks/{id}`); Daten aus vorhandenen Tabellen und Ereignissen, keine Migration | ✅ Tests; live geprüft (Routing-Eintrag und Aufgabe mit Lauf sichtbar). Offen: Zuordnung Empfehlung → Aufgabe (bräuchte Migration), Modell je Lauf statt aktuelles Agentenmodell |
| Skripte | `setup.ps1`, `check.ps1`, `start.ps1`, `init-git.ps1`, Inventur | ✅ `setup.ps1`, `check.ps1`, `build-exe.ps1`, `install-autostart.ps1` unter Windows 11 ausgeführt; `start.ps1`, `init-git.ps1`, Inventur noch nicht |

### Abnahmekriterien der ersten lauffähigen Version

| # | Kriterium | Stand |
|---|---|---|
| 1 | Backend starten | ✅ (Linux); Windows: `start.ps1` |
| 2 | Frontend starten | ✅ (Linux); Windows: `start.ps1` |
| 3 | Agenten registrieren | ✅ |
| 4 | Agentenstatus anzeigen | ✅ – ehrlich „offline, Adapter nicht implementiert“ |
| 5 | Aufgabe erstellen | ✅ |
| 6 | Aufgabe einem Agenten zuweisen | ✅ mit Pflichtbegründung |
| 7 | Aufgabenstatus verfolgen | ✅ live |
| 8 | Nachrichten speichern | ✅ – Status „gespeichert, nicht zugestellt“, bis der Adapter die erste Ausgabe liefert, dann „zugestellt“ (ADR 0004) |
| 9 | Ergebnisse anzeigen | ✅ |
| 10 | Ereignisse nachvollziehbar protokollieren | ✅ append-only |

**Stand der Agenten:** Jedes Kommandozeilenprogramm kann über den CLI-Adapter als Agent laufen, mit echter Ausgabe,
gemessener Laufzeit und automatischen Prüfungen. Tokens und Kosten sind dabei „nicht verfügbar“. Lokale Modelle laufen
über den Ollama-Adapter mit Tokens laut Ollama. Claude Code kann sie über den MCP-Server selbst einsetzen. Claude Code
selbst läuft über einen eigenen Adapter als Agent. Für Codex, OpenCode und Kiro braucht es die installierten Programme
und die Inventur vom Heim-PC.

## 2. Was du jetzt lokal ausführen solltest (in dieser Reihenfolge)

Im Projektordner (`Desktop\AI CommandCenter`) eine PowerShell öffnen:

```powershell
# 1. Umgebung erfassen (nur lesen, nichts wird verändert)
powershell -ExecutionPolicy Bypass -File .\tools\inventory\Invoke-AiccInventory.ps1

# 2. Einrichten (ohne -InstallMissing wird nichts installiert, nur gemeldet)
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1 -InstallMissing   # installiert uv + Python 3.12 nur für deinen Benutzer

# 3. Alle Prüfungen unter Windows
powershell -ExecutionPolicy Bypass -File .\scripts\check.ps1

# 4. Starten → Browser öffnet http://127.0.0.1:5173
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1

# 5. Git anlegen + erster Commit (nur wenn check.ps1 grün ist)
powershell -ExecutionPolicy Bypass -File .\scripts\init-git.ps1 -Name "Dein Name" -Email "deine@mail"
#    optional mit -RemoteUrl "https://github.com/<konto>/<repo>.git" für den ersten Push
```

Bei Fehlern: `setup.ps1` schreibt jeden Schritt nach `logs\setup-<Zeitstempel>.log` – diese Datei weitergeben.

**Erfahrung aus dem ersten Lauf (08.12.2026):** uv und Python waren vorhanden, die Backend-Umgebung wurde angelegt,
aber es wurden keine Pakete installiert; danach brach das Setup ab. Wahrscheinlichste Ursache: Das Firmennetz prüft
verschlüsselte Verbindungen mit eigenen Zertifikaten, denen uv/npm standardmäßig nicht vertrauen. `setup.ps1`
wiederholt Downloads deshalb automatisch mit dem Windows-Zertifikatsspeicher, nutzt ein uv-verwaltetes Python statt
des Microsoft-Store-Pythons und läuft nach einem Fehler mit den übrigen Schritten weiter.

## 3. Offene Entscheidungen (blockieren Phase 2)

| Nr. | Frage | Warum |
|---|---|---|
| O-1 | ✅ geklärt: Heim-PC | – |
| O-2 | ✅ geklärt: rein privat | – |
| O-3 | Wo liegt der Agentbus? | Muss vor Integration analysiert werden |
| O-4 | ✅ geklärt: `NickderMeister69/AI-CommandCenter` (öffentlich) | – |
| O-5 | Welche Abos/Modelle stehen zur Verfügung? | Kostenkennzeichnung, Benchmark |

## 4. Nächste Entwicklungsschritte

1. **Windows-Abnahme Phase 1 – erledigt (2026-12-08):** `setup.ps1 -InstallMissing` und `check.ps1` unter Windows 11
   grün; Windows-Fehler behoben (SPA-Fallback, Ollama-Fehlermeldung, mypy, Test-Isolation gegen Git-Repos im
   Benutzerordner). Repository: `NickderMeister69/AI-CommandCenter` (O-4).
2. **Phase 2b – erledigt:** Claude-Code-Adapter (ADR 0014), Worktree je schreibender Aufgabe und Freigaben
   (ADR 0015). Offen: Freigaben auch über Discord (Phase 7).
3. **Phase 3 – Abnahme auf dem Heim-PC:** Ollama-Adapter, MCP-Server und Claude-Code-Adapter mit echtem Ollama
   und echtem Claude Code testen, dazu Desktop-App und Worktrees (`06-zuhause-erledigen.md`, Abschnitte 7–10). Danach Agentbus-Analyse (O-3) und ein weiterer Agent (Kiro
   oder Codex).
   **Teilweise erledigt (2026-12-08):**
   - Echtes Ollama 0.40.18: Agent „Qwen lokal“ (qwen3:8b) angelegt, Verbindung „ready“, eine Aufgabe über den
     MCP-Server delegiert, erfolgreich gelaufen und über das Qualitätsgate abgenommen. Ollama läuft auf diesem PC
     hinter einem Proxy eines anderen Projekts (Port 11434), der Ollama bei Bedarf startet.
   - Echtes Claude Code (VS Code): Hooks und Telemetrie für den Standardordner eingerichtet, Sitzung erscheint live;
     die MCP-Werkzeuge `aicc` sind in Claude Code verfügbar.
   - Desktop-App: Build, Autostart (unsichtbar, `--autostart`) und Tray-Symbol unter Windows geprüft.
   - Offen: Claude-Code-Adapter (Claude Code als Agent) und Worktree-Ablauf mit echtem Claude Code.
4. **Phase 4 – Benchmark, automatische Prüfungen, Orchestrator-Policy.**
   **Erster Schnitt erledigt (2026-12-08, ADR 0017):** 8 Text-Aufgaben (Log-Analyse, Recherche, Dokumentation),
   Auswertung gegen Lösungsschlüssel, Wilson-Intervalle, Freigabestufen mit Ereignisprotokoll, Seite „Benchmark“,
   Delegations-Sperre für gesperrte Kategorien. Dazu 6 Code-Aufgaben (Programmierung, Debugging, Testentwicklung)
   mit versteckten Tests bzw. Mutanten, auch für Claude-Code-Agenten im eigenen Benchmark-Ordner.
   Korrekturquote je Agent und Kategorie (abgelehnte Reviews) wird angezeigt.
   Korrekturquote über 30 % setzt die Stufe herab (ADR 0020).
   Offen: Rubrik-Bewertung, Wiederholung bei Modellwechsel. Orchestrator-Policy als
   Empfehlung (`route_task`, ADR 0018) umgesetzt; Kosten/Laufzeit
   entscheiden unter gleich geeigneten Agenten (ADR 0021).
   Agent-zu-Agent-Kommunikation (ADR 0019): gemeinsame Oberaufgabe, Rückfragen und Erkenntnisse per Marker,
   automatische Folgeläufe (max. 6 je Oberaufgabe); offen: Zuverlässigkeit der Marker bei echten Modellen belegen.
5. **R6 – Ausführungsversuche (ADR 0026, Code fertig 2026-12-13):** `tasks.attempts`, `runs.failure_kind`, höchstens
   ein aktiver Lauf je Aufgabe (Index), Migration 0010 mit Duplikatprüfung. Live-Datenbank migriert (Stand 2026-12-14: Revision 0012).
6. **R8 – Abbruch fehlgeschlagener Aufgaben (ADR 0027, Code fertig 2026-12-14):** FAILED → CANCELLED nur mit
   Begründung (≥ 3 Zeichen), nicht für Benchmark-Aufgaben; abgebrochene Fehlschläge zählen weiter in Herabstufung und
   Korrekturquote (erkannt am Ereignis `failed → cancelled`). Keine Migration.
7. **R7 – Fehlerklassen und Wiederholung (ADR 0028, Code fertig 2026-12-14):** höchstens 3 Runner-Versuche je
   Arbeitsrunde (Startfehler zählen mit, Abbrüche und Unterbrechungen nicht; Prüfung unter dem Aktiv-Lauf-Index),
   automatische Wiederholung nur bei Zeitüberschreitung lokaler Modelle ohne Arbeitsordner und nie für
   Benchmark-Aufgaben; dritter Agentenfehler → FAILED. Review-Ablehnungen getrennt, höchstens 3 (dritte → FAILED).
   Neue Runde nach Review-Ablehnung oder FAILED → PLANNED. Herunterfahren → Lauf `interrupted`, Aufgabe BLOCKED
   (vorher: abgebrochen/WAITING). Echte Aufgaben, die jemals FAILED waren, zählen dauerhaft als Fehlschlag.
   Keine Migration. Danach R9, R5.
8. **R9 – Projektordner und Archivierung (ADR 0029, Code fertig 2026-12-14):** Tabelle `project_paths` (mehrere
   Ordner je Projekt, `path_key` eindeutig in der Datenbank, primärer Eintrag synchron zu `projects.path`),
   `projects.status` (aktiv/archiviert) und `repo_url`. Archivierte Projekte: keine neuen Aufgaben oder Läufe;
   Benchmark-Projekte werden archiviert angelegt, nur Benchmark-Läufe dürfen dort starten. Beobachtete Sitzungen
   werden aktiven Projekten zugeordnet (Worktree zuerst, sonst tiefster Ordner), observe-only. Migration 0011 prüft
   doppelte Ordner vor jeder Änderung. **Offen:** Live-Migration 0010 + 0011 (nur nach Freigabe und Sicherung).
   R10/R11 nur vorgedacht.
9. **Phase 2 – Globaler Orchestrator (seit 2026-12-14):** Plan in
   [konsolidierung-2.0/PHASE2_PLAN.md](konsolidierung-2.0/PHASE2_PLAN.md). Etappe 1 erledigt: ADR 0030
   (Unteragenten der Sitzung = Arbeit des Koordinators, der jedes Ergebnis prüft; Review/Security nur lesend;
   AICC-Arbeiter unverändert nach ADR 0017). Etappe 2 erledigt: `route_task` liefert `model_hint` (local/sonnet/opus) und
   `escalation_reasons`. Etappe 3 erledigt: Empfehlungen werden in `routing_decisions` gespeichert (Migration 0013)
   und per Hook der Sitzung zugeordnet. Seit ADR 0032 migriert der Start nie: Steht die Datenbank nicht auf dem
   Stand des Programms, verweigert das Backend den Start und nennt den Befehl (`python -m aicc migrate --target <rev>`,
   Backend vorher beenden; die Migration legt eine geprüfte Sicherung an). Etappe 4c/4d (ADR 0031): Freigabestufe je
   Komplexität; `tasks.complexity` mit Migration 0014 (Datei liegt vor, nur auf Testdatenbanken geprüft, live erst
   nach Freigabe; bestehende Aufgaben bleiben `NULL` und gelten als „complex“). Etappen 4 (Rest) bis 8 offen.
   **Offene Anforderung 4d (Frontend):** Die Komplexitätsauswahl fehlt noch beim Delegieren von Teilaufgaben und bei
   Team-Tasks. Im Frontend gibt es dafür bisher kein Formular; Delegation und `create_team_task` laufen nur über REST
   und die MCP-Werkzeuge (dort getestet). Umgesetzt sind Erstellen, Ändern und TaskDetail mit NULL-Hinweis. Nicht erledigt.
10. **Migrationen nur nach Freigabe (ADR 0032, 2026-12-15):** Der Start prüft nur das Schema und verweigert bei
   fehlender, veralteter oder unbekannter Revision. `aicc migrate --target <rev>` mit Port- und Sperrprüfung,
   Integritäts- und Fremdschlüsselprüfung, Sicherung über `Connection.backup()` mit Rücksicherungstest und
   Nachprüfung. Offen: Ein Backend aus einem Programmstand vor ADR 0032 hält die Sperre nicht.

## 5. Bekannte Einschränkungen

- Projektordner werden rein textuell verglichen (ADR 0029): symbolische Links und Junctions auf denselben Ordner
  gelten als verschiedene Ordner.
- Keine Authentifizierung – deshalb lauscht alles nur auf 127.0.0.1.
- Durchgesetzt wird bisher nur `exec.shell` (Voraussetzung für CLI-Läufe; lokale Modelle brauchen keine Rechte). Ein CLI-Agent hat die Rechte des
  Benutzerkontos – feinere Grenzen folgen über die Permission-Mechanismen der Agenten-CLIs und Worktrees.
- Der CLI-Adapter kann während eines Laufs keine Nachrichten empfangen und zeigt keine Tool-Aufrufe.
- Fortschritt in Prozent liefert kein bekannter Agent → wird als „unbekannt“ angezeigt.
- Bereiche Team Communication (eigene Seite), Workflow Builder, Discord, Memory, Security und
  Settings sind in der Navigation als „geplant“ markiert und noch nicht umgesetzt.
- Die Secret-Erkennung ist heuristisch; `gitleaks` als zusätzlicher Schutz wird empfohlen.
- Claude Code: Tokens und das angemeldete Konto kommen nur, wenn die Telemetrie je Konto eingerichtet ist;
  Kosten sind Schätzungen von Claude Code, nicht die Abrechnung. Der Kontowechsel wirkt für neu geöffnete
  Terminals, laufende Sitzungen behalten ihr Konto. Die Claude-App (Chat) ist nicht beobachtbar.
- Lokale Modelle: Ein Lauf ist eine einzelne Anfrage an Ollama (kein Werkzeuggebrauch, kein Dateizugriff). Wie viel
  Grafikspeicher ein Modell braucht, prüft das Command Center noch nicht. Die Warteschlange begrenzt nur die Anzahl
  gleichzeitiger Läufe.
- MCP-Server: Ob lange Wartezeiten in `delegate_task` an das Werkzeug-Zeitlimit von Claude Code stoßen, ist noch nicht
  geprüft (ADR 0013).
- Desktop-App: Das Backend läuft nach dem Schließen des Fensters weiter (für Hooks und Läufe). Beenden geht über
  „Command Center beenden …“ in der Seitenleiste.
