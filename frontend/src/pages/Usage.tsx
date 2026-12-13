import { useState } from "react";
import { api } from "../api/client";
import type { UsageOverview } from "../api/types";
import { Cost, TokenMeter, UsageBar } from "../components/TokenMeter";
import { Card, Empty, ErrorBox, MeasuredValue, PageHeader } from "../components/ui";
import { formatCompact, formatInt, qualityLabel, usageKinds } from "../labels";
import { useLiveQuery } from "../live";

function DayChart({ data }: { data: UsageOverview }) {
  const max = Math.max(1, ...data.by_day.map((d) => d.total_tokens));
  // Ab gut einem Monat passen keine Beschriftungen mehr unter die Balken: nur noch Anfang und Ende.
  const many = data.by_day.length > 31;
  const labelled = many ? [...data.by_day.slice(0, 1), ...data.by_day.slice(-1)] : data.by_day;
  return (
    <figure aria-label="Tokens je Tag">
      <div className={`flex h-40 items-end ${many ? "gap-px" : "gap-2"}`}>
        {data.by_day.map((d) => {
          const height = (d.total_tokens / max) * 100;
          return (
            <div key={d.day} className="flex h-full flex-1 flex-col justify-end" title={`${d.day}: ${formatInt(d.total_tokens)} Tokens`}>
              <div className="flex flex-col-reverse gap-px overflow-hidden rounded-md" style={{ height: `${height}%` }}>
                {usageKinds.map((k) =>
                  d[k.key] > 0 ? (
                    <span key={k.key} className={k.color} style={{ height: `${(d[k.key] / Math.max(1, d.total_tokens)) * 100}%` }} />
                  ) : null,
                )}
              </div>
            </div>
          );
        })}
      </div>
      <div className={`mt-1 flex gap-2 text-center text-xs text-slate-500 ${many ? "justify-between" : ""}`}>
        {labelled.map((d) => (
          <span key={d.day} className={many ? "tnum" : "tnum flex-1"}>
            {new Date(`${d.day}T12:00:00Z`).toLocaleDateString(
              "de-DE",
              many ? { day: "numeric", month: "short", year: "numeric" } : { weekday: "short", day: "numeric" },
            )}
          </span>
        ))}
      </div>
      <figcaption className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-400">
        {usageKinds.map((k) => (
          <span key={k.key} className="flex items-center gap-1.5">
            <span className={`h-2 w-2 rounded-full ${k.color}`} aria-hidden />
            {k.label}
          </span>
        ))}
      </figcaption>
    </figure>
  );
}

