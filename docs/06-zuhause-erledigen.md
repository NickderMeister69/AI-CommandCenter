# 06 – Zuhause erledigen (offene Windows-Schritte)

Stand: 08.12.2026, 16:45 (v0.11.0). Grund: Auf dem Firmengerät hat die Einrichtung nur teilweise funktioniert.

**Projekt kommt als ZIP** (`AI-CommandCenter-v0.11.0.zip`). Entpacken an einen festen Ort außerhalb von OneDrive,
z. B. `C:\Projekte\AI CommandCenter`. Der Desktop wird unter Windows 11 oft mit OneDrive synchronisiert, und das
verträgt sich schlecht mit Datenbank und Git-Worktrees.
`backend\.venv`, `frontend\node_modules` und die Datenbank sind bewusst nicht dabei, die erzeugt `setup.ps1` neu.
Dateien aus einem heruntergeladenen ZIP markiert Windows als „aus dem Internet“. Einmal im entpackten Ordner
ausführen: `Get-ChildItem -Recurse | Unblock-File`.

Diese Datei sammelt alles, was hier **nicht** geklappt hat oder nicht prüfbar war. Zuhause die Schritte unten
ausführen und danach Claude den Projektordner wieder lesen lassen – die Ergebnisse landen als Dateien im Ordner.

## 1. Was auf dem Firmengerät nicht geklappt hat

| # | Was | Befund | Vermutete Ursache |
|---|---|---|---|
| F-1 | `scripts/setup.ps1` – Backend-Pakete | `backend\.venv` wurde angelegt, aber **0 Pakete** installiert; Setup brach ab | Firmennetz prüft TLS-Verbindungen mit eigenen Zertifikaten (Sophos) → uv vertraut ihnen nicht |
| F-2 | `scripts/setup.ps1` – Python | uv nahm das **Microsoft-Store-Python** (`WindowsApps`) | Kein uv-verwaltetes Python vorhanden |
| F-3 | `scripts/setup.ps1` – Frontend-Pakete | `frontend\node_modules` fehlt | Folge von F-1 (Abbruch), evtl. zusätzlich TLS wie F-1 |
| F-4 | `scripts/setup.ps1` – Datenbank | `backend\data` fehlt | Folge von F-1 |
| F-5 | Inventur `tools/inventory/Invoke-AiccInventory.ps1` | keine Ergebnisdatei in `docs\inventory\` | nicht gelaufen oder abgebrochen (alte Version durchsuchte ganz C:\ – sehr langsam) |
| F-6 | `check.ps1`, `start.ps1`, `init-git.ps1` | nicht ausgeführt | setzen F-1 bis F-4 voraus |

Bereits angepasst (liegt im Ordner): `setup.ps1` protokolliert jetzt nach `logs\`, wiederholt Downloads bei
Zertifikatsfehlern mit dem Windows-Zertifikatsspeicher, nutzt ein uv-verwaltetes Python und ersetzt eine
Store-Python-`.venv`. Die Inventur durchsucht nur noch das Benutzerprofil (ohne AppData).

**Keines der Windows-Skripte wurde bisher erfolgreich unter Windows ausgeführt.** Backend und Frontend selbst sind
unter Linux vollständig getestet.

## 2. Zuhause ausführen (PowerShell im Projektordner)

Vorher: ZIP entpacken (siehe oben) und in diesem Ordner eine PowerShell öffnen.

```powershell
# 1. Inventur (nur lesen) → docs\inventory\inventory-local.md / .json
powershell -ExecutionPolicy Bypass -File .\tools\inventory\Invoke-AiccInventory.ps1

# 2. Einrichtung → logs\setup-<Zeit>.log
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1 -InstallMissing

# 3. Alle Prüfungen (Backend + Frontend)
powershell -ExecutionPolicy Bypass -File .\scripts\check.ps1 *> .\logs\check.log

# 4. Starten und im Browser ansehen: http://127.0.0.1:5173
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1

