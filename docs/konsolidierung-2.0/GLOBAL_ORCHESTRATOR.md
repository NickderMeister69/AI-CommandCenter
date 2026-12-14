# GLOBAL_ORCHESTRATOR – Konzept für einen globalen Manager von Claude-Sitzungen

Die Fakten stehen in [CURRENT_STATE.md](CURRENT_STATE.md). Die Angaben zu Claude Code stammen aus der offiziellen Dokumentation unter https://code.claude.com/docs/en/ (Seiten settings, hooks, permission-modes, model-config, monitoring-usage, statusline).

## 1. Welche Konfiguration gilt wo (Abgrenzung)

| Ebene | Ort | Gilt für |
|---|---|---|
| Verwaltet (managed) | Unternehmensrichtlinie | alle Claude-Code-Oberflächen, Vorrang vor allem |
| Global (Benutzer) | `~/.claude/settings.json` | Claude Code im Terminal, in VS Code und JetBrains und im Code-Tab von Claude Desktop, **lokal** |
| Projekt | `<repo>/.claude/settings.json` (eingecheckt), `.claude/settings.local.json` | die Sitzung in diesem Projekt; überschreibt die globale Ebene |
| CLI | `--settings`, `--model`, `-n` | nur diese eine Sitzung |
| Hooks | in einer der Settings-Ebenen | Ereignisse der Claude-Code-Sitzungen |
| Plugins | `enabledPlugins`; Plugins bringen eigene Hooks und Skills mit (z. B. auto-allow) | wie die Settings-Ebene, die sie aktiviert |
| Externe Integrationen | MCP-Server (`~/.claude.json`, Projekt `.mcp.json`) | Claude Code; Claude Desktop (Chat) hat eine eigene Konfiguration (`claude_desktop_config.json`, hier nicht vorhanden) |

**Was nicht gilt:**
- Claude Code im Web (Cloud-Sitzungen) liest `~/.claude/settings.json` **nicht**. Dort gelten nur die eingecheckte `.claude/settings.json` des Repositorys (mit Einschränkungen) und vom Server verwaltete Einstellungen [Doku: code.claude.com, settings].
- claude.ai im Chat (Web oder Desktop) hat gar keine Settings-, Hook- oder Plugin-Ebene. Für den Desktop-Chat sind keine Hooks dokumentiert [UNBELEGT: nicht ausdrücklich ausgeschlossen, aber nirgends beschrieben].
- **Folge:** Die lokale Konfiguration, auto-allow, die AICC-Hooks und der MCP-Server `aicc` gelten **nicht** für Claude Web und nicht für den Desktop-Chat. Diese Clients bleiben für das AICC unsichtbar.

## 2. Abdeckung je Client

| Client | Beobachtbar | Delegation über `aicc` | Bemerkung |
|---|---|---|---|
| Claude Code im Terminal | ja (Hooks und OTEL) | ja | voll |
| VS Code oder JetBrains | ja | ja | dieselben Settings-Dateien |
| Claude Desktop, Code-Tab | ja [UNBELEGT: in der Praxis bestätigen] | ja | gleiche Konfiguration laut Doku |
| Claude Desktop, Chat | nein | nein | eigene Konfiguration, ohne Hooks |
| claude.ai Web (Chat) | nein | nein | keine Schnittstelle |
| Claude Code im Web (Cloud) | nur, wenn das Repository Hooks eincheckt **und** das AICC von dort erreichbar ist; bei Loopback ist das nicht der Fall | nein | praktisch nicht beobachtbar |
| Neue Sitzung, anderes Projekt | ja, über die globalen Hooks | ja | Projekt über `cwd` |
| Fortsetzen (`--resume`) | ja; SessionStart mit `source=resume` | ja | Neue Aktivität mit derselben `session_id` setzt die Sitzung fort (ADR 0024) |

## 3. Was beim Sitzungsstart gefordert ist, was es gibt und was fehlt

