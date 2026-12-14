import { useEffect, useMemo, useState } from "react";
import { useLocation, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { ObservedAgent, ObservedSession, ObservedSessionDetail, ObservedStatus, ObservedToolCall } from "../api/types";
import { AccountsPanel } from "../components/AccountsPanel";
import { totalOf } from "../claude";
import { Cost, TokenMeter, UsageBar } from "../components/TokenMeter";
import { Badge, Card, Empty, ErrorBox, ghostButtonCls, inputCls, Lamp, PageHeader } from "../components/ui";
import { formatCompact, formatInt, formatTime, formatUsd, observedLabel, sessionStateText } from "../labels";
import { useLiveQuery } from "../live";

const observedTone = { active: "warn", waiting_user: "bad", idle: "ok", ended: "neutral", error: "bad" } as const;
const toolTone = { running: "warn", succeeded: "ok", failed: "bad", unknown: "neutral" } as const;
const toolLabel = { running: "läuft", succeeded: "ok", failed: "Fehler", unknown: "Ende nicht gemeldet" };

function StatusBadge({ status }: { status: ObservedStatus }) {
  return <Badge kind={observedTone[status]}>{observedLabel[status]}</Badge>;
}

function shortPath(path: string | null): string {
  if (!path) return "–";
  const parts = path.split(/[\\/]/).filter(Boolean);
  return parts.length <= 2 ? path : `…/${parts.slice(-2).join("/")}`;
}

function AgentCard({ agent, calls, isMain }: { agent: ObservedAgent; calls: ObservedToolCall[]; isMain: boolean }) {
  const recent = calls.filter((c) => c.agent_id === agent.agent_id).slice(0, 5);
  const working = agent.status === "active";
  return (
    <div
      className={`rounded-lg border p-3 ${working ? "border-amber-800 bg-amber-950/40" : "border-slate-800 bg-slate-950"}`}
      aria-label={`Agent ${agent.agent_type}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="flex items-center gap-2 font-display text-base text-slate-50">
          <Lamp kind={observedTone[agent.status]} live={working} />
          {agent.agent_type}
          {!isMain && <span className="font-mono text-xs text-slate-500">{agent.agent_id}</span>}
        </p>
        <span className="flex items-center gap-3">
          {agent.api_request_count > 0 && (
            <span className="tnum text-sm text-slate-300" title={`${formatInt(totalOf(agent))} Tokens, ≈ ${formatUsd(agent.cost_usd_micros)} geschätzt`}>
              {formatCompact(totalOf(agent))} Tokens
            </span>
          )}
          <StatusBadge status={agent.status} />
        </span>
      </div>
      {agent.api_request_count > 0 && <UsageBar totals={agent} className="mt-2 h-1" />}
      <p className="mt-2 text-sm text-slate-300">
        {agent.current_tool ? (
          <>
            gerade <span className="font-mono text-amber-200">{agent.current_tool}</span>
          </>
        ) : (
          <span className="text-slate-500">kein Werkzeug aktiv</span>
        )}
        <span className="ml-3 text-xs text-slate-500">{agent.tool_count} Werkzeugaufrufe</span>
      </p>
      {agent.last_message && <p className="mt-1 line-clamp-3 text-sm text-slate-400">„{agent.last_message}“</p>}
      {recent.length > 0 && (
        <ul className="mt-2 space-y-0.5 font-mono text-xs">
          {recent.map((c) => (
            <li key={c.id} className="flex gap-2 text-slate-400">
              <span className={c.status === "failed" ? "text-rose-300" : c.status === "running" ? "text-amber-200" : "text-slate-300"}>
                {c.tool_name}
              </span>
              <span className="truncate">{c.summary ?? ""}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ModelTable({ s }: { s: ObservedSessionDetail }) {
  const rows = s.usage?.by_model ?? [];
  if (rows.length < 2) return null;
  return (
    <section aria-label="Verbrauch je Modell">
      <h3 className="mb-2 text-sm text-slate-200">Je Modell</h3>
      <table className="w-full text-left text-sm">
        <tbody className="divide-y divide-slate-800">
          {rows.map((m) => (
            <tr key={m.model ?? "?"}>
              <td className="py-1.5 pr-3 font-mono text-xs">{m.model ?? "nicht gemeldet"}</td>
              <td className="tnum pr-3 text-right">{formatInt(m.total_tokens)}</td>
              <td className="pr-3 text-right text-xs text-slate-400">{m.api_request_count} Aufrufe</td>
              <td className="text-right">
                <Cost totals={m} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function SessionDetail({ id }: { id: string }) {
  const detail = useLiveQuery(() => api.observedSession(id), [id]);
  if (detail.error) return <ErrorBox error={detail.error} />;
  const s = detail.data;
  if (!s) return <p className="text-slate-400">Lade …</p>;
  const main = s.agents.find((a) => a.agent_id === "main");
  const subs = s.agents.filter((a) => a.agent_id !== "main");
  const agentName = (aid: string) => (aid === "main" ? "Haupt-Agent" : (s.agents.find((a) => a.agent_id === aid)?.agent_type ?? aid));

  return (
    <div className="space-y-6">
      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge status={s.status} />
          {s.account_label && <Badge kind="info">Konto: {s.account_label}</Badge>}
          {s.account_email && <span className="text-sm text-slate-300">angemeldet als {s.account_email}</span>}
        </div>
        <p className="text-sm text-slate-400">{s.status_detail}</p>
        <p className="text-sm">
          <span className="text-slate-400">Zustand </span>
          {sessionStateText(s.state)}
          {s.state && <span className="text-slate-400"> – {s.state.reason}</span>}
        </p>
      </div>

      <TokenMeter totals={s.usage?.total ?? s} caption="in dieser Sitzung" />

      <dl className="grid gap-x-6 gap-y-1 border-y border-slate-800 py-3 text-sm break-words md:grid-cols-2">
        <div><dt className="inline text-slate-400">Projekt </dt><dd className="inline">{s.project ?? "Projekt nicht zugeordnet"}</dd></div>
        <div><dt className="inline text-slate-400">Ordner </dt><dd className="inline font-mono text-xs">{s.cwd ?? "nicht verfügbar"}</dd></div>
        <div><dt className="inline text-slate-400">Modell </dt><dd className="inline">{s.model ?? "nicht verfügbar"}</dd></div>
        <div><dt className="inline text-slate-400">Gestartet </dt><dd className="inline">{formatTime(s.started_at)}</dd></div>
        <div><dt className="inline text-slate-400">Letzte Aktivität </dt><dd className="inline">{formatTime(s.last_event_at)}</dd></div>
        <div>
          <dt className="inline text-slate-400">Letzte Modellanfrage </dt>
          <dd className="inline">
            {s.last_usage_at ? `${formatTime(s.last_usage_at)} (gemeldet nach Abschluss)` : "nicht verfügbar"}
          </dd>
        </div>
        <div>
          <dt className="inline text-slate-400">Eingaben, Werkzeuge, Fehler </dt>
          <dd className="tnum inline">{s.prompt_count} / {s.tool_count} / {s.error_count + s.api_error_count}</dd>
        </div>
        <div>
          <dt className="inline text-slate-400">Erfassung </dt>
          <dd className="inline">{s.capture === "metadata" ? "nur Abläufe" : "mit gekürzten Texten"}</dd>
        </div>
      </dl>
      {s.last_prompt && (
        <p className="text-sm"><span className="text-slate-400">Letzte Eingabe </span>{s.last_prompt}</p>
      )}

      <section aria-label="Agenten dieser Sitzung" className="space-y-2">
        <h3 className="text-sm text-slate-200">Agenten und Zusammenarbeit</h3>
        {main && <AgentCard agent={main} calls={s.tool_calls} isMain />}
        {subs.length > 0 ? (
          <div className="ml-4 space-y-2 border-l border-dashed border-slate-700 pl-4">
            {subs.map((a) => <AgentCard key={a.agent_id} agent={a} calls={s.tool_calls} isMain={false} />)}
          </div>
        ) : (
          <p className="ml-4 text-xs text-slate-500">Keine Subagenten in dieser Sitzung.</p>
        )}
      </section>

      <ModelTable s={s} />

      <section aria-label="Verlauf der Werkzeugaufrufe">
        <h3 className="mb-1 text-sm text-slate-200">Verlauf</h3>
        {s.tool_calls.length === 0 ? (
          <Empty>Noch keine Werkzeugaufrufe gemeldet.</Empty>
        ) : (
          <ul className="divide-y divide-slate-800 text-xs">
            {s.tool_calls.map((c) => (
              <li key={c.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 py-1.5">
                <span className="tnum text-slate-500">{formatTime(c.started_at)}</span>
                <span className="text-slate-300">{agentName(c.agent_id)}</span>
                <span className="font-mono text-sky-300">{c.tool_name}</span>
                <span className="max-w-xl truncate font-mono text-slate-400">{c.summary ?? ""}</span>
                <Badge kind={toolTone[c.status]}>{toolLabel[c.status]}</Badge>
                {c.duration_ms !== null && (
                  <span className="tnum text-slate-500" title="Dauer laut Claude Code (vom Anbieter gemeldet)">{c.duration_ms} ms</span>
                )}
                {c.error && <span className="text-rose-300">{c.error}</span>}
              </li>
            ))}
          </ul>
        )}
      </section>

      {(s.usage?.recent.length ?? 0) > 0 && (
        <section aria-label="Letzte API-Aufrufe">
          <h3 className="mb-1 text-sm text-slate-200">Letzte API-Aufrufe</h3>
          <div className="overflow-x-auto">
          <table className="w-full min-w-[36rem] text-left text-xs">
            <thead className="text-slate-500">
              <tr>
                <th className="py-1 pr-3 font-normal">Zeit</th>
                <th className="pr-3 font-normal">Agent</th>
                <th className="pr-3 font-normal">Modell</th>
                <th className="pr-3 text-right font-normal">Eingabe</th>
                <th className="pr-3 text-right font-normal">Ausgabe</th>
                <th className="pr-3 text-right font-normal">Cache</th>
                <th className="text-right font-normal">Kosten</th>
              </tr>
            </thead>
            <tbody className="tnum divide-y divide-slate-800">
              {s.usage?.recent.slice(0, 15).map((r) => (
                <tr key={r.id}>
                  <td className="py-1 pr-3 text-slate-400">{formatTime(r.occurred_at)}</td>
                  <td className="pr-3 font-sans">{agentName(r.agent_id)}</td>
                  <td className="pr-3 font-mono text-slate-400">{r.model ?? "–"}</td>
                  <td className="pr-3 text-right">{formatInt(r.input_tokens)}</td>
                  <td className="pr-3 text-right">{formatInt(r.output_tokens)}</td>
                  <td className="pr-3 text-right">{formatInt(r.cache_read_tokens + r.cache_creation_tokens)}</td>
                  <td className="text-right text-slate-300">{r.cost_usd_micros === null ? "–" : `≈ ${formatUsd(r.cost_usd_micros)}`}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </section>
      )}
    </div>
  );
}

function SetupHint() {
  return (
    <div className="space-y-2 text-sm text-slate-300">
      <p>
        Noch keine Claude-Code-Sitzung gemeldet. Lege unten unter „Konten“ dein Konto an und klicke „Anbindung einrichten“, oder
        einmalig in PowerShell im Projektordner:
      </p>
      <pre className="rounded-md border border-slate-800 bg-slate-950 p-3 font-mono text-xs whitespace-pre-wrap">
{`.\\scripts\\install-claude-hooks.ps1 -Account privat -Capture full
# zweites Konto mit eigenem Konfigurationsordner:
.\\scripts\\install-claude-hooks.ps1 -Account petaFuel -Capture metadata -ConfigDir "<Ordner>"`}
      </pre>
      <p className="text-slate-400">
        Danach Claude Code neu starten. Die Claude-App (Chat) bietet keine solche Schnittstelle und kann nicht beobachtet werden.
      </p>
    </div>
  );
}

function SessionRow({ s, selected, onSelect }: { s: ObservedSession; selected: boolean; onSelect: () => void }) {
  const active = s.agents.filter((a) => a.status === "active").length;
  return (
    <button
      onClick={onSelect}
      aria-current={selected ? "true" : undefined}
      className={`relative w-full rounded-md px-3 py-2 text-left text-sm ${
        selected
          ? "bg-slate-800 before:absolute before:top-1/2 before:left-0 before:h-5 before:w-[3px] before:-translate-y-1/2 before:rounded-full before:bg-accent"
          : "hover:bg-slate-800/60"
      }`}
    >
      <span className="flex items-center justify-between gap-2">
        <span className="flex min-w-0 items-center gap-2">
          <Lamp kind={observedTone[s.status]} live={s.status === "active"} />
          {s.cwd ? (
            <span className="truncate font-mono text-xs text-slate-200">{shortPath(s.cwd)}</span>
          ) : (
            <span className="truncate text-xs text-slate-400" title={s.id}>
              nur Verbrauchsdaten
            </span>
          )}
        </span>
        <span className="tnum shrink-0 text-xs text-slate-300">
          {s.api_request_count > 0 ? `${formatCompact(totalOf(s))} Tokens` : ""}
        </span>
      </span>
      <span className="mt-1 flex flex-wrap gap-x-3 text-xs text-slate-400">
        <span className="text-slate-200">{s.project ?? "Projekt nicht zugeordnet"}</span>
        <span title={s.state?.reason}>{sessionStateText(s.state)}</span>
        <span className="font-mono">{s.model ?? "Modell nicht verfügbar"}</span>
        {s.account_label && <span className="text-sky-300">{s.account_label}</span>}
        <span>
          {s.agents.length} Agent{s.agents.length === 1 ? "" : "en"}
          {active > 0 ? `, ${active} aktiv` : ""}
        </span>
        <span>{formatTime(s.last_event_at)}</span>
      </span>
    </button>
  );
}

export function ClaudeCode() {
  const [activeOnly, setActiveOnly] = useState(true);
  const [account, setAccount] = useState("");
  const [params] = useSearchParams();
  const [selected, setSelected] = useState<string | null>(params.get("sitzung"));
  const sessions = useLiveQuery(() => api.observedSessions(activeOnly), [activeOnly]);
  const accounts = useLiveQuery(() => api.claudeAccounts());
  const projects = useLiveQuery(api.projects);
  const location = useLocation();

  useEffect(() => {
    if (location.hash === "#konten") document.getElementById("konten")?.scrollIntoView();
  }, [location.hash]);

  const labels = useMemo(
    () => Array.from(new Set((sessions.data ?? []).map((s) => s.account_label).filter(Boolean))).sort(),
    [sessions.data],
  );
  const list: ObservedSession[] = (sessions.data ?? []).filter((s) => !account || s.account_label === account);
  // Die Auswahl gilt nur, solange sie zum aktuellen Filter passt – sonst erste passende Sitzung.
  const current = list.some((s) => s.id === selected) ? selected : (list[0]?.id ?? null);

  return (
    <>
      <PageHeader title="Claude Code">Deine Sitzungen live – nur beobachtet, nichts wird gesteuert.</PageHeader>
      <ErrorBox error={sessions.error} />
      <div className="grid gap-6 xl:grid-cols-[22rem_1fr]">
        <Card
          title="Sitzungen"
          className="self-start"
          actions={
            <label className="flex items-center gap-1.5 text-xs text-slate-400">
              <input type="checkbox" checked={activeOnly} onChange={(e) => setActiveOnly(e.target.checked)} /> nur offene
            </label>
          }
        >
          {labels.length > 0 && (
            <div className="pb-2">
              <select className={inputCls} value={account} onChange={(e) => setAccount(e.target.value)} aria-label="Konto">
                <option value="">alle Konten</option>
                {labels.map((a) => <option key={a} value={a}>{a}</option>)}
              </select>
            </div>
          )}
          {list.length === 0 ? (
            sessions.data && (
              <div>{activeOnly ? <Empty>Gerade keine offene Sitzung.</Empty> : <SetupHint />}</div>
            )
          ) : (
            <ul className="-mx-2 space-y-0.5">
              {list.map((s) => (
                <li key={s.id}>
                  <SessionRow s={s} selected={current === s.id} onSelect={() => setSelected(s.id)} />
                </li>
              ))}
            </ul>
          )}
          {activeOnly && (
            <div className="pt-4">
              <button className={`${ghostButtonCls} w-full`} onClick={() => setActiveOnly(false)}>
                Auch beendete anzeigen
              </button>
            </div>
          )}
        </Card>
        <Card title="Sitzung">{current ? <SessionDetail id={current} /> : <SetupHint />}</Card>
      </div>

      <section id="konten" aria-label="Konten" className="scroll-mt-20 space-y-3">
        <div className="flex flex-wrap items-end justify-between gap-3 pt-4">
          <div>
            <h2 className="text-xl text-slate-50">Konten</h2>
            <p className="text-sm text-slate-500">Das Standardkonto gilt für neu geöffnete Terminals.</p>
          </div>
          <button className={ghostButtonCls} onClick={() => void api.claudeAccounts(true).then(accounts.reload)}>
            Anmeldestatus neu prüfen
          </button>
        </div>
        <ErrorBox error={accounts.error} />
        {accounts.data && <AccountsPanel data={accounts.data} projects={(projects.data ?? []).filter((p) => p.status !== "archived")} onChange={accounts.reload} />}
      </section>
    </>
  );
}