# 5. Nur wenn Schritt 3 grün war: Git anlegen + erster Commit
powershell -ExecutionPolicy Bypass -File .\scripts\init-git.ps1 -Name "Dein Name" -Email "deine@mail"
```

Voraussetzungen auf dem Heim-PC: Node.js ≥ 22.12 (`winget install OpenJS.NodeJS.LTS`), Git. uv und Python
installiert Schritt 2 selbst.

## 3. Was Claude danach lesen soll

Projektordner verbinden und sagen: „Lies `docs/06-zuhause-erledigen.md` und die Ergebnisse.“ Relevante Dateien:

- `docs\inventory\inventory-local.md` und `.json` – installierte Agenten/CLIs, Ollama, GPU, MCP-Server, Agentbus-Fundorte
- `logs\setup-*.log` – Einrichtung
- `logs\check.log` – Prüfungen
- Fehlermeldungen aus `start.ps1` ggf. abfotografieren oder kopieren

Die Inventur ersetzt Rechnername und Benutzerpfad und gibt keine Secrets aus – trotzdem vor dem Weitergeben kurz
ansehen.

## 4. Was zuhause zusätzlich geklärt werden sollte

| Nr. | Frage |
|---|---|
| O-1 | ✅ geklärt: Das Command Center läuft auf dem Heim-PC. |
| O-2 | ✅ geklärt: rein privates Projekt. |
| O-3 | Pfad des Agentbus (Ordner verbinden, damit Claude ihn analysieren kann) |
| O-4 | GitHub-Repository: Name, privat/öffentlich |
| O-5 | Welche Abos/Modelle sind verfügbar? |

## 5. Neu seit 09:45 – zuhause zusätzlich ausprobieren

Die Ausführungsschicht ist dazugekommen (Projekte, Läufe, automatische Prüfungen). Unter Windows noch ungetestet:

1. Im **Project Hub** ein Projekt anlegen (Arbeitsordner = irgendein Testordner) mit einer Prüfung,
   z. B. Befehl `python -c "print('ok')"`.
2. Im **Agent Manager** einen Agenten mit Adapter „Allgemeines CLI-Programm“, Befehl z. B. `python C:\pfad\agent.py`
   und Berechtigung `exec.shell` anlegen, dann „Verbindung prüfen“.
3. Aufgabe mit diesem Projekt anlegen, Agent zuweisen, **Lauf starten**, Live-Ausgabe beobachten.
4. Einen zweiten Lauf mit einem Skript starten, das lange läuft (`time.sleep(60)`), und **Lauf abbrechen** –
   prüfen, dass im Task-Manager von Windows kein Python-Prozess übrig bleibt (Prozessbaum-Abbruch per `taskkill`).
5. „Projektprüfungen ausführen“ → Qualitätsgate.

Bei Problemen: Ausgabe des Backend-Fensters und `backend\data\runs\<id>.log` weitergeben.

## 6. Claude Code einrichten: beide Konten, Kontowechsel, Tokens (Stand v0.4.0)

Ziel: Wenn du Claude Code ganz normal benutzt, zeigt das Command Center live Haupt-Agent, Subagenten,
Werkzeuge, Freigaben **und Tokens**; oben rechts siehst du, welches Konto Standard ist und mit welcher
E-Mail es angemeldet ist, und wechselst mit einem Klick.

**Grundlage:** Jedes Konto bekommt einen eigenen Konfigurationsordner (`CLAUDE_CONFIG_DIR`). Nur so können
beide Konten gleichzeitig angemeldet bleiben und per Klick gewechselt werden. Abmelden und neu anmelden im
selben Ordner (`/login`) funktioniert auch, dann gibt es aber nur ein Konto im Command Center.

```powershell
# 1. Zweites Konto einmalig in eigenem Ordner anmelden (öffnet den Browser zur Anmeldung)
$env:CLAUDE_CONFIG_DIR = "$HOME\.claude-arbeit"; claude auth login
Remove-Item Env:CLAUDE_CONFIG_DIR

# 2. Anbindung je Konto einrichten (Hooks + Telemetrie, legt das Konto im Command Center an)
.\scripts\install-claude-hooks.ps1 -Account privat -Capture full
.\scripts\install-claude-hooks.ps1 -Account petaFuel -Capture metadata -ConfigDir "$HOME\.claude-arbeit"

