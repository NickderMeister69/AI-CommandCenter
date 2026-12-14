# MODEL_ROUTING – Modellwahl und Eskalation

Die Fakten stehen in [CURRENT_STATE.md](CURRENT_STATE.md). Die Regeln zum Modell in Claude Code stammen aus https://code.claude.com/docs/en/model-config und der Doku zu Sub-Agenten.

## 1. Ist-Stand

- **Interaktive Sitzung:**
  - Global `model=opus` und `advisorModel=opus`. Die laufende Orchestrator-Sitzung nutzt Opus.
  - Reihenfolge beim Festlegen des Modells: `/model` > `--model` > `ANTHROPIC_MODEL` > Settings `model`.
  - Die Aliase `opus`, `sonnet`, `haiku` und `opusplan` gibt es.
- **Sub-Agenten:**
  - Das Modell steht im Frontmatter `model:`.
  - Es gibt außerdem `CLAUDE_CODE_SUBAGENT_MODEL`; ohne Angabe erbt der Sub-Agent das Modell der Hauptsitzung [Doku; die genaue Reihenfolge ist ungeprüft].
- **AICC-Agenten:**
  - Das Modell gilt **je Agent** (`config.model`) [Code: adapters/claude_code.py].
  - `policy.recommend` wählt zwischen Agenten, nicht zwischen Modellen.
  - Es gibt keine Eskalationslogik.
  - Opus und Sonnet getrennt zu nutzen geht heute nur über zwei Agenten.

## 2. Entscheidung: Sonnet als Standard (umgesetzt 2026-12-14)

Gefordert war: **Sonnet ist der Standard-Koordinator, Opus nur zur Eskalation.**
- Umgesetzt: In `~/.claude/settings.json` ist `model` von `opus` auf `sonnet` geändert. Sonst wurde nichts geändert; eine Sicherung liegt daneben (`settings.json.aicc-backup-20261214-152209`).
- Wirkung: Jede **neue** Sitzung startet mit Sonnet. Laufende Sitzungen behalten ihr Modell bis zum Neustart. Vorrang laut Claude Code: `/model` > `--model` > `ANTHROPIC_MODEL` > `model` in den Settings.
- Die interaktive Sitzung (Sonnet) ist der Koordinator. Der AICC-Agent „Sonnet“ bleibt ein Arbeiter ohne MCP-Werkzeuge (ADR 0014). Programmieraufgaben bekommt er erst nach Benchmark-Freigabe (ADR 0017).
- Eskalation zu Opus, gezielt nach §3:
  - über das Advisor-Werkzeug (`advisorModel=opus` bleibt),
  - über `/model opus` für eine ganze Sitzung,
  - über `/model opusplan` (Opus plant, Sonnet führt aus),
  - für Unteragenten über `model: "opus"`.

## 3. Eskalationsregeln (Vorschlag)

Sonnet bleibt Koordinator. Es eskaliert zu Opus, wenn **mindestens eines** zutrifft:

| Kriterium | Signal | Messbar heute? |
|---|---|---|
| Komplexität | Architekturentscheidung, Änderung über mehrere Module, neue ADR | teilweise (`route_task` kennt `complexity`) |
| Risiko | `risk_level` high oder critical; Sicherheit, Migrationen, Datenverlust möglich | ja (`risk_level`) |
| Unsicherheit | 2 erfolglose Ansätze, widersprüchliche Befunde, die Ursache eines Fehlers ist nach einer Analyse unklar | nein (nur über das Urteil des Koordinators) |
| Prüfung | Abschluss-Review vor einem Commit mit hohem Risiko | ja (Kategorie und Risiko) |

**Ablauf beim Herabstufen:**
- Opus entscheidet bzw. analysiert.
- Die Umsetzung geht zurück an Sonnet oder an einen freigegebenen Agenten.
- Opus bleibt nicht als Dauermodell stehen.

## 4. Verteilung nach Aufgabentyp

