import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { Agent, Run, TaskDetail } from "../api/types";
import { Badge, buttonCls, Empty, ErrorBox, ghostButtonCls } from "../components/ui";
import { failureKindLabel, formatTime, runStatusLabel } from "../labels";
import { useLiveQuery } from "../live";

const runTone = {
  queued: "info",
  running: "warn",
  succeeded: "ok",
  failed: "bad",
  timed_out: "bad",
  cancelled: "neutral",
  interrupted: "bad",
} as const;

function duration(run: Run): string {
  if (!run.started_at) return "–";
  const end = run.ended_at ? new Date(run.ended_at) : new Date();
  const s = Math.max(0, Math.round((end.getTime() - new Date(run.started_at).getTime()) / 1000));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`;
}

/** Ausgabe eines Laufs – Quelle ist das Protokoll im Backend, aktualisiert bei jedem Ereignis. */
function RunOutput({ run }: { run: Run }) {
  const log = useLiveQuery(() => api.runLog(run.id, 1000), [run.id]);
  const box = useRef<HTMLPreElement>(null);
  useEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [log.data]);
  return (
    <div className="space-y-1">
      <ErrorBox error={log.error} />
      {log.data && log.data.truncated && (
        <p className="text-xs text-slate-500">
          Zeigt die letzten {log.data.lines.length} von {log.data.total_lines} Zeilen.
        </p>
      )}
      <pre
        ref={box}
        aria-label="Ausgabe des Laufs"
        className="max-h-96 overflow-auto rounded-md border border-slate-800 bg-slate-950 p-3 font-mono text-xs whitespace-pre-wrap text-slate-200"
      >
        {log.data && log.data.lines.length > 0 ? log.data.lines.join("\n") : "– noch keine Ausgabe –"}
      </pre>
    </div>
  );
}

export function RunsPanel({ task, agent }: { task: TaskDetail; agent: Agent | undefined }) {
  const runs = useLiveQuery(() => api.runs(task.id), [task.id]);
  const adapters = useLiveQuery(api.adapters);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const list = runs.data ?? [];
  const active = list.find((r) => r.status === "queued" || r.status === "running");
  const shown = list.find((r) => r.id === selected) ?? list[0];

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
      runs.reload();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  // Was der Adapter zum Ausführen braucht, steht im Katalog. Ohne Katalog vorsichtig: Shell-Recht und Ordner.
  const adapter = adapters.data?.find((a) => a.type_name === agent?.adapter_type);
  const needsPermission = adapter ? (adapter.required_permission ?? null) : "exec.shell";
  const needsFolder = adapter ? adapter.capabilities.supports_working_directory !== false : true;
  const hints: string[] = [];
  if (!agent) hints.push("Kein verantwortlicher Agent zugewiesen.");
  else {
    if (!agent.adapter_implemented) hints.push(`Für „${agent.name}“ gibt es noch keinen ausführbaren Adapter.`);
    if (needsPermission && !agent.permissions.includes(needsPermission))
      hints.push(`„${agent.name}“ fehlt die Berechtigung ${needsPermission}.`);
  }
  if (needsFolder && !task.project_id) hints.push("Die Aufgabe ist keinem Projekt (Arbeitsordner) zugeordnet.");
  if (!["assigned", "in_progress"].includes(task.status)) hints.push("Starten nur bei Status „Zugewiesen“ oder „In Bearbeitung“.");

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        {active ? (
          <button className={ghostButtonCls} disabled={busy} onClick={() => act(() => api.cancelRun(active.id))}>
            Lauf abbrechen
          </button>
        ) : (
          <button className={buttonCls} disabled={busy || hints.length > 0} onClick={() => act(() => api.startRun(task.id))}>
            Lauf starten
          </button>
        )}
        {hints.length > 0 && !active && <span className="text-xs text-amber-300">{hints.join(" ")}</span>}
      </div>
      <ErrorBox error={error ?? runs.error} />

      {list.length > 0 && (
        <p className="text-xs text-slate-400">
          Versuche dieser Runde: {task.round_attempts}/{task.max_run_attempts} · insgesamt {task.attempts}
        </p>
      )}
      {list.length === 0 ? (
        <Empty>Noch keine Läufe.</Empty>
      ) : (
        <>
          <ul className="divide-y divide-slate-800 text-sm">
            {list.map((r) => (
              <li key={r.id}>
                <button
                  className={`flex w-full flex-wrap items-center gap-2 py-1.5 text-left ${shown?.id === r.id ? "font-medium text-slate-50" : "text-slate-300"}`}
                  onClick={() => setSelected(r.id)}
                >
                  <Badge kind={runTone[r.status]}>{runStatusLabel[r.status]}</Badge>
                  <span className="text-xs text-slate-400">{formatTime(r.created_at)}</span>
                  <span className="text-xs text-slate-400">Dauer {duration(r)}</span>
                  {r.exit_code !== null && <span className="text-xs text-slate-400">Exitcode {r.exit_code}</span>}
                  {r.ended_at && <span className="text-xs text-slate-500">{r.output_lines} Zeilen</span>}
                  {r.failure_kind && <Badge kind="bad">{failureKindLabel[r.failure_kind]}</Badge>}
                  {r.attempt !== null && (
                    <span className="text-xs text-slate-400">
                      Versuch {r.attempt}/{task.max_run_attempts}
                    </span>
                  )}
                  {r.retry_of && <span className="text-xs text-slate-500">Wiederholung von {r.retry_of.slice(0, 8)}</span>}
                </button>
              </li>
            ))}
          </ul>
          {shown && (
            <div className="space-y-2">
              <p className="font-mono text-xs break-all text-slate-400">
                {shown.working_directory} $ {shown.command.join(" ")}
              </p>
              {agent && (
                <p className="text-xs text-slate-400">
                  Agent {agent.name}
                  {agent.model ? ` · aktuelles Modell des Agenten: ${agent.model}` : ""}
                </p>
              )}
              {shown.error && <p className="text-sm text-rose-300">{shown.error}</p>}
              {shown.retry_skipped_reason && (
                <p className="text-sm text-amber-300">Wiederholung nicht gestartet: {shown.retry_skipped_reason}</p>
              )}
              <RunOutput run={shown} />
            </div>
          )}
        </>
      )}
      <p className="text-xs text-slate-500">
        Ein erfolgreicher Lauf (Exitcode 0) setzt die Aufgabe auf „In Prüfung“ – abgeschlossen wird sie erst über das
        Qualitätsgate. Tool-Aufrufe zeigt erst ein Adapter mit strukturiertem Ereignisstrom (z. B. Claude Code).
      </p>
    </div>
  );
}