# Kontrolle / Entfernen
.\scripts\install-claude-hooks.ps1 -Status
.\scripts\install-claude-hooks.ps1 -Status -ConfigDir "$HOME\.claude-arbeit"
.\scripts\install-claude-hooks.ps1 -Uninstall
```

Alternativ ohne Skript: auf der Seite „Claude Code“ unter „Konten“ das Konto anlegen und
„Anbindung einrichten“ klicken. Danach: Command Center starten (`start.ps1`) und **Claude Code neu starten**.

Prüfen und berichten:
1. Zeigt der Schalter oben rechts beide Konten mit der richtigen E-Mail? (kommt aus `claude auth status`)
2. Klick auf das andere Konto, dann **neues** Terminal öffnen und `claude auth status --text` ausführen:
   Ist es das gewählte Konto? (Bereits offene Terminals behalten das alte Konto – das ist so gewollt.)
3. „Claude Code starten“ auf einer Kontokarte: Öffnet sich ein Fenster mit dem richtigen Konto?
4. Erscheinen Tokens wenige Sekunden nach einer Antwort von Claude Code? Stimmen sie ungefähr mit `/cost` bzw.
   `/usage` in Claude Code überein? Erscheint „angemeldet als …“ in der Sitzung?
5. Werden Tokens eines Subagenten beim Subagenten angezeigt? (braucht Claude Code ab v2.1.310)
6. Erscheint die Sitzung, wechseln Agenten zwischen „arbeitet“, „bereit“, „beendet“, und erscheint
   „wartet auf dich“ bei Freigaben?
7. Bremst Claude Code spürbar, oder läuft es ungestört weiter, wenn das Command Center **nicht** läuft?
8. Funktioniert es auch im Claude-Code-Bereich der Desktop-App bzw. in der IDE-Erweiterung?
9. Seite **Agentennetz**: Erscheint jede Sitzung als Kugel in der Farbe ihres Kontos und hängen die Subagenten
   als Kapseln daran, sobald Claude Code sie startet? Laufen die Impulse über die Verbindungen, solange sie arbeiten? Bleibt es bei
   vielen Subagenten übersichtlich?

Hinweise:
- Die Oberfläche nutzt die Windows-Schrift „Segoe UI Variable“ und ist bewusst immer dunkel.
- Hat eine `settings.json` schon eine eigene OpenTelemetry-Konfiguration, bricht die Einrichtung ab, statt sie zu
  überschreiben. Dann `-NoTelemetry` verwenden oder mir die Datei (ohne Geheimnisse) zeigen.
- Die Telemetrie sendet E-Mail und Verbrauchsdaten nur an das lokale Command Center, nicht an Dritte. Das Projekt
  ist privat (O-2). Ein Firmenkonto bindest du deshalb besser nicht an.

Bei Problemen: Ausgabe von `-Status`, das Backend-Fenster und ggf. `claude auth status` (ohne Token-Angaben)
weitergeben.

## 7. Lokale Modelle als Agenten und Claude Code als Chef (Stand v0.8.0)

Ziel: Claude Code gibt Teilaufgaben an lokale Modelle (Ollama), liest das Ergebnis und prüft es. Du siehst das live
im Agentennetz als Linie von der Sitzung zum lokalen Agenten.

```powershell
# 1. Ollama installieren (falls nicht vorhanden) und ein Modell holen
winget install Ollama.Ollama
ollama pull qwen2.5:7b          # Beispiel; passend zu 8 GB Grafikspeicher

