import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { Link } from "react-router-dom";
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

const row = "text-slate-300";

/** Aufgaben der Session (ObservedDelegation). Keine Verknüpfung zur Entscheidung: die Tabelle hat kein task_id. */
function SessionTasks({ sessionId }: { sessionId: string | null }) {
  const q = useLiveQuery(() => (sessionId ? api.observedSession(sessionId) : Promise.resolve(null)), [sessionId]);
  if (!sessionId) return <p className="text-sm text-slate-400">Keine Session erfasst – keine Aufgabe zuordenbar.</p>;
  if (q.error) return <ErrorBox error={q.error} />;
  if (!q.data && !q.error) return <p className="text-sm text-slate-500">Lädt …</p>;
  const tasks = q.data?.delegations ?? [];
  return (
    <div className="space-y-2">
      <p className="text-sm text-slate-300">
        <strong className="text-slate-100">Keine Aufgabe dieser Entscheidung zugeordnet.</strong> Gespeichert wird nur die
        Empfehlung, nicht die daraus entstandene Aufgabe.
      </p>
      {tasks.length > 0 && (
        <>
          <p className="text-xs text-slate-500">Aufgaben, die in derselben Session delegiert wurden (nicht zwingend aus dieser Entscheidung):</p>
          <ul className="space-y-1">
            {tasks.map((t) => (
              <li key={t.task_id} className="flex flex-wrap items-center gap-2 text-xs">
                <span className="font-mono break-all text-slate-400">{t.task_id}</span>
                <span className="text-slate-500">{formatTime(t.created_at)}</span>
                <Link className={`${ghostButtonCls} ml-auto`} to={`/tasks/${encodeURIComponent(t.task_id)}`}>
                  Aufgabe öffnen
                </Link>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

function DecisionDialog({ d, onClose }: { d: RoutingDecision; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.querySelector<HTMLElement>("button")?.focus();
  }, []);
  const onKeyDown = (e: ReactKeyboardEvent) => {
    if (e.key === "Escape") return onClose();
    if (e.key !== "Tab") return;
    const f = Array.from(ref.current?.querySelectorAll<HTMLElement>("button, a[href]") ?? []);
    const first = f[0];
    const last = f[f.length - 1];
    if (!first || !last) return;
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby="routing-dialog-title"
        onKeyDown={onKeyDown}
        className="glass max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-xl border border-slate-700 p-5"
      >
        <div className="flex items-start gap-2">
          <h2 id="routing-dialog-title" className="text-base text-slate-50">
            Routing-Entscheidung: {decisionLabel[d.decision]}
          </h2>
          <button type="button" className={`${ghostButtonCls} ml-auto`} onClick={onClose}>
            Schließen
          </button>
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <Badge kind={decisionTone[d.decision]}>{decisionLabel[d.decision]}</Badge>
          <Badge kind={d.model_hint === "opus" ? "warn" : "info"}>Modell: {modelHintLabel[d.model_hint]}</Badge>
          <span className="text-xs text-slate-500">{formatTime(d.created_at)}</span>
        </div>
        <h3 className="mt-4 text-xs uppercase tracking-wide text-slate-500">Begründung</h3>
        <p className="mt-1 text-sm text-slate-200">{d.reason}</p>
        <h3 className="mt-4 text-xs uppercase tracking-wide text-slate-500">Eskalationsgründe</h3>
        {d.escalation_reasons.length > 0 ? (
          <ul className="mt-1 list-disc pl-5 text-sm text-slate-200">
            {d.escalation_reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-sm text-slate-400">Keine.</p>
        )}
        <h3 className="mt-4 text-xs uppercase tracking-wide text-slate-500">Details</h3>
        <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
          <dt className="text-slate-500">Agent</dt>
          <dd className={row}>{d.agent ?? "– keiner geeignet –"}</dd>
          <dt className="text-slate-500">Agent-ID</dt>
          <dd className={`${row} font-mono break-all`}>{d.agent_id ?? "–"}</dd>
          <dt className="text-slate-500">Kategorie</dt>
          <dd className={row}>{categoryLabel[d.category] ?? d.category}</dd>
          <dt className="text-slate-500">Risiko</dt>
          <dd className={row}>{riskLabel[d.risk_level] ?? d.risk_level}</dd>
          <dt className="text-slate-500">Komplexität</dt>
          <dd className={row}>{complexityLabel[d.complexity] ?? d.complexity}</dd>
          <dt className="text-slate-500">Nötige Stufe</dt>
          <dd className={row}>{levelLabel[d.required_level] ?? d.required_level}</dd>
          <dt className="text-slate-500">Teile</dt>
          <dd className={`tnum ${row}`}>{d.parts}</dd>
          <dt className="text-slate-500">Offene Fragen</dt>
          <dd className={`tnum ${row}`}>{d.open_questions}</dd>
          <dt className="text-slate-500">Session</dt>
          <dd className={`${row} font-mono break-all`}>{d.session_id ?? "–"}</dd>
          <dt className="text-slate-500">Entscheidungs-ID</dt>
          <dd className={`${row} font-mono break-all`}>{d.id}</dd>
        </dl>
        <h3 className="mt-4 text-xs uppercase tracking-wide text-slate-500">Aufgabe</h3>
        <div className="mt-1">
          <SessionTasks sessionId={d.session_id} />
        </div>
      </div>
    </div>
  );
}

function DecisionCard({ d, onOpen }: { d: RoutingDecision; onOpen: (el: HTMLElement) => void }) {
  return (
    <div className="group relative cursor-pointer transition-transform hover:-translate-y-0.5">
      <Card className="transition-colors group-hover:border-slate-600 group-focus-within:border-sky-500">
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
        <p className="mt-3 text-xs text-sky-400 group-hover:underline">Details ›</p>
      </Card>
      {/* Überlagernder Button: ganze Karte klickbar, gültiges HTML (Button darf kein <dl> enthalten). */}
      <button
        type="button"
        aria-label={`Details öffnen: ${decisionLabel[d.decision]}, ${d.reason}`}
        className="absolute inset-0 cursor-pointer rounded-xl focus-visible:outline focus-visible:outline-2 focus-visible:outline-sky-500"
        onClick={(e) => onOpen(e.currentTarget)}
      />
    </div>
  );
}

export function Routing() {
  const [draft, setDraft] = useState("");
  const [filter, setFilter] = useState("");
  const q = useLiveQuery(() => api.routingDecisions(filter), [filter]);
  const list = q.data ?? [];
  const [openId, setOpenId] = useState<string | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const selected = list.find((d) => d.id === openId) ?? null;
  const close = () => {
    setOpenId(null);
    opener.current?.focus();
  };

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
            <DecisionCard
              key={d.id}
              d={d}
              onOpen={(el) => {
                opener.current = el;
                setOpenId(d.id);
              }}
            />
          ))}
        </div>
      )}
      {selected && <DecisionDialog d={selected} onClose={close} />}
    </div>
  );
}
