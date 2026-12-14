# ADR 0031 – Rollenmodell, Rechtequellen und Ergebnisformat der Agenten

Status: angenommen (2026-12-14, Freigabe des Benutzers für Etappe 4a/4b) · Bezug: ADR 0013, ADR 0014, ADR 0017,
ADR 0018, ADR 0020, ADR 0030, [PHASE2_PLAN](../konsolidierung-2.0/PHASE2_PLAN.md) Etappe 4,
[MODEL_ROUTING](../konsolidierung-2.0/MODEL_ROUTING.md)

## Kontext

ADR 0030 legt fest, dass Unteragenten der laufenden Claude-Code-Sitzung Arbeit des Koordinators sind. Offen blieb,
welche Rollen es gibt, woher ihre Rechte kommen und wie ihre Ergebnisse aussehen. Das Audit zu Etappe 4 (14.12.2026)
ergab dazu:

- Opus verursacht etwa zwei Drittel der von Claude Code geschätzten Kosten (08.–14.12.: 246,39 USD Opus,
  122,44 USD Sonnet, 0,39 USD Haiku).
- Es gibt drei voneinander unabhängige Rechte-Mechanismen: Freigabestufen je Agent × Kategorie (ADR 0017/0020),
  Agentenberechtigungen → Werkzeuge (`adapters/claude_code.py`, `TOOLS_BY_PERMISSION`) und Freigaben des Benutzers
  für `worktree.merge`/`worktree.discard` (ADR 0015).
- Eine Rollendatei von Claude Code kann neben `tools:` weitere Schlüssel tragen, die Rechte verändern
  (z. B. `permissionMode`, `hooks`, `mcpServers`). Fehlt `tools:`, erbt der Unteragent alle Werkzeuge der Sitzung.
- `delegate_task` lehnt nur gesperrte Kategorien ab (damals `benchmark.ensure_delegable`, prüfte nur `LOCKED`; inzwischen entfernt). Die Regel
  „hohes Risiko oder komplex verlangt mindestens `review`“ (`policy.required_level`) wirkt nur beratend über
  `route_task`.

## Entscheidung

1. **Zwei Agententypen, klar getrennt.**
   - **Typ A – Claude-Code-Unteragenten:** Rollendateien (Markdown mit Frontmatter `name`, `description`, `tools`,
     `model`), aufgerufen vom Koordinator über das Agent-Werkzeug. Sie laufen im Prozess der Sitzung, haben höchstens
     deren Rechte und gelten als Arbeit des Koordinators (ADR 0030).
   - **Typ B – AICC-Arbeiter:** Agenten des Command Centers (Ollama-Modelle, Arbeiter „Sonnet“), erreichbar nur über
     `delegate_task`. Werkzeuge folgen den gespeicherten Agentenberechtigungen (`TOOLS_BY_PERMISSION`), kein
     MCP, keine Weiterdelegation, `bypassPermissions` und `auto` sind ausgeschlossen (ADR 0014). Delegierbarkeit
     folgt den Freigabestufen (ADR 0017/0020).
2. **Rollen und Verantwortung.**

   | Rolle | Typ | Modell | Werkzeuge | Verantwortung |
   |---|---|---|---|---|
   | Koordinator | Sitzung | Sonnet (Standard) | Rechte der Sitzung | Zerlegen, verteilen, jedes Ergebnis prüfen, übernehmen |
   | research | A | sonnet | `Read, Grep, Glob, WebFetch, WebSearch` | Code und Quellen lesen, Fakten mit Belegen liefern |
   | qa-review | A | sonnet | `Read, Grep, Glob` | Änderungen prüfen, Befunde mit Datei:Zeile |
   | security | A | opus | `Read, Grep, Glob` | Sicherheitsprüfung, nur lesend |
   | testing | A | sonnet | `Read, Grep, Glob, Bash, Edit, Write` | Tests schreiben und ausführen, nur Testdateien ändern |
   | lokale Arbeiter | B | Ollama | keine Dateizugriffe | Zusammenfassen, Doku, Logs, Übersetzen, Routine |
   | Arbeiter „Sonnet“ | B | Sonnet | nach Agentenberechtigung | einfache Code-Aufgaben im Worktree nach Benchmark-Freigabe |

   Die Rollendateien liegen als **nicht installierte Entwürfe** unter `claude-config/agents/`. Ihre Installation nach
   `~/.claude/agents/` ist eine eigene Freigabe des Benutzers (Etappe 4d).
