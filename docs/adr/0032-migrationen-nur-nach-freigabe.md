# ADR 0032 – Migrationen nur nach ausdrücklicher Freigabe

Status: angenommen (2026-12-15, Entscheidung des Benutzers) · Bezug: ADR 0026, ADR 0030,
[PHASE2_PLAN](../konsolidierung-2.0/PHASE2_PLAN.md)

## Kontext

Bisher hat das Backend beim Start `run_migrations` aufgerufen und die Datenbank ohne Rückfrage auf den neuesten
Stand (`head`) gebracht. Jeder Neustart, auch ein Autostart nach der Anmeldung, konnte so Migrationen auf die
Live-Datenbank anwenden, die noch nicht freigegeben waren. Ein Beispiel ist Migration 0014 auf einem
Feature-Branch. Eine Sicherung gab es dabei nicht. Bei einem Fehler blieb unklar, in welchem Zustand die Datenbank war.

## Entscheidung

1. **Der Start migriert nie.** `create_app` prüft nur das Schema (`ensure_schema_current`), bevor die Engine
   angelegt wird. Bei fehlender Datei, leerer Datenbank, veralteter oder unbekannter Revision wird der Start mit
   einer eindeutigen Meldung verweigert (`SchemaError`). Es gibt keine automatische Reparatur, kein Downgrade und
   keinen Rückfall auf die alte automatische Migration.
2. **Migration nur über die Kommandozeile mit festem Ziel:**

   | Befehl | Wirkung | Exitcode |
   |---|---|---|
   | `python -m aicc migrate` oder `migrate --status` | Zeigt nur den Status (Revision, Head, ausstehend), ändert nichts, legt nichts an | 0 aktuell, 3 sonst |
   | `python -m aicc migrate --target <revision>` | Migriert genau bis zu dieser Revision. `head` nur, wenn ausdrücklich angegeben | 0, 4 abgelehnt, 5 fehlgeschlagen |
   | `python -m aicc migrate --fresh-only --target head` | Legt nur eine nachweislich leere Datenbank an (fehlende Datei oder keine Tabellen) | 0 oder 4 |

   Abgelehnt werden unbekannte Ziele, Ziele vor der aktuellen Revision (kein Downgrade), eine unbekannte aktuelle
   Revision, eine leere Datenbank ohne `--fresh-only` und `--fresh-only` auf einer nicht leeren Datenbank.
   `--fresh-only` ohne `--target` ist ein Bedienfehler (Exitcode 2).
3. **Ablauf einer Migration (`aicc.db.migrate_to`):**
   1. Port des Backends prüfen. Ist er belegt, läuft vermutlich ein Backend, und die Migration wird abgelehnt.
   2. Sperre `<db>.lock` exklusiv nehmen (Betriebssystemsperre, ohne Warten). Ist sie belegt, wird abgelehnt.
   3. Vorprüfung: `PRAGMA integrity_check` und `PRAGMA foreign_key_check`. Bei einem Fehler wird abgelehnt.
   4. Sicherung mit SQLite `Connection.backup()` nach `<db-ordner>/backups/<name>-vor-<ziel>-<zeit>.db`.
   5. Sicherung prüfen: Sie wird in eine temporäre Datenbank zurückgespielt. Dann werden Integrität, Fremdschlüssel,
      Revision und Zeilenzahl jeder Tabelle mit der Quelle verglichen. Bei einer Abweichung wird abgelehnt, und die
      Datenbank bleibt unverändert.
   6. `alembic upgrade <ziel>`.
   7. Nachprüfung: Revision gleich Ziel, Integrität und Fremdschlüssel in Ordnung, Zeilenzahlen der vorher
      vorhandenen Tabellen unverändert.

   Scheitert Schritt 6 oder 7, bricht die Migration mit `MigrationFailed` ab und nennt den Pfad der geprüften
   Sicherung. Die Sperre wird in jedem Fall wieder freigegeben (`finally`). Stirbt der Prozess, gibt das
   Betriebssystem die Sperre frei.
4. **Gegenseitiger Ausschluss:** Ein laufendes Backend hält dieselbe Sperre während seiner gesamten Laufzeit und prüft
   das Schema unter der Sperre noch einmal. Damit schließen sich Backend-Start und Migration gegenseitig aus, und
   zwei Migrationen können nicht gleichzeitig laufen.
