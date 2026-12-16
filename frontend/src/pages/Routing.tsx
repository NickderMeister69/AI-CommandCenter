import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import type { RoutingDecision, RoutingDecisionKind } from "../api/types";
import { Badge, Card, Empty, ErrorBox, ghostButtonCls, inputCls, PageHeader, type Tone } from "../components/ui";
import {
  categoryLabel,
  complexityLabel,
  decisionLabel,
  formatTime,
  levelLabel,
  modelHintLabel,
  riskLabel,
} from "../labels";
import { useLiveQuery } from "../live";

const decisionTone: Record<RoutingDecisionKind, Tone> = { delegate: "ok", decompose: "info", ask: "warn", self: "neutral" };

function DecisionCard({ d }: { d: RoutingDecision }) {
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-2">
        <Badge kind={decisionTone[d.decision]}>{decisionLabel[d.decision]}</Badge>
        <Badge kind={d.model_hint === "opus" ? "warn" : "info"}>Modell: {modelHintLabel[d.model_hint]}</Badge>
        <span className="ml-auto text-xs text-slate-500">{formatTime(d.created_at)}</span>
      </div>
      <p className="mt-3 text-sm text-slate-200">{d.reason}</p>
      {d.escalation_reasons.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1" aria-label="Eskalationsgründe">
          {d.escalation_reasons.map((r) => (
            <Badge key={r} kind="warn">
              Eskalation: {r}
            </Badge>
          ))}
        </div>
      )}
      <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
        <dt className="text-slate-500">Agent</dt>
        <dd className="text-slate-300">{d.agent ?? "– keiner geeignet –"}</dd>
        <dt className="text-slate-500">Kategorie</dt>
        <dd className="text-slate-300">{categoryLabel[d.category] ?? d.category}</dd>
        <dt className="text-slate-500">Risiko / Komplexität</dt>
        <dd className="text-slate-300">
          {riskLabel[d.risk_level] ?? d.risk_level} / {complexityLabel[d.complexity] ?? d.complexity}
        </dd>
        <dt className="text-slate-500">Nötige Stufe</dt>
        <dd className="text-slate-300">{levelLabel[d.required_level] ?? d.required_level}</dd>
        <dt className="text-slate-500">Teile / offene Fragen</dt>
        <dd className="tnum text-slate-300">
          {d.parts} / {d.open_questions}
        </dd>
        <dt className="text-slate-500">Session</dt>
        <dd className="font-mono break-all text-slate-400">{d.session_id ?? "–"}</dd>
      </dl>
    </Card>
  );
}

export function Routing() {
  const [draft, setDraft] = useState("");
  const [filter, setFilter] = useState("");
  const q = useLiveQuery(() => api.routingDecisions(filter), [filter]);
  const list = q.data ?? [];

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setFilter(draft.trim());
  };

  return (
    <div className="space-y-4">
      <PageHeader title="Routing">
        Empfehlungen von <code>route_task</code> (ADR 0018, 0030): welcher Agent, welches Modell und warum. „Selbst
        (Fallback)“ heißt: kein freigegebener Agent passt oder das Risiko ist kritisch – der Koordinator macht es selbst.
        Gespeichert wird die Empfehlung, nicht die Aufgabe, die daraus entstand.
      </PageHeader>
      <form onSubmit={submit} className="flex flex-wrap items-center gap-2">
        <input
          aria-label="Nach Session filtern"
          placeholder="Session-ID (leer = alle)"
          className={`${inputCls} max-w-xs`}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
        />
        <button className={ghostButtonCls} type="submit">
          Filtern
        </button>
        {filter && <span className="text-xs text-slate-400">Gefiltert: {filter}</span>}
      </form>
      <ErrorBox error={q.error} />
      {!q.data && !q.error ? (
        <p className="text-sm text-slate-500">Lädt …</p>
      ) : list.length === 0 && !q.error ? (
        <Empty>Noch keine Routing-Entscheidungen. Sie entstehen, wenn der Orchestrator route_task aufruft.</Empty>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {list.map((d) => (
            <DecisionCard key={d.id} d={d} />
          ))}
        </div>
      )}
    </div>
  );
}
