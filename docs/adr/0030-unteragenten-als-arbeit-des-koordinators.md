# ADR 0030 – Unteragenten der Sitzung gelten als Arbeit des Koordinators

Status: angenommen (2026-12-14, Entscheidung des Benutzers) · Bezug: ADR 0014, ADR 0017, ADR 0018, ADR 0020,
[PHASE2_PLAN](../konsolidierung-2.0/PHASE2_PLAN.md) §2–4

## Kontext

Phase 2 soll eine Aufgabe wie „Analysiere und behebe den Fehler im Backend“ automatisch verteilen, auch parallel.
Dafür gibt es zwei Arten von Agenten:

- **A – Unteragenten der laufenden Claude-Code-Sitzung** (Agent-Werkzeug): Modell haiku, sonnet oder opus,
  Werkzeuge über `tools:` einschränkbar. Sie laufen im Prozess der Sitzung und werden über Hooks (`ObservedAgent`)
  und OTEL (`agent_id` je API-Anfrage) erfasst. Einen Benchmark-Nachweis haben sie nicht.
- **B – AICC-Arbeiter über `delegate_task`** (Ollama-Modelle, Arbeiter „Sonnet“ im Worktree, ADR 0014). Ihre
  Freigaben folgen dem Benchmark (ADR 0017/0020). Für programming, debugging, testing und architecture hat derzeit
  kein Arbeiter eine Freigabe.

Würden Unteragenten als Delegation nach ADR 0017 zählen, blieben die Rollen Backend, Frontend und Database ohne
Wirkung, bis ein Arbeiter die Programmierfreigabe erreicht.

## Entscheidung

1. **Unteragenten (A) sind Arbeit des Koordinators**, keine Delegation im Sinne von ADR 0017. Sie dürfen Backend-,
   Frontend- und Datenbankaufgaben übernehmen.
2. **Der Koordinator bleibt verantwortlich** und prüft jedes Ergebnis selbst (Diff, Tests, Inhalt), bevor er es
   übernimmt oder darauf aufbaut. Das gilt auch für parallel erzeugte Teilergebnisse.
3. **Review und Security bekommen nur lesende Werkzeuge** (lesen, suchen; keine Bearbeitung, keine Shell). Research
   ebenso, dafür gibt es den vorhandenen Unteragenten `Explore` oder ein lokales Modell über `delegate_task`.
4. **AICC-Arbeiter (B) unverändert:** ADR 0014 (keine MCP-Werkzeuge, keine Weiterdelegation) und ADR 0017
   (gesperrte Kategorien in `delegate_task`) gelten weiter. Es gibt keine automatische Programmierfreigabe.
5. **Keine höheren Rechte:** Unteragenten erhalten höchstens die Rechte der Sitzung. Schutz-Hook, auto-allow und die
   gesonderten Freigaben (produktive DB-Migrationen, unwiderrufliches Löschen, Force-Push, Releases,
   Produktions-Deployments) gelten unverändert. Die Database-Rolle migriert nie die Live-DB.
6. **Modellwahl:** Standard ist Sonnet. Opus nur mit Grund (Architektur, Sicherheit, hohes oder kritisches Risiko,
   komplexe Fehlersuche), haiku für mechanische Teilaufgaben, lokale Modelle, wo ein Arbeiter mit Freigabe geeignet
   ist. `route_task` liefert dazu einen nachvollziehbaren Hinweis (`model_hint`, `escalation_reasons`), siehe
   PHASE2_PLAN §4.

## Alternativen

- **Unteragenten wie Delegation behandeln (Benchmark zuerst):** formal strenger, aber die Programmierrollen wären
  bis zum Abschluss des Benchmarks (PHASE2_PLAN Etappe 7) wirkungslos. Verworfen; die Prüfpflicht des Koordinators
  (Punkt 2) ersetzt den fehlenden Nachweis.
- **Neue AICC-Agentenprozesse je Rolle:** widerspricht dem Auftrag, vorhandene Agenten wiederzuverwenden. Verworfen.

## Konsequenzen

- Rollen sind Definitionen von Unteragenten (Markdown mit `model:` und `tools:`), keine neuen Prozesse. Ihre globale
  Installation nach `~/.claude/agents/` braucht eine eigene Freigabe des Benutzers (PHASE2_PLAN Etappe 4).
- **Offen [UNBELEGT]:** ob der Schutz-Hook (PreToolUse) auch Werkzeugaufrufe von Unteragenten erfasst. Das wird vor
  der Installation der Rollen nachgewiesen (Etappe 4).
- Kosten der Unteragenten sind über `agent_id` messbar; Routing-Entscheidungen werden je Sitzung gespeichert
  (Etappe 3), damit Modellwahl und Eskalationen nachvollziehbar bleiben.
