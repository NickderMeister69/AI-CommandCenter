# AGENT_SYSTEM – Agenten, Kommunikation, Verteilung und Qualitätssicherung

Die Fakten stehen in [CURRENT_STATE.md](CURRENT_STATE.md). **Grundsatz:** Claude (die interaktive Sitzung) bleibt Koordinator. AICC-Arbeiter haben keine MCP-Werkzeuge und können nicht weiterdelegieren (ADR 0014).

## 1. Vorhandene Agenten (14.12.2026)

| Agent | Adapter / Modell | Freigaben |
|---|---|---|
| Gemma 4B schnell | ollama / gemma3:4b | research REVIEW, documentation ASSISTED, log_analysis REVIEW |
| Qwen lokal | ollama / qwen3:8b | research, documentation, log_analysis ASSISTED |
| Qwen3.5 9B lokal | ollama / qwen3.5:9b | wie Qwen lokal |
| Sonnet | claude_code / sonnet | research, documentation, log_analysis ASSISTED |

Für **programming, debugging, testing und architecture** hat keiner eine Freigabe.

## 2. Verwaltung

- Über die API und die Seite „Agenten“: anlegen, ändern, aktivieren, deaktivieren und Health prüfen.
- Per MCP darf der Orchestrator nur Ollama-Agenten ohne Rechte anlegen (`create_local_agent`, ADR 0013).
- Die Stufen kommen aus dem Benchmark. Der Benutzer kann sie überschreiben; AUTONOMOUS vergibt nur der Benutzer.

## 3. Kommunikation

- **Zwischen Orchestrator und Agent:**
  - Die Aufgabe ist der Text, das Ergebnis der Text bzw. der Worktree-Diff.
  - Lokale Modelle bekommen den Kontext im Aufgabentext, weil sie keine Dateien lesen können.
- **Zwischen Agenten:** über die Oberaufgabe (`create_team_task`) und die Marker `FRAGE an:` / `ANTWORT an:` / `ERKENNTNIS:`. Das sind Nachrichten über den Orchestrator (ADR 0019).
- **Offen:** Wie zuverlässig die Marker bei echten Modellen genutzt werden, ist nicht belegt.

## 4. Parallelität und Abhängigkeiten

- `MAX_PARALLEL_RUNS=2` insgesamt und `LOCAL_MODEL_PARALLEL=1` für die GPU (RTX 4060, 8 GB).
- Höchstens ein aktiver Lauf je Aufgabe (DB-Constraint).
- `TaskDependency`: Das Gate verlangt, dass die Abhängigkeiten erledigt sind.
- Die Policy-Entscheidung `decompose` ab `parts>=2` zerlegt die Aufgabe. Die Teilaufgaben laufen parallel im Rahmen der Limits.

## 5. Ergebnisse zusammenführen

- Teilergebnisse werden je Teilaufgabe gespeichert.
- Das Zusammenführen übernimmt der Koordinator. Eine automatische Synthese gibt es nicht und ist auch nicht vorgesehen, weil das Review beim Koordinator bleibt.
- Bei Worktrees werden die Branches einzeln gemergt, und jeder Merge braucht eine Freigabe (`worktree.merge`).

## 6. Fehler, Wiederholungen, Timeouts

| Mechanismus | Wert | Quelle |
|---|---|---|
| Prozess-Timeout | Standard 1800 s; Claude Code 3600; Ollama 900 | Adapter-Konfiguration |
| Automatische Wiederholung | nur TIMED_OUT, lokaler Direktadapter, kein Arbeitsordner, kein Benchmark | ADR 0028 |
| Versuchslimit | 3 je Runde; der 3. Agentenfehler setzt FAILED | `attempts.py:16` |
| Review-Ablehnungen | die 3. Ablehnung setzt FAILED | `attempts.py:17` |
| Fehlerklassen | `FailureKind` (z. B. exit_nonzero, timed_out) | ADR 0026 |
| Abbruch | FAILED→CANCELLED nur mit Begründung; kein Abbruch bei Benchmark-Aufgaben | ADR 0027 |
| Neustart | aktive Läufe → INTERRUPTED, Aufgabe → BLOCKED | `manager.py:375` |

## 7. Qualitätssicherung

- Das Gate (ADR 0005) lässt sich nicht umgehen.
- Bei der Delegation per MCP läuft das Review immer über `review_task`.
- Der Koordinator prüft jedes Ergebnis inhaltlich (Projektregel).
- Die Korrekturquote fließt in die Stufen ein (ADR 0020).

## 8. Lücken und Vorschläge

- **Rollen-Agenten:** siehe [MODEL_ROUTING.md](MODEL_ROUTING.md) §4.
- **Benchmark:** testing hat nur eine Aufgabe, architecture und security haben keine. Ohne mehr Aufgaben lassen sich diese Kategorien nicht freigeben.
- **Fortschritt:** Ein Fortschrittswert je Oberaufgabe fehlt. Er lässt sich aus dem Status der Teilaufgaben ableiten; ein neues Feld ist nicht nötig.
- **Erledigt (2026-12-14): Widerspruch zur globalen CLAUDE.md.** Dort steht jetzt „Sonnet: einfache Code-Aufgaben nach entsprechender Benchmark-Freigabe“. Das passt zur Policy, nach der programming für Sonnet bis zur Benchmark-Freigabe gesperrt ist.