3. **Maßgebliche Berechtigungsinstanz ist das bestehende Freigabesystem:** Freigabestufen je Agent × Kategorie,
   gespeicherte Agentenberechtigungen und Freigaben des Benutzers. Rollendateien, Prompts und Aufgabentexte
   erweitern keine Rechte.
4. **`tools:` schränkt nur ein.** Jede Rollendatei nennt `tools:` ausdrücklich (sonst würden alle Werkzeuge geerbt).
   Erlaubt sind nur die Schlüssel `name`, `description`, `tools`, `model`. Schlüssel, die Rechte, Hooks,
   MCP-Server oder den Berechtigungsmodus setzen, sind verboten; ebenso Platzhalter und MCP-Werkzeuge in `tools:`.
   Der Test `backend/tests/test_role_files.py` erzwingt das, auch für künftig geänderte oder neue Rollendateien.
5. **Review und Security sind ausschließlich lesend:** nur `Read`, `Grep`, `Glob`. Kein Schreiben, keine Shell
   (`Bash`, `PowerShell`), kein Netz, keine sonstigen Ausführungswerkzeuge. Das gilt für jede Rolle, deren Name
   „review“ oder „security“ enthält.
6. **Einheitliches Ergebnisformat** für alle Rollen, mit diesen Überschriften in dieser Reihenfolge:
   `ERGEBNIS`, `ANNAHMEN`, `OFFEN`, `BELEGE` (Datei:Zeile, Befehl mit Ausgabe oder Quelle), `VERTRAUEN`
   (hoch/mittel/niedrig mit kurzer Begründung). Unbelegte Aussagen werden als solche markiert.
7. **Modellwahl:** Sonnet ist Koordinator und Standard. Opus nur bei begründeter Eskalation (Architektur, Sicherheit,
   hohes oder kritisches Risiko, komplexe Fehlersuche; `route_task` liefert `escalation_reasons`). haiku für
   mechanische Teilaufgaben.
8. **Lokale Modelle zuerst,** wenn ein Typ-B-Arbeiter für die Kategorie eine ausreichende Freigabe hat und die
   Aufgabe ohne Dateizugriff lösbar ist (Kontext steht im Aufgabentext). Kosten und Laufzeit entscheiden unter gleich
   geeigneten Agenten (ADR 0021).
9. **Externe Claude-Code-Sitzungen bleiben observe-only:** Das Command Center beobachtet sie über Hooks und
   OpenTelemetry (ADR 0010/0011), steuert sie aber nicht und vergibt ihnen keine Rechte.

## Alternativen

- **Rechte über Rollendateien vergeben** (z. B. `permissionMode` je Rolle): einfacher, aber eine zweite
  Berechtigungsinstanz neben dem Freigabesystem. Verworfen.
- **Review mit Shell, um Tests selbst auszuführen:** bequemer, aber ein Review könnte dann den Prüfgegenstand ändern.
  Tests laufen über die Rolle testing oder den Koordinator. Verworfen.
- **Rollendateien sofort global installieren:** widerspricht der Freigabegrenze dieser Etappe. Zurückgestellt (4d).

## Konsequenzen

- Neue oder geänderte Rollendateien scheitern im Test, wenn sie unbekannte Schlüssel, fehlende `tools:`, Werkzeuge
  außerhalb der Obergrenze ihrer Rolle oder Texte zur Rechteerweiterung enthalten. Eine neue Rolle braucht einen
  Eintrag in der Obergrenzen-Tabelle des Tests, also eine bewusste Entscheidung.
- Die Rolle testing hat `Bash`, weil Tests sonst nicht ausführbar sind. Ihre Grenzen (nur Testdateien, keine
  Migrationen, keine Live-DB, keine Commits, keine Hooks oder Einstellungen) stehen im Text der Rolle; technisch
  begrenzen sie der Schutz-Hook und die Rechte der Sitzung, nicht die Rollendatei.
