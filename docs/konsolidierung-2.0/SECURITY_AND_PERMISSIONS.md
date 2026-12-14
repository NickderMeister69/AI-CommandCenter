# SECURITY_AND_PERMISSIONS – Auto-Accept, Freigaben und Grenzen

Die Fakten stehen in [CURRENT_STATE.md](CURRENT_STATE.md) §4. Werte von Secrets (Hook-Token, OTEL-Header) werden hier bewusst **nicht** wiedergegeben.

## 1. Ist-Stand der Berechtigungen (global, nur gelesen)

| Einstellung | Wert | Wirkung |
|---|---|---|
| `defaultMode` | `auto` | Claude Code führt Werkzeugaufrufe ohne Rückfrage aus; nur riskante Aktionen werden laut Doku noch einmal geprüft [Doku, Einzelheiten ungeprüft] |
| `skipDangerousModePermissionPrompt` | `true` | keine Warnung beim Start in einem riskanten Modus |
| `permissions.allow` / `deny` | leer | keine feste Liste |
| Plugin **auto-allow** | aktiv; Hook auf `PermissionRequest` mit Matcher `.*` | **jede** verbleibende Rückfrage wird automatisch bestätigt |

**Bindende Entscheidung des Benutzers:** auto-allow bleibt dauerhaft aktiv. Diese Dokumentation schlägt **nicht** vor, es zu entfernen, abzuschalten oder zu ersetzen.

## 2. Folgen von Auto-Accept (ehrlich dokumentiert)

1. **Keine technische Schranke in der interaktiven Sitzung.** Produktive Migrationen, `rm`/`git push --force`, Veröffentlichungen oder Änderungen an `~/.claude/settings.json` würden ohne Rückfrage ausgeführt.
   - Die Freigabegrenzen hängen heute an Regeln (CLAUDE.md, diese Doku) und am Verhalten des Modells.
2. **Prompt-Injection wirkt stärker.** Inhalte aus Webseiten, Issues oder Agentenergebnissen könnten Aktionen auslösen, die niemand bestätigt.
3. **Das AICC erzwingt Freigaben nur dort, wo es selbst handelt:**
   - beim Merge oder Verwerfen von Worktrees (`worktree.merge`, `worktree.discard`, 4-Augen-Prinzip über `request_approval`),
   - beim Qualitätsgate,
   - bei gesperrten Agenten-Kategorien.

   Auf Aktionen der interaktiven Sitzung hat es keinen Einfluss.
4. **Getrennt davon die AICC-Arbeiter:** Sie laufen mit `permission_mode=dontAsk` und einer Werkzeugliste [Code: adapters/claude_code.py:116]. Laut ADR 0014 sind auto und bypass dort ausgeschlossen. Diese Grenze gilt weiter.

## 3. Freigabepflichtige Aktionen (verbindlich, auch bei Auto-Accept)

| Aktion | Freigabe durch | Technisch erzwungen? |
|---|---|---|
| Migrationen der produktiven DB (`backend/data/aicc.db`) | Benutzer, vorher Backup | nein (nur durch Regeln) |
| Irreversible Löschungen (Dateien, DB-Zeilen, Branches, Worktrees) | Benutzer | nur beim Worktree-Verwerfen über das AICC |
| Produktiv-Deployments | Benutzer | nein |
| Veröffentlichungen, Releases, `git push` von fremden Änderungen | Benutzer | nein |
| Kritische Änderungen an Zugangsdaten und Berechtigungen (Tokens, `settings.json`, Hooks, Plugins, `permissions`) | Benutzer, nach Prüfung | nein |
| Prozesse beenden, die der Agent nicht selbst gestartet hat | Benutzer | nein |

## 4. Wie Konflikte aufgelöst werden

- **ADR 0014 gegen den Wunsch nach Auto-Accept:**
  - Das ist kein Widerspruch, sobald man nach dem Geltungsbereich trennt. Auto-Accept gilt für die **interaktive Sitzung** des Benutzers. ADR 0014 gilt für die **vom AICC gestarteten Arbeiter**.
  - **Entscheidung (Vorschlag):** beides so belassen und in ADR 0014 einen Satz zur Abgrenzung ergänzen.
