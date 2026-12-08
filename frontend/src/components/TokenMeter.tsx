import { totalOf, type Totals } from "../claude";
import { formatCompact, formatInt, formatUsd, usageKinds } from "../labels";

/** Anteile der Verbrauchsarten als durchgehende Leiste. */
export function UsageBar({ totals, className = "h-2" }: { totals: Totals; className?: string }) {
  const total = totalOf(totals);
  if (total === 0) return <div className={`${className} rounded-full bg-slate-800`} />;
  return (
    <div className={`${className} flex gap-px overflow-hidden rounded-full bg-slate-800`} aria-hidden>
      {usageKinds.map((k) => {
        const v = totals[k.key];
        return v > 0 ? <span key={k.key} className={k.color} style={{ width: `${(v / total) * 100}%` }} /> : null;
      })}
    </div>
  );
}

/** Kostenangabe: immer als Schätzung gekennzeichnet; unvollständige Summen werden benannt. */
export function Cost({ totals }: { totals: Totals }) {
  if (totals.api_request_count === 0) return <span className="text-slate-500">–</span>;
  return (
    <span title="Laut Claude Code geschätzte Kosten (nicht die Abrechnung)">
      ≈ {formatUsd(totals.cost_usd_micros)}
      <span className="text-xs text-slate-500"> geschätzt{totals.cost_complete === false ? ", unvollständig" : ""}</span>
    </span>
  );
}

/**
 * Zählwerk einer Sitzung oder eines Zeitraums: Summe groß, darunter Aufteilung und Kosten.
 * Herkunft: Tokens vom Anbieter gemeldet (Claude Code über OpenTelemetry), Kosten geschätzt.
 */
export function TokenMeter({ totals, caption }: { totals: Totals; caption?: string }) {
  const total = totalOf(totals);
  if (totals.api_request_count === 0) {
    return (
      <p className="text-sm text-slate-400">
        Noch keine Verbrauchsdaten gemeldet. Tokens kommen über die Telemetrie von Claude Code – sie ist pro Konto unter
        „Konten“ mit „Anbindung einrichten“ einzuschalten.
      </p>
    );
  }
  return (
    <div className="space-y-3" aria-label="Tokenverbrauch">
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <p className="tnum font-display text-4xl leading-none font-semibold text-slate-50" title={`${formatInt(total)} Tokens`}>
          {formatInt(total)}
        </p>
        <p className="text-sm text-slate-400">
          Tokens{caption ? ` ${caption}` : ""} in {formatInt(totals.api_request_count)} API-Aufrufen
        </p>
      </div>
      <UsageBar totals={totals} className="h-2.5" />
      <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm sm:grid-cols-4">
        {usageKinds.map((k) => (
          <div key={k.key}>
            <dt className="flex items-center gap-1.5 text-xs text-slate-400">
              <span className={`h-2 w-2 rounded-full ${k.color}`} aria-hidden />
              {k.label}
            </dt>
            <dd className="tnum font-medium text-slate-100" title={`${formatInt(totals[k.key])} Tokens`}>
              {formatCompact(totals[k.key])}
            </dd>
          </div>
        ))}
      </dl>
      <p className="text-sm text-slate-300">
        Kosten <Cost totals={totals} />
        <span className="ml-2 text-xs text-slate-500">Tokens: vom Anbieter gemeldet</span>
      </p>
    </div>
  );
}