5. **Desktop-App und `serve` – Exitcodes:**

   | Code | Bedeutung |
   |---|---|
   | 0 | normal beendet |
   | 1 | sonstiger Startfehler, z. B. Port belegt; bei der Desktop-App auch: Server antwortet nach 60 s nicht |
   | 2 | Desktop-App: Oberfläche fehlt (`frontend/dist`) |
   | 3 | Schemafehler: Schema fehlt, ist veraltet oder unbekannt – manuelle Migration nötig |
   | 4 | Sperre belegt: eine Migration oder ein anderes Backend läuft |

   uvicorn beendet jeden Startfehler mit 3; `serve` trennt danach selbst nach Ursache (Schema, Sperre, sonst 1).
   Die Desktop-App protokolliert nach 60 s ohne Antwort ihres Servers einen Fehler („antwortet nach 60 s nicht“) und
   wartet dann auf das Ende des Server-Threads; beendet wird nichts, und „Backend läuft ohne Fenster“ erscheint nur,
   wenn der Server antwortet. Eine so hängende Desktop-App hält die Sperre weiter, bis ihr Prozess endet; eine
   Migration wird dann mit 4 abgelehnt. Vor einer Migration die Desktop-App kontrolliert beenden (Fenster bzw.
   „Beenden“; reagiert sie nicht, den Prozess von Hand beenden).
   Nach „Beenden“ wartet die Desktop-App höchstens 5 s (`aicc.config.SHUTDOWN_TIMEOUT`, uvicorn `timeout_graceful_shutdown`)
   auf offene Anfragen und Verbindungen, bricht sie dann ab und gibt die Sperre frei (Laufabbruch zusätzlich
   höchstens 15 s, `RunManager.shutdown`). Das begrenzt nur das Beenden: eine laufende, aber hängende App ohne
   „Beenden“ hält die Sperre weiter. `aicc serve` (uvicorn.run) nutzt seit R1 dasselbe Zeitlimit.
6. **Einrichtung (`scripts/setup.ps1`):** Zuerst wird `migrate --status` aufgerufen. Ist die Datenbank aktuell, ist
   nichts zu tun. Sonst folgt `migrate --fresh-only --target head`. Das legt nur eine leere Datenbank an. Eine
   bestehende, veraltete Datenbank wird nicht migriert. Der Schritt meldet einen Fehler mit Hinweis auf den
   Befehl `migrate --target`.
7. **Tests** migrieren ihre Testdatenbanken ausdrücklich (`tests.conftest.migrate_db`). Eine Autouse-Fixture setzt
   `AICC_DATABASE_URL` auf eine temporäre Datei. Außerdem lässt sie jeden `sqlite3.connect` auf `backend/data/`
   scheitern. `run_migrations(engine)` bleibt nur für Tests und interne Aufrufe.

## Upgrade-Ablauf (Betrieb)

1. Backend beenden (Seitenleiste „Beenden“ oder Desktop-App schließen). Auch eine hängende Desktop-App, die nicht
   antwortet, hält die Sperre und muss beendet sein.
2. `uv run python -m aicc migrate --status` zeigt Revision und ausstehende Migrationen.
3. Ausstehende Migrationen prüfen (Code, Release-Notizen) und freigeben.
4. `uv run python -m aicc migrate --target <revision>` aufrufen. Die ausgegebene Sicherung aufbewahren.
5. Backend starten.

Wiederherstellung nach einem Fehler: Backend beendet lassen und die genannte Sicherung an die Stelle der Datenbank
kopieren. Dabei vorhandene `-wal`- und `-shm`-Dateien der alten Datenbank vorher entfernen.

Absturz oder Abbruch während der Migration (Strg+C, Stromausfall): Die Sperre gibt das Betriebssystem frei.
`migrate --status` zeigt danach den Stand. Bei „unbekannt“ oder einem Lesefehler die zuletzt ausgegebene bzw.
neueste Sicherung in `data/backups/` wie oben zurückspielen. Exitcode 5 nach dem Upgrade (Nachprüfung) heißt: die
Datenbank kann schon auf dem Ziel stehen – erst `--status` prüfen, dann über die Wiederherstellung entscheiden.

Grenzen: Gegen ein Backend mit Code von vor ADR 0032 schützt nur die Portprüfung (es kennt die Sperre nicht), und
die prüft nur Host und Port aus der eigenen Konfiguration. Vor der ersten Migration solche Backends und den Launcher
beenden. Der Status zeigt den absoluten Datenbankpfad: der Standardpfad ist relativ zum Arbeitsordner `backend`.