function ClaudeCodeUsage() {
  const [days, setDays] = useState(7);
  const usage = useLiveQuery(() => api.observedUsage(days), [days]);
  const d = usage.data;
  return (
    <section aria-label="Claude-Code-Verbrauch" className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h2 className="text-xl text-slate-50">Claude Code</h2>
        <div role="group" aria-label="Zeitraum" className="glass flex gap-0.5 rounded-lg border border-slate-800 p-0.5 text-sm">
          {[1, 7, 30, 0].map((n) => (
            <button
              key={n}
              aria-pressed={days === n}
              onClick={() => setDays(n)}
              className={`rounded-md px-3 py-1 ${days === n ? "bg-sky-950 font-medium text-slate-50 shadow-[inset_0_0_0_1px_var(--a-line)]" : "text-slate-400 hover:text-slate-200"}`}
            >
              {n === 0 ? "Gesamt" : n === 1 ? "Heute" : `${n} Tage`}
            </button>
          ))}
        </div>
      </div>
      <ErrorBox error={usage.error} />
      {d && (
        <div className="grid gap-6 xl:grid-cols-[2fr_3fr]">
          <Card
            title={
              days === 0
                ? `Gesamt seit ${new Date(d.since).toLocaleDateString("de-DE", { timeZone: "UTC" })}`
                : days === 1
                  ? "Heute"
                  : `Letzte ${days} Tage`
            }
          >
            <TokenMeter totals={d.total} />
          </Card>
          <Card title="Je Tag">{d.days > 1 ? <DayChart data={d} /> : <TokenMeter totals={d.today} caption="heute" />}</Card>
          <Card title="Je Konto">
            {d.by_account.length === 0 ? (
              <Empty>Noch keine Daten.</Empty>
            ) : (
              <ul className="space-y-3 text-sm">
                {d.by_account.map((a) => (
                  <li key={`${a.account_label}|${a.account_email ?? ""}`}>
                    <div className="flex items-baseline justify-between gap-3">
                      <span className="min-w-0 truncate">
                        {a.account_label || "ohne Kontobezeichnung"}
                        {a.account_email && <span className="text-xs text-slate-500"> {a.account_email}</span>}
                      </span>
                      <span className="tnum shrink-0" title={`${formatInt(a.total_tokens)} Tokens`}>{formatCompact(a.total_tokens)}</span>
                    </div>
                    <UsageBar totals={a} className="mt-1 h-1.5" />
                    <p className="mt-0.5 text-xs text-slate-500">
                      {formatInt(a.api_request_count)} API-Aufrufe, <Cost totals={a} />
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          <Card title="Je Modell">
            {d.by_model.length === 0 ? (
              <Empty>Noch keine Daten.</Empty>
            ) : (
              <table className="w-full text-left text-sm">
                <thead className="text-xs text-slate-400">
                  <tr>
                    <th className="py-1 pr-3 font-normal">Modell</th>
                    <th className="pr-3 text-right font-normal">Tokens</th>
                    <th className="pr-3 text-right font-normal">Aufrufe</th>
                    <th className="text-right font-normal">Kosten</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800">
                  {d.by_model.map((m) => (
                    <tr key={m.model ?? "?"}>
                      <td className="py-1.5 pr-3 font-mono text-xs">{m.model ?? "nicht gemeldet"}</td>
                      <td className="tnum pr-3 text-right">{formatInt(m.total_tokens)}</td>
                      <td className="tnum pr-3 text-right">{formatInt(m.api_request_count)}</td>
                      <td className="text-right"><Cost totals={m} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
        </div>
      )}
      <p className="text-xs text-slate-500">
        Quelle: OpenTelemetry-Ereignisse von Claude Code. Tokens sind vom Anbieter gemeldet, Kosten laut Claude Code geschätzt
        und nicht die Abrechnung. Tage in UTC. Erfasst ist nur, was seit dem Einrichten der Telemetrie lief; Sitzungsdetails
        werden nach 30 Tagen (Standard) gelöscht, die Tageswerte je Konto und Modell bleiben erhalten.
      </p>
    </section>
  );
}

export function Usage() {
  const usage = useLiveQuery(api.usageSummary);
  const agents = useLiveQuery(api.agents);
  const name = (id: string) => agents.data?.find((a) => a.id === id)?.name ?? id;

  return (
    <div className="space-y-6">
      <PageHeader title="Verbrauch" />
      <ClaudeCodeUsage />
      <h2 className="text-xl text-slate-50">Läufe des Command Centers</h2>
      <ErrorBox error={usage.error} />
      <Card title="Verbrauch je Agent">
        {usage.data?.length === 0 && (
          <Empty>
            Noch keine Verbrauchsdaten. Sie entstehen ausschließlich durch echte Agentenläufe über einen Adapter – es werden
            keine Werte geschätzt oder erfunden.
          </Empty>
        )}
        {usage.data && usage.data.length > 0 && (
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-slate-400">
              <tr>
                <th className="py-2 pr-3">Agent</th>
                <th className="pr-3">Läufe</th>
                <th className="pr-3">Input-Tokens</th>
                <th className="pr-3">Output-Tokens</th>
                <th className="pr-3">Kosten</th>
                <th>Laufzeit</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {usage.data.map((r) => (
                <tr key={r.agent_id}>
                  <td className="py-2 pr-3">{name(r.agent_id)}</td>
                  <td className="pr-3">{r.records}</td>
                  <td className="pr-3">
                    <MeasuredValue value={r.input_tokens.value} quality={r.input_tokens.quality} missing={r.input_tokens.missing_records} />
                  </td>
                  <td className="pr-3">
                    <MeasuredValue value={r.output_tokens.value} quality={r.output_tokens.quality} missing={r.output_tokens.missing_records} />
                  </td>
                  <td className="pr-3">
                    <MeasuredValue value={r.cost.value} quality={r.cost.quality} unit={r.currency ?? undefined} missing={r.cost.missing_records} />
                  </td>
                  <td>
                    <MeasuredValue
                      value={r.duration_ms.value === null ? null : Math.round(r.duration_ms.value / 1000)}
                      quality={r.duration_ms.quality}
                      unit="s"
                      missing={r.duration_ms.missing_records}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <Card title="Kennzeichnung der Werte">
        <ul className="grid gap-1 text-sm text-slate-300 md:grid-cols-2">
          {Object.values(qualityLabel).map((l) => (
            <li key={l}>{l}</li>
          ))}
        </ul>
        <p className="mt-2 text-xs text-slate-500">
          Bei Summen gilt die schwächste Herkunft der eingeflossenen Werte. Läufe ohne Wert werden gezählt und angezeigt.
        </p>
      </Card>
    </div>
  );
}