| Anforderung | Gibt es schon | Fehlt |
|---|---|---|
| Globale Konfiguration laden | Claude Code lädt sie selbst | Das AICC kennt den Inhalt nicht. Vorschlag: der Endpunkt `GET /api/claude/config-summary` liest Schlüssel, Modus und Plugin-Liste **ohne Werte** |
| Auto-Accept/auto-allow erkennen | `permission_mode` je Hook-Ereignis [Code: observe.py:162] | auto-allow bleibt unsichtbar, weil das Plugin die Anfrage beantwortet, bevor etwas sichtbar wird. Vorschlag: lesend prüfen, ob `enabledPlugins` `auto-allow@…` enthält, und das zusammen mit `defaultMode` als Status anzeigen |
| Agenten-Konfiguration laden | `status` per MCP liefert Agenten und Freigaben | – |
| Routing-Regeln laden | `route_task` liefert eine Empfehlung je Aufgabe | Modell-Regeln (siehe [MODEL_ROUTING.md](MODEL_ROUTING.md)) |
| Verfügbare Agenten erkennen | Health-Recheck, `status` | Rollen-Agenten |
| Projektkontext laden | Projektzuordnung über `cwd` (`match_project`) | Kontext in die Sitzung einspeisen: Hooks vom Typ SessionStart können `additionalContext` zurückgeben. Ob das bei Hooks vom Typ **http** geht, ist [UNBELEGT]; das AICC antwortet derzeit immer mit 204 |
| Eindeutige Sitzungs-ID | `session_id` von Claude Code ist der Primärschlüssel | – (Achtung: `/clear` und `--fork-session` erzeugen eine neue ID) |
| Nachvollziehbarer Sitzungsname | Titel nur, wenn `session_title` im Payload kommt [Code: observe.py:164] | Ein Name wird abgeleitet, z. B. `<projekt>-<datum>-<kurz-id>`, und kann im Dashboard umbenannt werden. `claude -n`/`/rename` bleiben die Quelle, wenn gesetzt |
| Im AICC registrieren | automatisch beim ersten Hook-Ereignis | Feld `source` (startup/resume/clear/compact/fork) und die Verknüpfung „Nachfolger von“ bei `/clear` [UNBELEGT: ob dafür Daten geliefert werden] |

## 4. Konzept

1. **Keine neue Laufzeitkomponente.**
   - Der „globale Orchestrator“ ist die Kombination aus:
     - den globalen Hooks (Registrierung),
     - OTEL (Verbrauch),
     - dem MCP-Server `aicc` (Delegation),
     - dem Backend (Register, Policy).
   - Er bleibt beobachtend und empfehlend.
2. **Das Sitzungsregister wird erweitert** (Migration nötig):
   - `start_source` (Startart der Sitzung)
   - `display_name` (vom AICC vergeben, umbenennbar)
   - `client_kind` (Terminal, IDE oder Desktop-Code; nur soweit aus dem Payload ableitbar, sonst `unbekannt`)
3. **Status der Berechtigungen** je Sitzung:
   - `permission_mode` (vorhanden)
   - der globale Status von auto-allow, lesend ermittelt und als „global, nicht je Sitzung“ gekennzeichnet
4. **Kontext beim Start** (optional, nach Prüfung):
   - Der SessionStart-Hook gibt eine kurze Projektzusammenfassung als `additionalContext` zurück.
   - Voraussetzung ist der Nachweis, dass http-Hooks das können. Andernfalls wäre ein Hook vom Typ command nötig, und das ist eine Änderung an den globalen Einstellungen, die freigegeben werden muss.
5. **Die Hooks werden nicht automatisch umgebaut.** `install-claude-hooks.ps1` bleibt der einzige Weg, und jede Änderung an `~/.claude/settings.json` braucht eine Freigabe.

## 5. Offene Fragen

- **Q-1:** Liefern http-Hooks bei SessionStart `additionalContext` aus? Prüfen in einer Testsitzung mit einem getrennten Konto.
- **Q-2:** Lässt sich `client_kind` zuverlässig erkennen? Im Payload ist dafür kein Feld dokumentiert [UNBELEGT].
- **Q-3:** Sollen die IDs vor und nach `/clear` als eine logische Sitzung gelten? Das ist eine Entscheidung des Benutzers.

## 6. Dashboard-Vision (Sitzungsansicht)

| Spalte oder Element | Vorhanden | Neu |
|---|---|---|
| Sitzung (ID, Titel) | ID, Titel (wenn geliefert) | abgeleiteter Name, Umbenennen |
| Modell | ja | Kennzeichen „Opus“ und Hinweis auf eine Eskalation |
| Agenten (Sub-Agenten) | ja (`ObservedAgent`) | – |
| Aufgaben/Delegationen | ja (`ObservedDelegation`) | Fortschritt (erledigte/offene Teilaufgaben je Oberaufgabe) |
| Eskalationen | – | Wechsel zu Opus, `ask` und `self` aus `route_task` |
| Tokens/Kosten | ja, je Sitzung und Modell | je Projekt, Vergleich der Modelle |
| Fehler | nur Zähler | Liste der Fehler je Sitzung (`PostToolUseFailure`, `api_error`) |
| Auto-Accept-Status | nur der Rohwert `permission_mode` | Badge „auto / auto-allow aktiv“ |
| Projektzuordnung | ja | Filter und Gruppierung nach Projekt |
