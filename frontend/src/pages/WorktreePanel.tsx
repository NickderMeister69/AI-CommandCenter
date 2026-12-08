import { useState } from "react";
import { api } from "../api/client";
import type { Approval, ApprovalAction, TaskDetail } from "../api/types";
import { Badge, buttonCls, Empty, ErrorBox, ghostButtonCls, inputCls } from "../components/ui";
import { formatTime } from "../labels";
import { useLiveQuery } from "../live";

const actionLabel: Record<ApprovalAction, string> = {
  "worktree.merge": "Änderungen ins Projekt übernehmen",
  "worktree.discard": "Arbeitsbereich verwerfen",
};
const approvalTone = { pending: "warn", approved: "ok", rejected: "neutral", failed: "bad" } as const;
const approvalText = { pending: "wartet auf dich", approved: "freigegeben", rejected: "abgelehnt", failed: "fehlgeschlagen" };
const requester = { user: "dir", orchestrator: "Claude Code", agent: "einem Agenten", system: "dem System" };

function ApprovalItem({ a, onDone }: { a: Approval; onDone: () => void }) {
  const [note, setNote] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const decide = async (approve: boolean) => {
    setBusy(true);
    setError(null);
    try {
      await api.decideApproval(a.id, approve, note.trim() || null);
      onDone();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className="space-y-2 py-2 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Badge kind={approvalTone[a.status]}>{approvalText[a.status]}</Badge>
        <span className="font-medium text-slate-100">{actionLabel[a.action]}</span>
        <span className="text-xs text-slate-500">
          angefragt von {requester[a.requested_by_kind]} · {formatTime(a.created_at)}
        </span>
      </div>
      <p className="text-slate-400">Grund: {a.reason}</p>
      {a.result && <p className={a.status === "failed" ? "text-rose-200" : "text-slate-300"}>{a.result}</p>}
      {a.status === "pending" && (
        <div className="flex flex-wrap items-center gap-2">
          <input
            className={`${inputCls} max-w-xs py-1`}
            aria-label="Notiz zur Entscheidung"
            placeholder="Notiz (optional)"
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <button className={buttonCls} disabled={busy} onClick={() => void decide(true)}>
            Freigeben
          </button>
          <button className={ghostButtonCls} disabled={busy} onClick={() => void decide(false)}>
            Ablehnen
          </button>
        </div>
      )}
      <ErrorBox error={error} />
    </li>
  );
}

/** Git-Arbeitsbereich der Aufgabe: Änderungen ansehen, Übernehmen/Verwerfen nur mit Freigabe. */
export function WorktreePanel({ task }: { task: TaskDetail }) {
  const wt = useLiveQuery(() => api.worktree(task.id), [task.id]);
  const approvals = useLiveQuery(() => api.approvals({ task_id: task.id }), [task.id]);
  const [diff, setDiff] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [reason, setReason] = useState("");

  const w = wt.data;
  const list = approvals.data ?? [];
  const pending = list.filter((a) => a.status === "pending");
  const reload = () => {
    wt.reload();
    approvals.reload();
  };
  const ask = async (action: ApprovalAction) => {
    setError(null);
    try {
      await api.requestApproval(task.id, action, reason.trim() || actionLabel[action]);
      setReason("");
      approvals.reload();
    } catch (e) {
      setError(e);
    }
  };
  const showDiff = async () => {
    setError(null);
    try {
      setDiff(diff === null ? (await api.worktreeDiff(task.id)).text || "– keine Änderungen –" : null);
    } catch (e) {
      setError(e);
    }
  };

  if (!w) {
    return (
      <Empty>
        Kein eigener Arbeitsbereich. Den gibt es, sobald ein Agent mit Schreibrechten in einem Git-Projekt läuft. Lesende
        Agenten arbeiten direkt im Projektordner.
      </Empty>
    );
  }

  return (
    <div className="space-y-3 text-sm">
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
        <dt className="text-slate-500">Branch</dt>
        <dd className="font-mono text-xs break-all text-slate-100">
          {w.branch}
          {w.target_branch && <span className="text-slate-500"> → {w.target_branch}</span>}
        </dd>
        <dt className="text-slate-500">Ordner</dt>
        <dd className="font-mono text-xs break-all text-slate-300">{w.workdir}</dd>
        <dt className="text-slate-500">Zustand</dt>
        <dd>
          <Badge kind={w.status === "active" ? "info" : w.status === "merged" ? "ok" : "neutral"}>
            {w.status === "active" ? "aktiv" : w.status === "merged" ? "übernommen" : "verworfen"}
          </Badge>
        </dd>
      </dl>
      {w.problem && <p className="text-rose-200">{w.problem}</p>}
      {w.status === "active" && (
        <>
          {w.uncommitted.length === 0 && w.commits.length === 0 ? (
            <p className="text-slate-400">Noch keine Änderungen.</p>
          ) : (
            <ul aria-label="Geänderte Dateien" className="max-h-40 overflow-auto font-mono text-xs">
              {w.uncommitted.map((c) => (
                <li key={c.path}>
                  <span className={c.state === "neu" ? "text-emerald-300" : c.state === "gelöscht" ? "text-rose-300" : "text-amber-200"}>
                    {c.state}
                  </span>{" "}
                  {c.path}
                </li>
              ))}
              {w.commits.map((c) => (
                <li key={c} className="text-slate-400">
                  Commit {c}
                </li>
              ))}
            </ul>
          )}
          <button className={ghostButtonCls} onClick={() => void showDiff()}>
            {diff === null ? "Änderungen anzeigen" : "Änderungen ausblenden"}
          </button>
          {diff !== null && (
            <pre aria-label="Änderungen (Diff)" className="max-h-96 overflow-auto rounded-md border border-slate-800 bg-slate-950 p-3 font-mono text-xs whitespace-pre-wrap text-slate-200">
              {diff}
            </pre>
          )}
          {pending.length === 0 && (
            <div className="flex flex-wrap items-center gap-2 border-t border-slate-800 pt-3">
              <input
                className={`${inputCls} max-w-sm py-1`}
                aria-label="Begründung"
                placeholder="Begründung (optional)"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
              <button
                className={ghostButtonCls}
                disabled={task.status !== "succeeded"}
                title={task.status !== "succeeded" ? "Erst nach erfolgreichem Abschluss der Aufgabe" : undefined}
                onClick={() => void ask("worktree.merge")}
              >
                Übernehmen anfragen
              </button>
              <button className={ghostButtonCls} onClick={() => void ask("worktree.discard")}>
                Verwerfen anfragen
              </button>
            </div>
          )}
        </>
      )}
      <ErrorBox error={error ?? wt.error ?? approvals.error} />
      {list.length > 0 && (
        <div className="border-t border-slate-800 pt-2">
          <p className="text-xs text-slate-500">Freigaben</p>
          <ul className="divide-y divide-slate-800">
            {list.map((a) => (
              <ApprovalItem key={a.id} a={a} onDone={reload} />
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
