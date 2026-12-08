import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { ClaudeProfile } from "../api/types";
import { useLiveQuery } from "../live";
import { authText, authTone, initials } from "../claude";
import { Lamp } from "./ui";

/**
 * Kontowahlschalter in der Kopfleiste: zeigt, welches Claude-Code-Konto Standard ist und mit
 * welcher E-Mail es angemeldet ist; ein Klick macht ein anderes Konto zum Standard
 * (gilt für neu geöffnete Terminals).
 */
export function AccountSwitcher() {
  const accounts = useLiveQuery(() => api.claudeAccounts());
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const data = accounts.data;

  if (!data) return null;
  if (data.profiles.length === 0) {
    return (
      <Link to="/claude-code#konten" className="text-sm font-medium text-sky-300 hover:underline">
        Claude-Code-Konto einrichten
      </Link>
    );
  }

  const switchTo = async (p: ClaudeProfile) => {
    if (p.is_default || busy !== null) return;
    setBusy(p.id);
    setError(null);
    try {
      await api.activateClaudeProfile(p.id);
      accounts.reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  const hint = data.can_switch
    ? "Standardkonto für neu geöffnete Terminals. Laufende Sitzungen behalten ihr Konto."
    : "Umschalten ist nur unter Windows möglich.";

  return (
    <div className="flex min-w-0 items-center gap-3">
      <div
        role="radiogroup"
        aria-label="Standardkonto für Claude Code"
        title={hint}
        className="glass flex min-w-0 gap-0.5 rounded-lg border border-slate-800 p-0.5"
      >
        {data.profiles.map((p) => {
          const selected = p.is_default;
          return (
            <button
              key={p.id}
              type="button"
              role="radio"
              aria-checked={selected}
              disabled={!data.can_switch || busy !== null}
              onClick={() => void switchTo(p)}
              className={`flex min-w-0 items-center gap-2 rounded-md py-1 pr-3 pl-1 text-left ${
                selected ? "bg-sky-950 text-slate-50 shadow-[inset_0_0_0_1px_var(--a-line)]" : "text-slate-400 hover:text-slate-200"
              } disabled:cursor-default`}
            >
              <span className="relative grid h-7 w-7 shrink-0 place-items-center rounded-full bg-sky-950 text-xs font-semibold text-sky-300">
                {initials(p.label)}
                <span className="absolute -right-0.5 -bottom-0.5 rounded-full ring-2 ring-slate-900">
                  <Lamp kind={authTone(p)} live={p.activity.active_sessions > 0} />
                </span>
              </span>
              <span className="min-w-0">
                <span className="block text-sm leading-tight font-medium">{p.label}</span>
                <span className="block max-w-44 truncate text-[11px] leading-tight text-slate-500">
                  {busy === p.id ? "wechsle …" : authText(p)}
                </span>
              </span>
            </button>
          );
        })}
      </div>
      {error && (
        <span role="alert" className="max-w-56 truncate text-xs text-rose-300" title={error}>
          {error}
        </span>
      )}
    </div>
  );
}
