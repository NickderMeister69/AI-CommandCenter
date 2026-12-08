import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import type { ClaudeAccounts, ClaudeProfile, Project } from "../api/types";
import { formatCompact, formatTime, formatUsd } from "../labels";
import { authText, authTone } from "../claude";
import { Badge, buttonCls, ErrorBox, Field, ghostButtonCls, inputCls, Lamp } from "./ui";

function Check({ ok, children }: { ok: boolean; children: string }) {
  return (
    <span className={`inline-flex items-center gap-1.5 text-xs ${ok ? "text-slate-200" : "text-slate-500"}`}>
      <Lamp kind={ok ? "ok" : "neutral"} />
      {children}
    </span>
  );
}

function ProfileCard({
  profile,
  data,
  projects,
  onChange,
}: {
  profile: ClaudeProfile;
  data: ClaudeAccounts;
  projects: Project[];
  onChange: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [note, setNote] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [cwd, setCwd] = useState("");
  const p = profile;
  const integrated =
    p.integration.hooks && p.integration.telemetry && p.integration.account_matches && (p.integration.mcp ?? true);

  const run = async (action: () => Promise<{ message: string } | ClaudeAccounts>) => {
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      const result = await action();
      if ("message" in result) setNote(result.message);
      onChange();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <article
      aria-label={`Konto ${p.label}`}
      className={`glass flex flex-col gap-3 rounded-xl border p-5 ${p.is_default ? "glow-accent border-sky-700" : "border-slate-800"}`}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="flex items-center gap-2 text-lg text-slate-50">
            <Lamp kind={authTone(p)} live={p.activity.active_sessions > 0} />
            {p.label}
          </h3>
          <p className="truncate text-sm text-slate-300" title={authText(p)}>
            {authText(p)}
            {p.auth.auth_method && p.auth.state === "logged_in" && (
              <span className="text-slate-500"> über {p.auth.auth_method}</span>
            )}
          </p>
        </div>
        {p.is_default ? <Badge kind="info">Standard</Badge> : null}
      </div>

      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
        <dt className="text-slate-400">Ordner</dt>
        <dd className="truncate font-mono text-xs leading-5 text-slate-300" title={p.effective_dir}>
          {p.effective_dir}
          {p.config_dir === null && <span className="font-sans text-slate-500"> (Standardordner)</span>}
        </dd>
        <dt className="text-slate-400">Sitzungen</dt>
        <dd className="text-slate-200">
          {p.activity.active_sessions > 0
            ? `${p.activity.active_sessions} arbeiten gerade`
            : p.activity.open_sessions > 0
              ? `${p.activity.open_sessions} offen`
              : "keine offen"}
          {p.activity.last_activity_at && (
            <span className="text-slate-500">, zuletzt {formatTime(p.activity.last_activity_at)}</span>
          )}
        </dd>
        <dt className="text-slate-400">Verbrauch</dt>
        <dd className="tnum text-slate-200">
          {p.activity.total_tokens > 0 ? (
            <>
              {formatCompact(p.activity.total_tokens)} Tokens{" "}
              <span className="font-sans text-xs text-slate-500">≈ {formatUsd(p.activity.cost_usd_micros)} geschätzt</span>
            </>
          ) : (
            <span className="font-sans text-slate-500">noch nichts gemeldet</span>
          )}
        </dd>
        {p.auth.login_expires_at && (
          <>
            <dt className="text-slate-400">Anmeldung bis</dt>
            <dd className="text-slate-200">{formatTime(p.auth.login_expires_at)}</dd>
          </>
        )}
        <dt className="text-slate-400">Erfassung</dt>
        <dd className="text-slate-200">{p.capture === "full" ? "Abläufe und gekürzte Texte" : "nur Abläufe, keine Texte"}</dd>
      </dl>

      <div className="flex flex-wrap gap-x-4 gap-y-1 border-t border-slate-800 pt-3">
        <Check ok={p.integration.hooks}>Abläufe (Hooks)</Check>
        <Check ok={p.integration.telemetry}>Tokens und Konto (Telemetrie)</Check>
        <Check ok={p.integration.mcp ?? false}>Agenten steuern (MCP)</Check>
        {p.integration.hooks && !p.integration.account_matches && (
          <span className="text-xs text-amber-200">Hooks melden eine andere Kontobezeichnung – neu einrichten.</span>
        )}
        {p.integration.problem && <span className="text-xs text-rose-200">{p.integration.problem}</span>}
      </div>

      <div className="mt-auto flex flex-wrap items-center gap-2">
        {!p.is_default && (
          <button
            className={buttonCls}
            disabled={busy || !data.can_switch}
            onClick={() => void run(() => api.activateClaudeProfile(p.id))}
          >
            Als Standard setzen
          </button>
        )}
        <span className="flex min-w-0 items-center gap-1">
          <select
            aria-label={`Startordner für ${p.label}`}
            className={`${inputCls} w-auto max-w-40 py-1`}
            value={cwd}
            onChange={(e) => setCwd(e.target.value)}
          >
            <option value="">Benutzerordner</option>
            {projects.map((pr) => (
              <option key={pr.id} value={pr.path}>
                {pr.name}
              </option>
            ))}
          </select>
          <button
            className={ghostButtonCls}
            disabled={busy || !data.can_switch || !data.claude_available}
            title={!data.claude_available ? "Befehl „claude“ nicht gefunden" : "Öffnet ein neues Terminal mit diesem Konto"}
            onClick={() => void run(() => api.launchClaudeProfile(p.id, cwd || null))}
          >
            Claude Code starten
          </button>
        </span>
        <button
          className={ghostButtonCls}
          disabled={busy}
          onClick={() => void run(() => api.setupClaudeProfile(p.id))}
          title="Trägt Hooks, Telemetrie und den MCP-Server „aicc“ in dieses Konto ein (mit Sicherungskopie)"
        >
          {integrated ? "Anbindung erneuern" : "Anbindung einrichten"}
        </button>
        {(p.integration.hooks || p.integration.telemetry || p.integration.mcp) && (
          <button className={ghostButtonCls} disabled={busy} onClick={() => void run(() => api.teardownClaudeProfile(p.id))}>
            Anbindung entfernen
          </button>
        )}
        {confirmDelete ? (
          <button
            className="rounded-md border border-rose-800 bg-rose-950 px-3 py-1.5 text-sm text-rose-200"
            disabled={busy}
            onClick={() => void run(() => api.deleteClaudeProfile(p.id))}
          >
            Wirklich aus der Liste entfernen
          </button>
        ) : (
          <button className="px-2 py-1.5 text-sm text-slate-500 hover:text-slate-300" onClick={() => setConfirmDelete(true)}>
            Aus Liste entfernen
          </button>
        )}
      </div>
      {note && <p className="text-xs text-emerald-200" role="status">{note}</p>}
      <ErrorBox error={error} />
    </article>
  );
}

function AddProfile({ onDone }: { onDone: () => void }) {
  const [label, setLabel] = useState("");
  const [dir, setDir] = useState("");
  const [capture, setCapture] = useState<"full" | "metadata">("metadata");
  const [error, setError] = useState<unknown>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await api.createClaudeProfile({ label, config_dir: dir.trim() || null, capture });
      setLabel("");
      setDir("");
      onDone();
    } catch (err) {
      setError(err);
    }
  };

  return (
    <form onSubmit={(e) => void submit(e)} className="space-y-3 rounded-xl border border-dashed border-slate-700 p-5">
      <h3 className="text-base text-slate-100">Konto hinzufügen</h3>
      <div className="grid gap-3 md:grid-cols-[10rem_1fr_12rem]">
        <Field label="Bezeichnung">
          <input className={inputCls} value={label} onChange={(e) => setLabel(e.target.value)} placeholder="privat" required />
        </Field>
        <Field label="Konfigurationsordner (leer = Standardordner)">
          <input
            className={`${inputCls} font-mono`}
            value={dir}
            onChange={(e) => setDir(e.target.value)}
            placeholder="C:\Users\…\.claude-arbeit"
          />
        </Field>
        <Field label="Erfassung">
          <select className={inputCls} value={capture} onChange={(e) => setCapture(e.target.value as "full" | "metadata")}>
            <option value="metadata">nur Abläufe</option>
            <option value="full">Abläufe und Texte</option>
          </select>
        </Field>
      </div>
      <p className="text-xs text-slate-400">
        Anmelden musst du dich in jedem Ordner einmal selbst, zum Beispiel in PowerShell:{" "}
        <code className="font-mono text-slate-300">$env:CLAUDE_CONFIG_DIR="&lt;Ordner&gt;"; claude auth login</code>. Das
        Command Center liest Anmeldungen nur, es verändert sie nie.
      </p>
      <ErrorBox error={error} />
      <button className={buttonCls} type="submit">
        Konto hinzufügen
      </button>
    </form>
  );
}

export function AccountsPanel({
  data,
  projects,
  onChange,
}: {
  data: ClaudeAccounts;
  projects: Project[];
  onChange: () => void;
}) {
  return (
    <div className="space-y-4">
      {!data.claude_available && (
        <p className="text-sm text-amber-200">
          Der Befehl „claude“ wurde nicht gefunden. Anmeldestatus und Starten funktionieren erst, wenn Claude Code installiert
          und im PATH ist.
        </p>
      )}
      {data.profiles.length > 0 && (
        <div className="grid gap-4 lg:grid-cols-2">
          {data.profiles.map((p) => (
            <ProfileCard key={p.id} profile={p} data={data} projects={projects} onChange={onChange} />
          ))}
        </div>
      )}
      <AddProfile onDone={onChange} />
    </div>
  );
}