| Aufgabe | Erste Wahl | Voraussetzung |
|---|---|---|
| Koordination, einfache Code-Aufgaben | Sonnet (interaktiv) | – |
| Architektur, schwierige Fehlersuche, Sicherheit | Opus (Eskalation) | Kriterium aus §3 |
| Zusammenfassen, Umformulieren, Commit-Texte | Gemma 4B | Freigabestufe ≥ ASSISTED |
| Doku, Analysen | Qwen3.5 9B | Freigabestufe ≥ ASSISTED |
| Logs, Fehlermeldungen | Qwen3 8B | Freigabestufe ≥ ASSISTED |
| Programmierung an Agenten | – | **derzeit gesperrt**: keiner hat eine Freigabe für programming |

**Rollen-Agenten** (gefordert, nicht vorhanden). Vorschlag: als konfigurierte Agenten mit Kategorie, Modell und Werkzeugrechten.

| Rolle | Modellvorschlag | Kategorie(n) | Freigabeweg |
|---|---|---|---|
| Research | lokal oder Sonnet | research | Benchmark vorhanden (3 Aufgaben) |
| Testing | Sonnet | testing | Benchmark: nur 1 Aufgabe; mehr nötig |
| Review | Opus oder Sonnet | – (Review macht der Orchestrator) | bleibt beim Koordinator |
| Database | Sonnet | programming | gesperrt bis zum Benchmark; Migrationen immer mit Freigabe |
| Backend / Frontend | Sonnet | programming | gesperrt bis zum Benchmark |
| Security | Opus | – | bleibt beim Koordinator (laut Projektregel) |

Rollen ohne Benchmark-Kategorie (Review, Security) bleiben laut CLAUDE.md bei Claude selbst.

Benchmark-Aufgaben je Kategorie (Ordner `benchmarks/`, Stand 14.12.2026):

| Kategorie | Aufgaben |
|---|---|
| research | 3 |
| log_analysis | 3 |
| programming | 3 |
| documentation | 2 |
| debugging | 2 |
| testing | 1 |
| architecture, security | 0 |

### Modellvergleich (qualitativ, ohne Preise)

| Modell | Läuft | Rolle | Woher die Kosten kommen |
|---|---|---|---|
| Opus | Cloud | Eskalation, Architektur, Review | Telemetrie von Claude Code (Schätzung) |
| Sonnet | Cloud | Koordinator, Arbeiter im Worktree | Telemetrie bzw. „nicht verfügbar“ beim AICC-Agenten (ADR 0004) |
| gemma3:4b, qwen3:8b, qwen3.5:9b | lokal (RTX 4060, 8 GB) | Routine, Doku, Logs | 0 EUR berechnet (Strom wird nicht erfasst) |

## 5. Kosten- und Token-Anforderungen

| Anforderung | Daten vorhanden | Fehlt |
|---|---|---|
| je Sitzung | `ObservedSession` (Tokens, `cost_usd_micros`) | – |
| je Modell | `ObservedApiRequest.model`, `ObservedUsageDay.model` | – |
| je Agent | Sub-Agenten (`ObservedAgent`); AICC-Agenten (`UsageRecord`) | gemeinsame Sicht |
| je Projekt | Projektzuordnung je Sitzung | Gruppierung/Endpunkt |
| Modellvergleich | Kosten und Tokens je Modell und Tag | Kennzahl „Kosten je erledigter Aufgabe je Modell“ |
| unnötige Opus-Nutzung | `model`, `query_source`, Kosten je Anfrage | **Definition fehlt** (offene Frage) |

**Heuristik für unnötige Opus-Nutzung** (Vorschlag, nicht festgelegt). Eine Opus-Anfrage gilt als *prüfenswert*, wenn:
- die Sitzung keine Aufgabe mit Risiko high oder critical bzw. Kategorie architecture oder debugging verknüpft hat,
- und/oder die Anfragen kurz sind (wenig Output-Tokens, nur Werkzeugaufrufe),
- und/oder Opus ununterbrochen läuft, obwohl nicht eskaliert wurde.

Das ist ein **Hinweis** und keine Bewertung. Die Grenzwerte legt der Benutzer fest.

**Herkunft der Werte:**
- Kosten von Claude Code sind Schätzungen aus der Telemetrie und keine Abrechnung.
- Ollama-Läufe sind mit 0 EUR „berechnet“.
- CLI-Agenten liefern „nicht verfügbar“ (ADR 0004).