# 2. Anbindung je Konto neu einrichten – trägt jetzt zusätzlich den MCP-Server „aicc“ ein
.\scripts\install-claude-hooks.ps1 -Account privat -Capture full
claude mcp list                  # „aicc“ sollte erscheinen
```

Alternativ auf der Seite „Claude Code“ bei der Kontokarte „Anbindung einrichten“ klicken. Danach Command Center
starten und **Claude Code neu starten**.

Prüfen und berichten:
1. Seite **Agenten** → Adapter „Ollama (lokales Modell)“: Erscheinen deine installierten Modelle in der Liste?
   Agent anlegen, „Verbindung prüfen“ → „bereit“?
2. Aufgabe anlegen (ohne Projekt), lokalen Agenten zuweisen, **Lauf starten**: Kommt die Antwort Stück für Stück?
   Stehen danach Input-/Output-Tokens beim Lauf?
3. Zwei Läufe kurz hintereinander starten: Wartet der zweite (Live Monitor: „Grafikkarte belegt – Lauf wartet in der Warteschlange“), statt parallel zu laufen?
4. In Claude Code (neu gestartet) schreiben: „Zeig mir den Status vom Command Center.“ – Fragt Claude Code nach der
   Freigabe für `mcp__aicc__status` und listet die Agenten auf?
5. „Lass das lokale Modell diesen Text zusammenfassen: … und prüfe das Ergebnis.“ – Erscheint die Aufgabe im
   Command Center (Ersteller: Orchestrator), läuft sie, und schließt Claude Code sie per Review ab?
6. **Agentennetz:** Erscheint eine gestrichelte Linie von der Claude-Code-Sitzung zum lokalen Agenten, die fließt,
   solange er arbeitet?
7. Bricht Claude Code bei langen Antworten mit einem Zeitlimit ab? Dann melden (Hinweis: `wait_seconds` kleiner).

Hinweise:
- Lokale Modelle lesen keine Dateien und führen nichts aus. Claude Code muss den nötigen Text mitgeben.
- Claude Code kann über den MCP-Server nur lokale Modelle ohne Rechte anlegen. Agenten mit Shell-Recht legst nur du an.
- MCP-Server entfernen: `claude mcp remove aicc -s user` (oder `install-claude-hooks.ps1 -Uninstall`). Mit `-NoMcp`
  richtet das Skript ihn gar nicht erst ein.

## 8. Claude Code als Agent im Command Center (Stand v0.9.0)

Ziel: Das Command Center startet Claude Code selbst für eine Aufgabe, mit genau den Rechten, die du dem Agenten gibst.

1. **Projekte:** ein Projekt mit einem Testordner anlegen, z. B. einer Kopie eines kleinen Repos.
2. **Agenten:** Adapter „Claude Code“ wählen, Konto auswählen, Berechtigung nur `fs.read`, „Max. Schritte“ z. B. 10,
   „Max. Kosten“ z. B. 0.50. Dann „Verbindung prüfen“ → „bereit, angemeldet als …“?
3. Aufgabe im Projekt anlegen („Beschreibe kurz, was dieses Projekt macht“), Agent zuweisen, **Lauf starten**.
   Prüfen:
   - Erscheinen im Protokoll die Startzeile (Version, Modell, Werkzeuge), Text und „→ Read …“-Zeilen live?
   - Stehen Ergebnis, Tokens und geschätzte Kosten danach in Aufgabe und Verbrauch?
4. Gegenprobe: Aufgabe „Lege eine Datei test.txt an“ mit demselben Agenten (nur `fs.read`). Erwartung: Claude Code
   darf nicht schreiben, und es entsteht keine Datei. Das Werkzeug fehlt ganz, deshalb meldet Claude Code das
   entweder im Ergebnis oder das Protokoll zeigt „Verweigert (fehlende Berechtigung): …“.
5. Lauf abbrechen: Bleibt kein `claude`- oder `node`-Prozess im Task-Manager übrig?
6. Falls der Lauf sofort mit einer Meldung zu `--tools` scheitert, die Zeile aus dem Protokoll weitergeben. Die
   Werkzeugnamen Glob und Grep sind unter Windows laut Doku Teil des Standardsatzes, aber noch nicht real geprüft.

Hinweis: Die Hooks deines Kontos laufen mit. Ein Lauf erscheint deshalb zusätzlich als Sitzung unter „Claude Code“
und im Agentennetz.

## 9. Desktop-App: .exe, Autostart, linker Monitor (Stand v0.10.0)

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-exe.ps1 -Autostart
```