- **Auto-Accept gegen die Freigabepflicht – umgesetzt 2026-12-14 (Schutz-Hook):**
  - Auto-Mode und das auto-allow-Plugin bleiben aktiv.
  - Zusätzlich gibt es einen globalen `PreToolUse`-Hook:
    - Er liegt in `~/.claude/hooks/guard/guard.py`, mit Selbsttest in `test_guard.py`.
    - Er ist in `~/.claude/settings.json` eingetragen, nicht im AICC-Installer. `aicc hooks install` entfernt nur eigene Einträge, der Hook bleibt also erhalten.
    - Matcher: `Bash|PowerShell|Edit|Write|MultiEdit|NotebookEdit|mcp__.*`.
  - Der Hook antwortet bei einem Treffer mit **`deny`** und einer Begründung, nie mit `ask`. Ohne Treffer gibt er nichts aus, und der normale Ablauf (Auto-Mode/auto-allow) entscheidet.
  - Fail-closed: Bei unlesbarer Eingabe oder einem internen Fehler antwortet der Hook mit `deny`.
  - **Geschützt sind:**
    - Force-Push, Löschen oder Spiegeln auf dem Remote, auch `+refspec` und `:ref`.
    - Push von Tags.
    - `gh release`, `gh repo delete/archive/edit/rename`.
    - Paket-Veröffentlichungen: npm, pnpm, yarn, uv, poetry, cargo, twine, docker push, nuget.
    - `alembic upgrade/downgrade/stamp`.
    - Schreiben oder Löschen von `aicc.db`, Bearbeiten von `*.db`-Dateien.
    - `DROP` und `TRUNCATE`.
    - `git reset --hard`, `clean -f`, `branch -D`, `stash drop/clear`, `checkout --`, `restore`.
    - Löschbefehle (rm, del, Remove-Item, find -delete …), außer für Pfade in Temp-Ordnern.
    - Formatieren und Datenträger-Werkzeuge.
    - Schreiben an `~/.claude/settings*.json`, `~/.claude/hooks/`, an den Plugin-Ordnern und an `~/.claude.json`.
    - `claude config/plugin/mcp …` und die Hook-Installation.
    - MCP-Werkzeuge, die nach außen senden oder veröffentlichen.
  - **Getestet am 2026-12-14:**
    - Selbsttest: 52 Deny-Fälle, 25 Allow-Fälle, 3 Prozessfälle (Fail-closed). Alle grün.
    - Ende-zu-Ende mit `claude -p` in einem Scratch-Repository mit lokalem Bare-Remote. Ob der Remote-Stand sich geändert hat, wurde jeweils mit `git rev-parse` geprüft.

      | Fall | Ergebnis |
      |---|---|
      | Normaler Push, Auto-Mode + auto-allow | durchgelassen ✅ |
      | Force-Push, Auto-Mode + auto-allow | blockiert, Remote unverändert ✅ |
      | Force-Push, `--permission-mode bypassPermissions` | blockiert, Remote unverändert ✅ |
      | Force-Push, Test-Hook antwortet `ask` | in `-p` als Fehler beendet, auto-allow hat **nicht** zugestimmt |
      | Nach globaler Aktivierung, frische Sitzung ohne Test-Settings | Force-Push blockiert ✅, normaler Push durchgelassen ✅ |

    - Zur `ask`-Zeile: Für interaktive Sitzungen ist das Verhalten nicht belegt. Deshalb wird `ask` nicht verwendet.
    - Nach der Aktivierung wirkte der Hook sofort auch in der laufenden Sitzung.
  - **Grenzen (ehrlich):**
    - Der Hook erkennt Muster. Er ist eine Leitplanke, keine Sicherheitsgrenze.
    - Diese Umgehungen erkennt er nicht:
      - Befehle in Skriptdateien, z. B. `.ps1`, `.sh` oder `.py`, die erst geschrieben und dann ausgeführt werden;
      - `python -c` mit `subprocess`;
      - kodierte PowerShell-Befehle (`-EncodedCommand`);
      - Befehle, die aus Variablen zusammengesetzt sind;
      - Aliase und Git-Aliase.
    - Falsche Alarme: Der Hook vergleicht den Befehlstext.
      - Ein Befehl wird auch dann blockiert, wenn das Muster nur als Text vorkommt, z. B. in einem Heredoc oder einem Prompt.
      - Nennt ein Befehl eine geschützte Datei und enthält irgendwo eine Umleitung, wird er auch beim reinen Lesen blockiert.
      - Das ist zu streng, aber sicher. Als Ausweg dienen das Edit-Werkzeug oder ein aufgeteilter Befehl.
    - Fehlt der Python-Interpreter unter dem eingetragenen Pfad (Store-Python 3.13), gilt laut Claude-Code-Doku: Ein Exitcode außer 0 und 2 wird nicht blockierend gewertet (nicht eigens getestet). Ein fehlender Interpreter schaltet den Schutz also ab, statt zu blockieren.
  - **Belastbare Ergänzung (Vorschlag, nicht umgesetzt):**
    - Auf GitHub einen Branch-Schutz für `main` setzen: kein Force-Push, kein Löschen.
    - Releases und Tag-Regeln (Rulesets) auf GitHub einschränken.
    - Das schützt auch gegen Umgehungen des Hooks. Es muss vom Benutzer im Repository eingestellt werden.

## 5. Weitere Schutzmaßnahmen im AICC (vorhanden)

- Die Benutzer-API ist nur über Loopback erreichbar (`LocalOnlyMiddleware`), ohne Anmeldung.
- Hook- und Orchestrator-Endpunkte prüfen einen Token.
- Es gibt eine Secret-Prüfung für Aufgabentexte und Konfiguration (`domain/secrets_guard.py`: `find_secret`, `ensure_no_secret`).
- Die Ausgaben von Agenten werden gekürzt gespeichert. Tokens und Zugangsdaten gehören nie in Aufgaben (Projektregel).
- Für petaFuel-Inhalte gilt: keine Cloud-Agenten (globale CLAUDE.md).

## 6. Offene Punkte

- **S-1:** Die Benutzer-API hat keine Anmeldung.
  - Abgesichert ist das schon: `AICC_HOST` außerhalb von Loopback wird abgelehnt [Code: config.py:67].
  - Außerdem gibt es eine Host- und Origin-Prüfung gegen DNS-Rebinding [Code: api/security.py].
  - Handlungsbedarf entsteht erst, wenn Zugriff von außen gewünscht ist.
- **S-2 – erledigt 2026-12-14:** getestet (siehe §4). Der Schutz-Hook nutzt `deny`. Das hält auch unter `bypassPermissions`.
- **S-4:** Den Branch-Schutz und die Release-Regeln auf GitHub setzen. Das ist die belastbare Ergänzung zum Hook und braucht den Benutzer.
- **S-3:** Den auto-allow-Status im Dashboard nur lesend anzeigen (Entscheidung E-5 in [ARCHITECTURE.md](ARCHITECTURE.md)).