Launcher (`tools/launcher/AiccLauncher.cs`): Er wartet auf `/api/health`, 60 s im Normalfall und 5 min beim Erststart.
Erststart heißt: Vor dem Start fehlt `backend\.venv`, `uv` richtet die Umgebung also erst ein. Antwortet innerhalb des
Zeitlimits ein Backend (auch ein anderes), ist der Start erfolgreich. Alle Fristen sind echte Zeit (`Stopwatch`):
Die Dauer der Health-Anfragen zählt mit, und keine Anfrage läuft über die Frist hinaus (Überschreitung höchstens
eine letzte Anfrage von 100 ms). Grenze des kurzen Zeitlimits: `uv run --frozen` gleicht die Umgebung bei jedem
Start mit `uv.lock` ab. Bringt ein Update neue Abhängigkeiten, installiert uv sie trotz vorhandener `.venv` nach;
bei langsamem Netz reichen 60 s dann womöglich nicht, und der Launcher meldet einen Fehler, obwohl das Backend kurz
danach bereit ist. Abhilfe: nach einem Update einmal `uv sync` im Ordner `backend` ausführen oder den Launcher
erneut starten. Eine Erkennung dieses Falls (etwa über Zeitstempel) ist bewusst nicht eingebaut, weil das Verhalten
von uv dafür nicht belegt ist. Sonst gilt:
- Exitcode 3: sofort eine Meldung mit `migrate --status`.
- Exitcode 4: noch bis zu 10 s warten, denn bei zwei gleichzeitigen Starts (zweiter Autostart, „Einschalten“ während
  eines Starts) endet der Verlierer mit 4, während der andere bereit wird – dann keine Meldung. Danach eine Meldung
  „Sperre belegt (Migration oder anderes Backend)“.
- Andere Codes: sofort eine allgemeine Meldung mit Exitcode und Logpfad.
- Zeitlimit ohne Antwort: Meldung „antwortet seit … s nicht“; ein noch laufender Prozess wird nicht beendet.
In allen Fehlerfällen öffnet `Open()` keinen Browser und liefert `false`; ein zweiter Aufruf (bei laufendem Tray-Symbol)
endet dann mit Exitcode 1. Solange der eigene Backend-Prozess noch läuft, startet der Launcher keinen zweiten.
Prozesse anderer Launcher-Instanzen kennt er nicht; dort schützen Health-Prüfung und Sperre im Backend, gegen ein
Backend von vor ADR 0032 nur die Health- und Portprüfung. Die Meldung erscheint aus einem Pool-Thread als MessageBox
ohne Besitzerfenster; sie blockiert das Tray-Symbol nicht, kann aber hinter anderen Fenstern liegen. Tests:
`scripts/test-launcher.ps1` (Teil von `scripts/check.ps1`) mit Ersatz-Server und Ersatz-Prozessen; das 5-min-Limit
wird dort verkürzt geprüft, die Zeitmessung mit 1,5–3 s langen Fristen samt Grenzfällen. Die echte MessageBox und der echte Autostart sind nur von Hand prüfbar.

## Alternativen

- **Automatisch migrieren, aber vorher sichern:** Damit würde trotzdem ohne Freigabe migriert. Verworfen.
- **Start mit Warnung statt Abbruch:** Der Code liefe dann gegen ein falsches Schema, was zu Folgefehlern bis hin zu
  Datenverlust führen kann. Verworfen.
- **Sperre über eine PID-Datei:** Stirbt der Prozess, bleibt die Datei stehen und blockiert alles. Die Sperre des
  Betriebssystems wird dagegen sicher freigegeben.

## Konsequenzen

- Nach einem Update mit neuer Migration startet das Backend erst, wenn jemand ausdrücklich migriert hat. Die
  Fehlermeldung nennt den Befehl.
- Jede Migration erzeugt eine Sicherung im Ordner `backups/` neben der Datenbank. Aufräumen ist Handarbeit.
- **Offen:** Ein Backend aus einem Programmstand vor ADR 0032 hält die Sperre nicht. Gegen ein solches Backend
  schützt nur die Portprüfung, und nur auf dem eingestellten Port.
- **Offen:** Eine echte Beschädigung der Datei, die `integrity_check` meldet, ist im Test simuliert (gekennzeichnet).
  Getestet sind echte Fremdschlüsselverstöße und unlesbare Dateien.
- Nur SQLite wird migriert. Für andere Datenbanken lehnt `migrate_to` ab.
