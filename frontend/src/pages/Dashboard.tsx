import { Link } from "react-router-dom";
import { api } from "../api/client";
import { totalOf } from "../claude";
import { Cost, TokenMeter, UsageBar } from "../components/TokenMeter";
import { AgentStatusBadge, Badge, Card, Empty, ErrorBox, Lamp, PageHeader, TaskStatusBadge } from "../components/ui";
import { formatCompact, formatTime, observedLabel } from "../labels";
import { useLive, useLiveQuery } from "../live";
import { EventList } from "./Monitor";
import { summarize } from "../summary";

function Stat({ label, value, hint, alert = false }: { label: string; value: number | string; hint?: string; alert?: boolean }) {
  return (
    <div className="px-5 py-4">
      <p className="text-sm text-slate-500">{label}</p>
      <p className={`tnum font-display mt-1 text-3xl leading-tight font-semibold ${alert ? "text-rose-300" : "text-slate-50"}`}>
        {value}
      </p>
      {hint && <p className="mt-0.5 text-xs text-slate-500">{hint}</p>}
    </div>
  );
}

export function Dashboard() {
  const health = useLiveQuery(api.health);
  const agents = useLiveQuery(api.agents);
  const tasks = useLiveQuery(() => api.tasks());
  const observed = useLiveQuery(() => api.observedSessions(true));
  const claudeUsage = useLiveQuery(() => api.observedUsage(7));
  const approvals = useLiveQuery(() => api.approvals({ pending_only: true }));
  const { events } = useLive();

  const s = summarize(agents.data ?? [], tasks.data ?? []);
  const attention = (tasks.data ?? []).filter((t) => ["blocked", "failed", "in_review"].includes(t.status));

  return (
    <div className="space-y-6">
      <PageHeader title="Dashboard" />
      <ErrorBox error={health.error ?? agents.error ?? tasks.error} />

      <div className="glass grid grid-cols-2 divide-slate-800 rounded-xl border border-slate-800 lg:grid-cols-5 lg:divide-x">
        <Stat label="Aktive Agenten" value={s.active} hint={`${agents.data?.length ?? 0} registriert`} />
        <Stat label="Laufende Aufgaben" value={s.running} hint="in Bearbeitung oder Prüfung" />
        <Stat label="Wartende Aufgaben" value={s.waiting} />
        <Stat
          label="Probleme"
          value={s.problems + s.agentErrors}
          hint="blockiert, fehlgeschlagen, Agentfehler"
          alert={s.problems + s.agentErrors > 0}
        />
        <Stat
          label="System"
          value={health.data ? "OK" : health.error ? "Fehler" : "…"}
          hint={health.data ? `Version ${health.data.version}, Schema ${health.data.schema_revision ?? "–"}` : undefined}
        />
      </div>

      {(approvals.data?.length ?? 0) > 0 && (
        <Card title="Wartet auf deine Freigabe">
          <ul className="divide-y divide-slate-800">
            {approvals.data?.map((a) => {
              const task = tasks.data?.find((t) => t.id === a.task_id);
              return (
                <li key={a.id} className="flex flex-wrap items-baseline justify-between gap-2 py-2 text-sm">
                  <Link className="text-slate-100 hover:text-sky-300" to={`/tasks/${a.task_id}`}>
                    {a.action === "worktree.merge" ? "Übernehmen: " : "Verwerfen: "}
                    {task?.title ?? a.task_id}
                  </Link>
                  <span className="text-xs text-slate-500">
                    {a.requested_by_kind === "orchestrator" ? "von Claude Code" : "von dir"} · {a.reason}
                  </span>
                </li>
              );
            })}
          </ul>
        </Card>
      )}

      <div className="grid gap-6 xl:grid-cols-2">
        <Card title="Agenten">
          {agents.data && agents.data.length === 0 && (
            <Empty>
              Noch keine Agenten registriert. <Link className="text-sky-400 underline" to="/agents">Agent registrieren</Link>
            </Empty>
          )}
          <ul className="divide-y divide-slate-800">
            {(agents.data ?? []).map((a) => (
              <li key={a.id} className="flex items-center justify-between gap-3 py-2 text-sm">
                <span>
                  {a.name} <span className="text-xs text-slate-500">{a.provider}</span>
                </span>
                <span className="flex items-center gap-2">
                  {a.current_task_id && (
                    <Link to={`/tasks/${a.current_task_id}`} className="text-xs text-sky-400 underline">
                      aktuelle Aufgabe
                    </Link>
                  )}
                  <AgentStatusBadge status={a.status} reason={a.status_reason} />
                </span>
              </li>
            ))}
          </ul>
        </Card>

        <Card title="Braucht Aufmerksamkeit">
          {attention.length === 0 ? (
            <Empty>Keine blockierten, fehlgeschlagenen oder zu prüfenden Aufgaben.</Empty>
          ) : (
            <ul className="divide-y divide-slate-800">
              {attention.map((t) => (
                <li key={t.id} className="flex items-center justify-between gap-3 py-2 text-sm">
                  <Link to={`/tasks/${t.id}`} className="hover:underline">
                    {t.title}
                  </Link>
                  <span className="flex items-center gap-2 text-xs text-slate-500">
                    {formatTime(t.updated_at)} <TaskStatusBadge status={t.status} />
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <div className="grid gap-6 xl:grid-cols-[3fr_2fr]">
        <Card
          title="Claude Code gerade"
          actions={<Link to="/claude-code" className="text-sm text-sky-300 hover:underline">Alle Sitzungen</Link>}
        >
          {(observed.data ?? []).length === 0 ? (
            <Empty>Keine offene Claude-Code-Sitzung gemeldet.</Empty>
          ) : (
            <ul className="divide-y divide-slate-800">
              {(observed.data ?? []).map((o) => (
                <li key={o.id} className="space-y-1.5 py-2.5 text-sm">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="flex min-w-0 items-center gap-2">
                      <Lamp
                        kind={o.status === "waiting_user" || o.status === "error" ? "bad" : o.status === "active" ? "warn" : "ok"}
                        live={o.status === "active"}
                      />
                      {o.cwd ? (
                        <span className="truncate font-mono text-xs">{o.cwd}</span>
                      ) : (
                        <span className="truncate text-xs text-slate-400">Sitzung ohne Hook-Meldungen</span>
                      )}
                    </span>
                    <span className="flex items-center gap-3 text-xs text-slate-400">
                      {o.account_label && <span className="text-sky-300">{o.account_label}</span>}
                      <span>{observedLabel[o.status]}</span>
                      {o.api_request_count > 0 && <span className="tnum text-slate-200">{formatCompact(totalOf(o))} Tokens</span>}
                    </span>
                  </div>
                  {o.agents.some((a) => a.status === "active") && (
                    <div className="flex flex-wrap gap-1.5 pl-4">
                      {o.agents
                        .filter((a) => a.status === "active")
                        .map((a) => (
                          <Badge key={a.agent_id} kind="warn">
                            {a.agent_type}
                            {a.current_tool ? `: ${a.current_tool}` : ""}
                          </Badge>
                        ))}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card
          title="Claude-Code-Verbrauch heute"
          actions={<Link to="/usage" className="text-sm text-sky-300 hover:underline">Verlauf</Link>}
        >
          {claudeUsage.data && <TokenMeter totals={claudeUsage.data.today} caption="heute" />}
          {claudeUsage.data && claudeUsage.data.by_account.length > 0 && (
            <ul className="mt-4 space-y-2 border-t border-slate-800 pt-3 text-sm">
              {claudeUsage.data.by_account.map((a) => (
                <li key={`${a.account_label}|${a.account_email ?? ""}`}>
                  <div className="flex items-baseline justify-between gap-3">
                    <span className="min-w-0 truncate">
                      {a.account_label || "ohne Kontobezeichnung"}
                      {a.account_email && <span className="text-xs text-slate-500"> {a.account_email}</span>}
                    </span>
                    <span className="tnum shrink-0">{formatCompact(a.total_tokens)}</span>
                  </div>
                  <UsageBar totals={a} className="mt-1 h-1" />
                  <p className="mt-0.5 text-xs text-slate-500">
                    letzte 7 Tage, <Cost totals={a} />
                  </p>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <Card title="Letzte Ereignisse">
        <EventList events={events.slice(-15).reverse()} />
      </Card>

      <p className="text-xs text-slate-500">
        Ressourcennutzung (GPU/RAM) und Qualitätsstatus je Agent folgen mit Runner und Benchmark (Phase 2/4).
      </p>
    </div>
  );
}