- **Etappe 4c (Lücke geschlossen):** Die Mindeststufe kommt aus einer Quelle, `services/release.py`
  (`required_level`: hohes/kritisches Risiko oder Komplexität „complex“ → `review`, sonst `assisted`; nie
  `autonomous`). `release.ensure_release` prüft fail-closed – fehlende/ungültige Risiko- oder Komplexitätsangabe → 422,
  unlesbare oder zu niedrige Stufe → 409 – an drei Stellen: `orchestrator.delegate` (vor dem Anlegen der Aufgabe),
  `tasks.assign` (verantwortlicher Agent, auch REST/Oberfläche) und `RunManager.start_run` (jeder Laufstart, auch
  Retry und Teamrunden; Risiko/Kategorie werden dort neu gelesen). `delegate_task` verlangt `risk_level` und
  `complexity` ohne Standardwert. Ausgenommen sind nur echte Benchmark-Aufgaben (internes Flag plus
  `BenchmarkRun`, ADR 0017). Grenzen: die Komplexität wird nicht gespeichert (siehe Nachtrag „fehlende Komplexität“);
  Mitwirkende und Prüfer laufen nicht und werden nicht geprüft. Tests: `backend/tests/test_delegation_levels.py`.
- **Nachtrag 4c (14.12.2026, Oberaufgaben-Kette):**
  - `benchmark.ensure_delegable` ist entfernt; einzige Prüfquelle ist `release.ensure_release`.
  - `release.effective_risk(session, task)` liefert das höchste Risiko aus der Aufgabe und ihrer gesamten
    Oberaufgaben-Kette; `release.effective_requirement` die daraus folgende Mindeststufe. Fail-closed mit 409 bei
    Zyklus, Kette tiefer als `MAX_PARENT_DEPTH` (64), fehlender Oberaufgabe oder unlesbarer Risikostufe.
  - Zuweisung (`tasks.assign`) und Laufstart (`RunManager.start_run`, auch Retry und Teamrunden) prüfen mit dem
    effektiven Risiko. Wird eine Oberaufgabe nachträglich hochgestuft, gilt das sofort für alle Teilaufgaben.
  - Eine Teilaufgabe mit niedrigerem Risiko als das effektive Risiko ihrer Oberaufgabe wird mit 422 abgelehnt –
    beim Anlegen (REST, `delegate_task`) und beim Ändern des Risikos. Keine stille Hochstufung.
  - **Qualitätsgate:** `tasks.evaluate` übergibt `evaluate_gate` das effektive Risiko der Kette. Die Gate-Regeln in
    `domain/task_state.py` bleiben unverändert; nur die Eingabe wird strenger. Eine kaputte Kette blockiert die
    Bewertung mit 409 statt sie mit einem zu niedrigen Risiko durchzulassen.
  - Weiterhin offen (erledigt mit Nachtrag 4d): Komplexität wird nicht gespeichert – der Vergleich mit der
    Oberaufgabe folgt erst mit Spalte und Migration 0014. Mitwirkende und Prüfer werden weiterhin nicht
    stufengeprüft (bewusst unverändert, durch Tests dokumentiert). Teilaufgaben, die vor einer Hochstufung der
    Oberaufgabe angelegt wurden, behalten ihr niedrigeres Eigenrisiko, werden aber effektiv geprüft.
