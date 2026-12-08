import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { AiccEvent } from "../api/types";
import { Badge, Card, Empty, inputCls, PageHeader } from "../components/ui";
import { formatTime } from "../labels";
import { useLive } from "../live";

const actorKind = { user: "info", orchestrator: "warn", agent: "ok", system: "neutral" } as const;
const actorLabel = { user: "Benutzer", orchestrator: "Orchestrator", agent: "Agent", system: "System" };

function summary(e: AiccEvent): string {
  const d = e.data;
  switch (e.type) {
    case "task.status_changed":
      return `${String(d.from)} → ${String(d.to)}${d.reason ? ` (${String(d.reason)})` : ""}`;
    case "task.assigned":
      return `${String(d.agent_name)} als ${String(d.role)} – Grund: ${String(d.reason)}`;
    case "task.created":
      return String(d.title ?? "");
    case "task.gate_rejected":
      return Array.isArray(d.reasons) ? d.reasons.join(" · ") : "";
    case "check.reported":
      return `${String(d.name)}: ${String(d.from)} → ${String(d.to)}`;
    case "message.stored":
      return `${String(d.type)} an ${String(d.recipient_kind)}`;
    case "agent.registered":
      return `${String(d.name)} (${String(d.adapter_type)})`;
    case "run.waiting_gpu":
      return String(d.reason ?? "wartet auf die Grafikkarte");
    default:
      if (e.type.startsWith("observed.")) {
        // Beobachtete Claude-Code-Sitzung (Hook-Ereignis)
        const parts = [d.account ? `[${String(d.account)}]` : "", String(d.agent_type ?? "")];
        if (d.tool_name) parts.push(`${String(d.tool_name)}${d.summary ? ` ${String(d.summary)}` : ""}`);
        if (d.status) parts.push(String(d.status));
        if (d.task_id) parts.push("delegiert über MCP");
        return parts.filter(Boolean).join(" · ");
      }
      return "";
  }
}

export function EventList({ events }: { events: AiccEvent[] }) {
  if (events.length === 0) return <Empty>Noch keine Ereignisse.</Empty>;
  return (
    <ul className="divide-y divide-slate-800 font-mono text-xs">
      {events.map((e) => (
        <li key={e.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 py-1.5">
          <span className="text-slate-500">#{e.id}</span>
          <span className="text-slate-400">{formatTime(e.created_at)}</span>
          <Badge kind={actorKind[e.actor_kind]}>{actorLabel[e.actor_kind]}</Badge>
          <span className="text-slate-200">{e.type}</span>
          {e.task_id && (
            <Link to={`/tasks/${e.task_id}`} className="text-sky-400 hover:underline">
              Aufgabe
            </Link>
          )}
          <span className="text-slate-400">{summary(e)}</span>
        </li>
      ))}
    </ul>
  );
}

export function Monitor() {
  const { events, state } = useLive();
  const [filter, setFilter] = useState("");
  const shown = useMemo(
    () => events.filter((e) => !filter || e.type.includes(filter)).slice().reverse(),
    [events, filter],
  );
  return (
    <div className="space-y-4">
      <PageHeader title="Live Monitor" />
      <p className="text-sm text-slate-400">
        Zeigt ausschließlich Ereignisse, die das Backend gespeichert hat. Tool-Aufrufe und Terminalausgaben einzelner
        Agenten erscheinen erst, wenn ein Adapter sie liefert – derzeit ist keiner angebunden.
      </p>
      <Card
        title={`Ereignisse (${shown.length})`}
        actions={
          <input
            aria-label="Nach Ereignistyp filtern"
            className={`${inputCls} w-56`}
            placeholder="Filter, z. B. task."
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
        }
      >
        {state !== "live" && <p className="mb-2 text-xs text-amber-300">Stream nicht verbunden – Anzeige ggf. unvollständig.</p>}
        <EventList events={shown} />
      </Card>
    </div>
  );
}