Prüfen und berichten:
1. Entsteht `AI Command Center.exe` im Projektordner, und öffnet ein Doppelklick ein Fenster ohne Adressleiste,
   maximiert auf dem **linken Monitor**? Ist dabei kein Konsolenfenster zu sehen?
2. Zweiter Doppelklick: Öffnet sich nur das Fenster erneut, ohne Fehlermeldung?
3. Abmelden und wieder anmelden: Startet das Command Center von selbst auf dem linken Monitor?
4. Bei unterschiedlicher Skalierung der Monitore (z. B. 100 % und 125 %): Passt die Fenstergröße?
5. Unten in der Seitenleiste „Command Center beenden …“: Beendet sich alles, und startet ein Doppelklick auf die
   .exe es wieder?
6. Falls etwas nicht klappt: `backend\data\logs\desktop.log` weitergeben.

**Geändert:** Die .exe öffnet kein App-Fenster mehr, sondern den Standardbrowser (http://127.0.0.1:8765). Der
Autostart (`--autostart`) startet nur das Backend unsichtbar, zusammen mit einem Symbol in der Taskleiste zum Öffnen,
Ein- und Ausschalten. Die Punkte 1, 3 und 4 oben betreffen deshalb nur noch `python -m aicc desktop` ohne
`--no-window`.
Autostart entfernen: `.\scripts\install-autostart.ps1 -Remove`.

## 10. Worktrees und Freigaben (Stand v0.10.0)

1. Projekt auf ein Git-Repository mit mindestens einem Commit zeigen lassen. „In eigenem Git-Worktree arbeiten“
   bleibt angehakt.
2. Claude-Code-Agent mit `fs.read` und `fs.write` anlegen und eine kleine Änderung als Aufgabe geben.
3. Prüfen:
   - Bleibt dein Projektordner unverändert?
   - Zeigt die Aufgabe unter „Arbeitsbereich und Freigaben“ die Änderungen und den Diff?
4. Aufgabe abschließen, dann „Übernehmen anfragen“ und „Freigeben“. Landet der Commit mit deinem Namen
   (ohne Co-Autor) im Projekt?
5. Über Claude Code (MCP): „Frag die Übernahme für Aufgabe … an.“ Erscheint die Freigabe in der Aufgabe als
   „angefragt von Claude Code“, und kann nur du sie freigeben?

## 11. Erst nach diesen Schritten möglich

- Windows-Abnahme von Phase 1 (siehe `00-stand-und-naechste-schritte.md`).
- Freigaben zusätzlich über Discord (Phase 7).
- Agentbus-Analyse.
- Feinschliff des Kontowechsels nach deinem Test unter Windows (z. B. ob Explorer/Startmenü die neue
  Umgebungsvariable sofort übernehmen).

## 11. Gleiche Umgebung in allen Claude-Konten (Stand 2026-12-08)

Jedes Konto hat einen eigenen Konfigurationsordner (`C:\Users\<Name>\.claude`, `C:\Claude Arbeit`, `C:\Claude Privat`).
Damit ein Kontowechsel nichts verliert, sind in den Kontoordnern folgende Einträge **Verzeichnis-Junctions** auf den
Standardordner (keine Administratorrechte nötig, `New-Item -ItemType Junction`):
`agents`, `skills`, `commands`, `plugins`, `projects` (Notizen/Gedächtnis), `output-styles`. Die globale `CLAUDE.md`
ist als Hardlink geteilt.

`settings.json` bleibt je Konto eine eigene Datei, weil Hooks und Telemetrie die Kontobezeichnung tragen. Die übrigen
Schlüssel (Plugins, Rechte, Modell, Theme …) wurden einmalig aus dem Standardordner übernommen (Sicherung:
`settings.json.bak-vor-sync`). **Spätere Änderungen an Einstellungen gelten nur im Konto, in dem sie gemacht werden.**

Der Agent „Sonnet“ nutzt `follow_account` (ADR 0014, Nachtrag) und läuft mit dem Konto der zuletzt aktiven Sitzung.