- **Nachtrag 4c (14.12.2026, fehlende Komplexität = „complex“, Entscheidung 1 des Benutzers):**
  - Bis Migration 0014 eine Komplexitätsspalte bereitstellt, gilt eine nicht gespeicherte Komplexität als
    „complex“ (`release.UNSTORED_COMPLEXITY`) und verlangt mindestens `review`. Den früheren Rückfall auf „normal“
    in `ensure_task_release` gibt es nicht mehr.
  - Zentral in `release.py`: `ensure_task_release` (Zuweisung über REST und intern, jeder Laufstart, auch
    Wiederholung und Teamrunde) prüft mit effektivem Risiko und `UNSTORED_COMPLEXITY`; `ensure_delegation`
    (`orchestrator.delegate`) prüft erst die angegebene Komplexität (ungültig → 422), dann `UNSTORED_COMPLEXITY`.
    Grund: Die Aufgabe würde sonst angelegt, könnte aber nie zugewiesen oder gestartet werden.
  - Folge (überholt durch Nachtrag 4d, sobald 0014 angewendet ist): Eine explizite Angabe „simple“ oder „normal“
    senkt die Anforderung bis 0014 nicht; außerhalb von
    Benchmarks braucht jeder zugewiesene Agent in der Kategorie mindestens `review`. Agenten mit `assisted`
    (z. B. Startwert für research, log_analysis, documentation) sind dort bis zur Freigabe auf `review` weder
    zuweis- noch startbar (409). Benchmark-Aufgaben bleiben ausgenommen (unverändert).
  - Oberfläche: legt keine Teilaufgaben an und kennt kein Komplexitätsfeld, erzeugt also keine neuen 422. Zuweisung
    (`TaskDetail`) und Laufstart (`RunsPanel`) zeigen bei `assisted` künftig 409; einen erklärenden Hinweis zur
    nötigen Stufe gibt es noch nicht (spätere UI-Anpassung).
  - Reihenfolge: Bei der Delegation kommt die Stufenprüfung vor der Prüfung auf archivierte Projekte; ein Agent
    ohne `review` erhält daher 409 statt der Archiv-Meldung.
- **Nachtrag 4d (14.12.2026, Migration 0014 – Komplexität gespeichert):**
  - Neue Spalte `tasks.complexity` (`VARCHAR(32)`, nullable, CHECK `ck_tasks_task_complexity` auf
    `simple|normal|complex`, Enum `TaskComplexity`). Migration `0014_aufgaben_komplexitaet.py` baut auf 0013 auf
    und fügt nur die Spalte hinzu (`batch_alter_table`): kein Backfill, keine automatische Einstufung. Bestehende
    Aufgaben bleiben `NULL`. Downgrade entfernt Constraint und Spalte.
  - **Übergangsregel:** `NULL` = nicht eingestuft = „complex“ (`release.UNSTORED_COMPLEXITY`), verlangt also
    weiterhin mindestens `review`. Eine Einstufung entsteht nur durch ausdrückliche Angabe (Anlegen, PATCH,
    `delegate_task`, `create_team_task`); das Anzeigen in der Oberfläche speichert nichts.
  - Mindeststufe über `release.required_level`: simple/normal → `assisted`, complex → `review`; hohes/kritisches
    Risiko → `review` unabhängig davon. `ensure_task_release` (Zuweisung, jeder Laufstart, Wiederholung, Teamrunde)
    nutzt `effective_complexity`: die höchste Komplexität der Oberaufgaben-Kette, ein `NULL` irgendwo zählt als
    „complex“. `ensure_delegation` prüft die angegebene (danach gespeicherte) Komplexität.
  - Teilaufgaben dürfen keine niedrigere Komplexität haben als ihre Oberaufgaben-Kette (422, keine stille
    Hochstufung), beim Anlegen wie beim Ändern. Unter einer nicht eingestuften Oberaufgabe (auch Team-Task ohne
    Angabe) sind daher nur „complex“ oder `NULL` möglich. Wird eine Oberaufgabe hochgestuft, gilt das sofort für
    Zuweisung und Laufstart der Teilaufgaben; deren eigener Wert bleibt unverändert.
  - Wiederholungen und Teamrunden nutzen dieselbe Aufgabenzeile; die Komplexität bleibt erhalten. Benchmark-Aufgaben
    bleiben ausgenommen (unverändert).
  - **Live-Anwendung:** Das Backend führt beim Start `alembic upgrade head` aus; ein Neustart wendet 0014 also auf
    die Live-Datenbank an. Vorher Sicherung und Freigabe des Benutzers. Stand 14.12.2026: nur als Datei und auf
    Wegwerf-Datenbanken geprüft, live nicht angewendet.
- **Offen für Etappe 4d:** Installationsskript nach dem Muster von `install-claude-hooks.ps1`, nur mit Freigabe.
- **Offen für Etappe 4e [UNBELEGT]:** Nachweis, dass der Schutz-Hook (PreToolUse) Werkzeugaufrufe von Unteragenten
  erfasst. Bis dahin werden die Rollen nicht installiert.
