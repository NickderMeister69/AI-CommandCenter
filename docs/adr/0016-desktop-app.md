# ADR 0016 – Desktop-Start als .exe mit Autostart und fester Monitorwahl

**Status:** angenommen, 08.12.2026

## Kontext
Der Benutzer will das Command Center als .exe, die bei der Windows-Anmeldung startet und sich immer auf seinem
linken Monitor öffnet. Bisher liefen Backend und Vite-Entwicklungsserver in zwei Konsolenfenstern
(`start.ps1`).

## Entscheidung
1. **Das Backend liefert die gebaute Oberfläche selbst aus** (`frontend/dist`, `AICC_FRONTEND_DIST`). Unbekannte
   Seitenpfade wie `/tasks/123` bekommen `index.html`, `/api` und `/ws` haben Vorrang. Die eigene Adresse
   (`http://127.0.0.1:8765`) gilt als zulässiger Origin. Fremde Origins werden weiterhin abgelehnt (ADR 0009).
2. **`python -m aicc desktop`:**
   - Läuft das Backend noch nicht, startet es in diesem Prozess und läuft im Hintergrund weiter, auch nach dem
     Schließen des Fensters (Hooks, Telemetrie und Läufe brauchen es).
   - Läuft es schon, wird nur das Fenster geöffnet.
   - Protokoll in `backend/data/logs/desktop.log`.
3. **Fenster:** Microsoft Edge (Ersatz: Chrome) im App-Modus (`--app=<url>`) mit eigenem Profil
   (`--user-data-dir`). So gibt es keine Tabs und keine Adressleiste, und der normale Browser bleibt unberührt.
4. **Monitorwahl:**
   - Die Monitore werden über die Win32-API ermittelt (`EnumDisplayMonitors`, `GetMonitorInfoW`), mit DPI-Bewusstsein
     pro Monitor.
   - `AICC_DESKTOP_MONITOR` bzw. `--monitor`: `left` (Standard, kleinste x-Position), `right`, `primary` oder eine
     Nummer von links.
   - Das Fenster startet mit `--window-position`/`--window-size` im Arbeitsbereich dieses Monitors. Danach wird es
     über `SetWindowPos` und `ShowWindow` dorthin gelegt und maximiert. Das passiert auch dann, wenn das Profil eine
     andere Position gespeichert hat.
5. **.exe:**
   - `tools/launcher/AiccLauncher.cs` ist ein kleiner Starter ohne Konsolenfenster. Er startet
     `uv run --frozen python -m aicc desktop` im Ordner `backend` neben der .exe und meldet fehlende Voraussetzungen
     per Dialog.
   - `scripts/build-exe.ps1` baut die Oberfläche und kompiliert den Starter mit dem `csc.exe` von .NET Framework 4.x.
     Der ist auf Windows 10/11 vorhanden, es wird nichts heruntergeladen.
6. **Autostart:** `scripts/install-autostart.ps1` legt eine Verknüpfung im Autostart-Ordner des Benutzers an
   (`shell:startup`). `-Remove` entfernt sie wieder. Es werden keine Registry- oder Systemeinstellungen geändert.

## Alternativen
- **PyInstaller-Paket:** Auf dem Linux-Entwicklungsrechner nicht für Windows baubar, braucht zusätzliche
  Abhängigkeiten und große Dateien. Verworfen.
- **Electron oder Tauri:** Wären schwere neue Abhängigkeiten nur für ein Fenster. Verworfen.
- **pywebview:** Wäre eine zusätzliche Abhängigkeit. Edge im App-Modus ist auf Windows 11 vorhanden.

## Konsequenzen
- Doppelklick bzw. Anmeldung startet alles ohne sichtbare Konsole. Das Fenster erscheint maximiert links.
- Beenden über „Command Center beenden …“ unten in der Seitenleiste, mit Rückfrage. Das ruft
  `POST /api/system/shutdown` auf; diese Route gibt es nur in der Desktop-App. Laufende Läufe werden wie bei jedem
  Herunterfahren abgebrochen.
- **Getestet:**
  - Monitorwahl, Browser-Aufruf, Auslieferung der Oberfläche und Origin-Regel (Tests)
  - Oberfläche vom Backend im echten Browser
  - Starter: mit Mono und C# 5 kompiliert und ausgeführt
- **Unter Windows noch nicht geprüft:** Win32-Fensterplatzierung, `csc.exe`-Build, Autostart.
