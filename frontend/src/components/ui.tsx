import { cloneElement, useId, type ReactElement, type ReactNode } from "react";
import type { AgentStatus, CheckStatus, MeasurementQuality, TaskStatus } from "../api/types";
import { agentStatusLabel, checkStatusLabel, qualityLabel, taskStatusLabel } from "../labels";
import { ApiError } from "../api/client";

const tone = {
  neutral: { cls: "bg-slate-800 text-slate-300", lamp: "bg-lamp-off" },
  info: { cls: "bg-sky-950 text-sky-300", lamp: "bg-sky-400" },
  ok: { cls: "bg-emerald-950 text-emerald-200", lamp: "bg-lamp-ok" },
  warn: { cls: "bg-amber-950 text-amber-200", lamp: "bg-lamp-busy" },
  bad: { cls: "bg-rose-950 text-rose-200", lamp: "bg-lamp-stop" },
} as const;
export type Tone = keyof typeof tone;

/** Statuspunkt: grün ok, gelb arbeitet, rot braucht dich/Fehler. */
export function Lamp({ kind, live = false, label }: { kind: Tone; live?: boolean; label?: string }) {
  return (
    <span
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      className={`inline-block h-2 w-2 shrink-0 rounded-full ${tone[kind].lamp} ${live ? "lamp-live" : ""}`}
    />
  );
}

/** Statusmarke: getönte Pille, Farbe trägt die Bedeutung. */
export function Badge({ children, kind = "neutral", title }: { children: ReactNode; kind?: Tone; title?: string }) {
  return (
    <span
      title={title}
      className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap ${tone[kind].cls}`}
    >
      {children}
    </span>
  );
}

const agentTone: Record<AgentStatus, Tone> = {
  offline: "neutral",
  connecting: "info",
  ready: "ok",
  waiting: "info",
  busy: "warn",
  reviewing: "info",
  error: "bad",
  paused: "neutral",
  stopped: "neutral",
};

export function AgentStatusBadge({ status, reason }: { status: AgentStatus; reason?: string | null }) {
  return (
    <Badge kind={agentTone[status]} title={reason ?? undefined}>
      {agentStatusLabel[status]}
    </Badge>
  );
}

const taskTone: Record<TaskStatus, Tone> = {
  new: "neutral",
  planned: "neutral",
  waiting: "info",
  assigned: "info",
  in_progress: "warn",
  blocked: "bad",
  in_review: "info",
  succeeded: "ok",
  failed: "bad",
  cancelled: "neutral",
};

export function TaskStatusBadge({ status }: { status: TaskStatus }) {
  return <Badge kind={taskTone[status]}>{taskStatusLabel[status]}</Badge>;
}

const checkTone: Record<CheckStatus, Tone> = {
  pending: "neutral",
  passed: "ok",
  failed: "bad",
  skipped: "warn",
  error: "bad",
};

export function CheckStatusBadge({ status }: { status: CheckStatus }) {
  return <Badge kind={checkTone[status]}>{checkStatusLabel[status]}</Badge>;
}

/** Zeigt einen Messwert immer zusammen mit seiner Herkunft. */
export function MeasuredValue({
  value,
  quality,
  unit,
  missing = 0,
}: {
  value: number | null;
  quality: MeasurementQuality;
  unit?: string;
  missing?: number;
}) {
  if (value === null || quality === "unavailable") {
    return <span className="text-slate-500">nicht verfügbar</span>;
  }
  return (
    <span>
      {value.toLocaleString("de-DE")}
      {unit ? ` ${unit}` : ""}{" "}
      <span className="text-xs text-slate-400">({qualityLabel[quality]}{missing > 0 ? `, ${missing} ohne Wert` : ""})</span>
    </span>
  );
}

export function Card({
  title,
  children,
  actions,
  className = "",
}: {
  title?: ReactNode;
  children: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <section className={`glass min-w-0 rounded-xl border border-slate-800 p-5 ${className}`}>
      {(title || actions) && (
        <div className="mb-3 flex items-center justify-between gap-2">
          {title && <h2 className="text-[15px] text-slate-50">{title}</h2>}
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

export function PageHeader({ title, children, actions }: { title: string; children?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-3 pb-1">
      <div className="max-w-3xl">
        <h1 className="text-[28px] leading-tight text-slate-50">{title}</h1>
        {children && <p className="mt-1 text-sm text-slate-500">{children}</p>}
      </div>
      {actions}
    </header>
  );
}

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  const msg = error instanceof Error ? error.message : String(error);
  const reasons = error instanceof ApiError ? error.reasons : [];
  return (
    <div role="alert" className="rounded-md border border-rose-800 bg-rose-950 p-3 text-sm text-rose-100">
      <p>{msg}</p>
      {reasons.length > 0 && (
        <ul className="mt-1 list-disc pl-5">
          {reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="py-4 text-sm text-slate-500">{children}</p>;
}

export const inputCls =
  "w-full rounded-md border border-slate-700 border-b-slate-600 bg-slate-900 px-2.5 py-1.5 text-sm text-slate-100 placeholder:text-slate-600 focus:border-b-2 focus:border-b-sky-600 focus:outline-none";
export const buttonCls =
  "rounded-md whitespace-nowrap bg-accent px-3.5 py-1.5 text-sm font-medium text-on-accent hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-50";
export const ghostButtonCls =
  "rounded-md whitespace-nowrap border border-slate-700 bg-slate-900 px-3.5 py-1.5 text-sm text-slate-100 hover:bg-slate-800 disabled:opacity-50";

/**
 * Beschriftetes Formularfeld. Beschriftung und Feld werden über id/htmlFor verknüpft (nicht durch
 * Einschließen), damit der zugängliche Name nicht den gewählten Wert eines Auswahlfelds enthält.
 */
export function Field({ label, children }: { label: string; children: ReactElement<{ id?: string }> }) {
  const generated = useId();
  const id = children.props.id ?? generated;
  return (
    <div className="block space-y-1 text-sm">
      <label htmlFor={id} className="text-slate-400">
        {label}
      </label>
      {cloneElement(children, { id })}
    </div>
  );
}
