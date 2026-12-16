import { Suspense, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { api } from "../api/client";
import { useLive, useLiveQuery } from "../live";
import { AccountSwitcher } from "./AccountSwitcher";
import { AppIcon, type IconName } from "./icons";
import { Lamp } from "./ui";

const nav = [
  { to: "/", label: "Dashboard", icon: "dashboard" as IconName, end: true },
  { to: "/netz", label: "Agentennetz", icon: "network" as IconName },
  { to: "/claude-code", label: "Claude Code", icon: "terminal" as IconName },
  { to: "/monitor", label: "Live Monitor", icon: "monitor" as IconName },
  { to: "/tasks", label: "Aufgaben", icon: "tasks" as IconName },
  { to: "/agents", label: "Agenten", icon: "agents" as IconName },
  { to: "/projects", label: "Projekte", icon: "projects" as IconName },
  { to: "/usage", label: "Verbrauch", icon: "usage" as IconName },
  { to: "/benchmark", label: "Benchmark", icon: "benchmark" as IconName },
  { to: "/routing", label: "Routing", icon: "routing" as IconName },
];

// Bereiche aus der Projektanweisung, die noch nicht umgesetzt sind – sichtbar, aber ehrlich markiert.
const planned = [
  "Team Communication",
  "Workflow Builder",
  "Discord Control",
  "Memory & Knowledge",
  "Security & Permissions",
  "Settings",
];

const streamLabel = { live: "Live verbunden", connecting: "Verbinde …", reconnecting: "Verbindung unterbrochen" };
const streamTone = { live: "ok", connecting: "warn", reconnecting: "bad" } as const;

function Logo() {
  return (
    <span
      className="grid h-7 w-7 place-items-center rounded-md text-on-accent shadow-[0_0_18px_var(--a-glow)]"
      style={{ background: "linear-gradient(135deg, var(--b1), var(--b2))" }}
      aria-hidden
    >
      <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={2.2} strokeLinecap="round">
        <circle cx="12" cy="12" r="2.2" fill="currentColor" stroke="none" />
        <path d="M12 3.5v4M12 16.5v4M3.5 12h4M16.5 12h4" />
      </svg>
    </span>
  );
}

/** Nur in der Desktop-App: Command Center (Backend) beenden. */
function ShutdownButton() {
  const [state, setState] = useState<"idle" | "confirm" | "done">("idle");
  if (state === "done") {
    return <p className="px-3 text-xs text-slate-400">Beendet – dieses Fenster kannst du schließen.</p>;
  }
  return state === "idle" ? (
    <button className="mx-3 text-left text-xs text-slate-500 hover:text-slate-200" onClick={() => setState("confirm")}>
      Command Center beenden …
    </button>
  ) : (
    <div className="mx-3 space-y-1 text-xs">
      <p className="text-slate-300">Wirklich beenden? Laufende Läufe werden abgebrochen, Hooks melden nichts mehr.</p>
      <div className="flex gap-3">
        <button
          className="text-rose-300 hover:text-rose-200"
          onClick={() => void api.shutdown().then(() => setState("done"), () => setState("idle"))}
        >
          Beenden
        </button>
        <button className="text-slate-400 hover:text-slate-200" onClick={() => setState("idle")}>
          Abbrechen
        </button>
      </div>
    </div>
  );
}

export function Layout() {
  const { state } = useLive();
  const health = useLiveQuery(api.health);
  const approvals = useLiveQuery(() => api.approvals({ pending_only: true }));
  const pending = approvals.data?.length ?? 0;
  return (
    <div className="flex min-h-screen">
      <aside className="hidden w-64 shrink-0 flex-col px-3 py-4 md:flex">
        <div className="mb-6 flex items-center gap-2.5 px-2">
          <Logo />
          <span className="font-display text-[15px] font-semibold tracking-wide text-slate-50">AI Command Center</span>
        </div>
        <nav aria-label="Hauptnavigation">
          <ul className="space-y-0.5">
            {nav.map((n) => (
              <li key={n.to}>
                <NavLink
                  to={n.to}
                  end={n.end}
                  className={({ isActive }) =>
                    `relative flex items-center gap-3 rounded-md px-3 py-2 text-sm ${
                      isActive
                        ? "bg-sky-950 font-medium text-slate-50 before:absolute before:top-1/2 before:left-0 before:h-4 before:w-[3px] before:-translate-y-1/2 before:rounded-full before:bg-accent before:shadow-[0_0_10px_var(--a-glow)]"
                        : "text-slate-300 hover:bg-slate-800"
                    }`
                  }
                >
                  <span className="text-slate-400"><AppIcon name={n.icon} /></span>
                  {n.label}
                  {n.to === "/tasks" && pending > 0 && (
                    <span
                      className="ml-auto rounded-full bg-amber-400/15 px-1.5 text-[11px] font-medium text-amber-200 tnum"
                      title={`${pending} Freigabe(n) warten auf dich`}
                    >
                      {pending}
                      <span className="sr-only"> Freigaben warten</span>
                    </span>
                  )}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
        <details className="group mt-6 px-1">
          <summary className="flex cursor-pointer list-none items-center gap-2 rounded-md px-2 py-1.5 text-xs text-slate-500 hover:bg-slate-800">
            <span className="transition-transform group-open:rotate-90"><AppIcon name="chevron" /></span>
            Geplant ({planned.length})
          </summary>
          <ul className="mt-1 space-y-0.5">
            {planned.map((p) => (
              <li key={p} className="px-8 py-1 text-xs text-slate-500" title="Noch nicht umgesetzt (siehe Umsetzungsplan)">
                {p}
              </li>
            ))}
          </ul>
        </details>
        <div className="mt-auto space-y-3 pt-6">
          {health.data?.desktop && <ShutdownButton />}
          <p className="flex items-center gap-2 px-3 text-xs text-slate-500" aria-live="polite">
            <Lamp kind={streamTone[state]} />
            {streamLabel[state]}
          </p>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center justify-between gap-4 px-4 md:px-8">
          <span className="flex items-center gap-2 md:hidden">
            <Logo />
            <span className="font-display text-sm font-semibold">AICC</span>
          </span>
          <span className="hidden md:block" />
          <AccountSwitcher />
        </header>
        <main className="min-w-0 flex-1 px-4 pb-24 md:px-8 md:pb-10">
          <div className="mx-auto max-w-7xl space-y-6">
            <Suspense fallback={<p className="text-sm text-slate-500">Lädt …</p>}>
              <Outlet />
            </Suspense>
          </div>
        </main>
      </div>

      <nav
        aria-label="Navigation (schmal)"
        className="glass fixed inset-x-0 bottom-0 z-10 flex justify-around border-t border-slate-800 py-1.5 md:hidden"
      >
        {nav.slice(0, 5).map((n) => (
          <NavLink
            key={n.to}
            to={n.to}
            end={n.end}
            className={({ isActive }) =>
              `flex flex-col items-center gap-0.5 px-2 py-1 text-[11px] ${isActive ? "text-sky-400" : "text-slate-500"}`
            }
          >
            <AppIcon name={n.icon} />
            {n.label}
          </NavLink>
        ))}
      </nav>
    </div>
  );
}
