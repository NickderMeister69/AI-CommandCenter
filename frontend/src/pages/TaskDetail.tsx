import { useState, type FormEvent, type ReactNode } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client";
import type {
  AssignmentRole,
  CheckKind,
  CheckStatus,
  MessageType,
  RecipientKind,
  TaskComplexity,
  TaskDetail as T,
} from "../api/types";
import {
  Badge,
  buttonCls,
  Card,
  CheckStatusBadge,
  Empty,
  ErrorBox,
  ghostButtonCls,
  inputCls,
  TaskStatusBadge,
} from "../components/ui";
import {
  categoryLabel,
  complexityLabel,
  formatTime,
  messageTypeLabel,
  nextStatuses,
  priorityLabel,
  reasonRequired,
  riskLabel,
  taskStatusLabel,
} from "../labels";
import { useLiveQuery } from "../live";
import { EventList } from "./Monitor";
import { RunsPanel } from "./RunsPanel";
import { WorktreePanel } from "./WorktreePanel";

/** Führt eine Aktion aus und zeigt deren Fehler an. */
function useAction() {
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
      return true;
    } catch (e) {
      setError(e);
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { error, busy, run };
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex gap-3 py-1 text-sm">
      <dt className="w-40 shrink-0 text-slate-400">{label}</dt>
      <dd className="min-w-0">{children}</dd>
    </div>
  );
}

/** Komplexität anzeigen und nur per Klick speichern; nicht eingestuft (null) wird als komplex gezeigt (ADR 0031). */
function ComplexityEditor({ task }: { task: T }) {
  const [value, setValue] = useState<TaskComplexity | "">(task.complexity ?? "");
  const a = useAction();
  const done = ["succeeded", "failed", "cancelled"].includes(task.status);
  return (
    <div className="space-y-1">
      <div>
        {task.complexity ? (
          complexityLabel[task.complexity]
        ) : (
          <>
            komplex <span className="text-amber-300">(nicht eingestuft – gilt bei Freigaben als komplex)</span>
          </>
        )}
      </div>
      {!done && (
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Komplexität"
            className={inputCls}
            value={value}
            onChange={(e) => setValue(e.target.value as TaskComplexity | "")}
          >
            <option value="">nicht eingestuft</option>
            {Object.entries(complexityLabel).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
          <button
            className={ghostButtonCls}
            disabled={a.busy || value === (task.complexity ?? "")}
            onClick={() => a.run(() => api.updateTask(task.id, { complexity: value || null, expected_version: task.version }))}
          >
            Komplexität speichern
          </button>
        </div>
      )}
      <ErrorBox error={a.error} />
    </div>
  );
}

function StatusActions({ task }: { task: T }) {
  const [reason, setReason] = useState("");
  const a = useAction();
  const options = nextStatuses[task.status];
  if (options.length === 0) return <Empty>Endstatus – keine weiteren Statuswechsel.</Empty>;
  return (
    <div className="space-y-2">
      <input
        className={inputCls}
        placeholder="Begründung (Pflicht bei blockiert, fehlgeschlagen, abgebrochen)"
        value={reason}
        onChange={(e) => setReason(e.target.value)}
      />
      <div className="flex flex-wrap gap-2">
        {options.map((s) => (
          <button
            key={s}
            className={s === "succeeded" ? buttonCls : ghostButtonCls}
            disabled={a.busy || (reasonRequired.has(s) && !reason.trim())}
            onClick={async () => {
              if (await a.run(() => api.transition(task.id, s, task.version, reason))) setReason("");
            }}
          >
            → {taskStatusLabel[s]}
          </button>
        ))}
      </div>
      <ErrorBox error={a.error} />
    </div>
  );
}

function AssignForm({ task }: { task: T }) {
  const agents = useLiveQuery(api.agents);
  const [agentId, setAgentId] = useState("");
  const [role, setRole] = useState<AssignmentRole>("responsible");
  const [reason, setReason] = useState("");
  const a = useAction();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (await a.run(() => api.assign(task.id, agentId, role, reason))) setReason("");
  };
  const enabled = (agents.data ?? []).filter((x) => x.enabled);
  return (
    <form onSubmit={submit} className="space-y-2">
      <div className="grid gap-2 md:grid-cols-2">
        <select className={inputCls} value={agentId} onChange={(e) => setAgentId(e.target.value)} required aria-label="Agent">
          <option value="">Agent wählen …</option>
          {enabled.map((x) => (
            <option key={x.id} value={x.id}>
              {x.name}
              {x.adapter_implemented ? "" : " (ohne Adapter)"}
            </option>
          ))}
        </select>
        <select className={inputCls} value={role} onChange={(e) => setRole(e.target.value as AssignmentRole)} aria-label="Rolle">
          <option value="responsible">verantwortlich</option>
          <option value="contributor">mitwirkend</option>
          <option value="reviewer">prüfend</option>
        </select>
      </div>
      <input
        className={inputCls}
        placeholder="Warum dieser Agent? (Pflicht, wird dauerhaft gespeichert)"
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        required
        minLength={3}
      />
      <ErrorBox error={a.error} />
      <button className={buttonCls} disabled={a.busy}>
        Zuweisen
      </button>
    </form>
  );
}

function ResultForm({ task }: { task: T }) {
  const [text, setText] = useState(task.result ?? "");
  const a = useAction();
  const editable = ["in_progress", "in_review", "blocked"].includes(task.status);
  return (
    <div className="space-y-2">
      {task.result ? (
        <pre className="max-h-80 overflow-auto rounded bg-slate-950 p-3 text-sm whitespace-pre-wrap">{task.result}</pre>
      ) : (
        <Empty>Noch kein Ergebnis dokumentiert.</Empty>
      )}
      {editable && (
        <>
          <textarea className={inputCls} rows={4} value={text} onChange={(e) => setText(e.target.value)} />
          <ErrorBox error={a.error} />
          <button
            className={ghostButtonCls}
            disabled={a.busy || !text.trim()}
            onClick={() => a.run(() => api.submitResult(task.id, text, task.version))}
          >
            Ergebnis speichern
          </button>
        </>
      )}
    </div>
  );
}

function Checks({ task }: { task: T }) {
  const gate = useLiveQuery(() => api.gate(task.id), [task.id]);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<CheckKind>("test");
  const [required, setRequired] = useState(true);
  const a = useAction();
  const done = ["succeeded", "cancelled", "failed"].includes(task.status);
  const running = task.checks.some((c) => c.status === "pending" && c.reported_by_kind === "system");

  return (
    <div className="space-y-3">
      {gate.data && (
        <div
          className={`rounded border p-3 text-sm ${gate.data.passed ? "border-emerald-800 bg-emerald-950/40" : "border-amber-800 bg-amber-950/40"}`}
        >
          <p className="font-medium">{gate.data.passed ? "Qualitätsgate bestanden" : "Qualitätsgate nicht bestanden"}</p>
          {gate.data.reasons.length > 0 && (
            <ul className="mt-1 list-disc pl-5 text-slate-300">
              {gate.data.reasons.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      {!done && task.project_id && (
        <div className="flex items-center gap-2">
          <button className={buttonCls} disabled={a.busy || running} onClick={() => a.run(() => api.runChecks(task.id))}>
            {running ? "Prüfungen laufen …" : "Projektprüfungen ausführen"}
          </button>
          <span className="text-xs text-slate-500">führt die Prüfbefehle des Projekts im Projektordner aus</span>
        </div>
      )}
      {task.checks.length === 0 ? (
        <Empty>Keine Prüfungen angelegt.</Empty>
      ) : (
        <ul className="divide-y divide-slate-800">
          {task.checks.map((c) => (
            <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
              <span>
                {c.name} <span className="text-slate-500">· {c.kind}</span> {c.required ? <Badge>Pflicht</Badge> : <Badge>optional</Badge>}
                {c.reported_by_kind && (
                  <span className="ml-2 text-xs text-slate-500">
                    gemeldet von: {c.reported_by_kind === "system" ? "System (ausgeführt)" : c.reported_by_kind}
                  </span>
                )}
                {c.details && c.reported_by_kind === "system" && (
                  <details className="mt-1">
                    <summary className="cursor-pointer text-xs text-slate-400">Ausgabe</summary>
                    <pre className="mt-1 max-h-60 overflow-auto rounded-md border border-slate-800 bg-slate-950 p-2 font-mono text-xs whitespace-pre-wrap">
                      {c.details}
                    </pre>
                  </details>
                )}
              </span>
              <span className="flex items-center gap-2">
                <CheckStatusBadge status={c.status} />
                {!done &&
                  c.reported_by_kind !== "system" &&
                  (["passed", "failed"] as CheckStatus[]).map((s) => (
                    <button key={s} className={ghostButtonCls} disabled={a.busy} onClick={() => a.run(() => api.reportCheck(c.id, s))}>
                      {s === "passed" ? "bestanden" : "fehlgeschlagen"}
                    </button>
                  ))}
              </span>
            </li>
          ))}
        </ul>
      )}
      {!done && (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={async (e) => {
            e.preventDefault();
            if (await a.run(() => api.addCheck(task.id, name, kind, required))) setName("");
          }}
        >
          <input className={`${inputCls} w-48`} placeholder="Name, z. B. pytest" value={name} onChange={(e) => setName(e.target.value)} required />
          <select className={`${inputCls} w-36`} value={kind} onChange={(e) => setKind(e.target.value as CheckKind)} aria-label="Art der Prüfung">
            {["test", "build", "lint", "typecheck", "validation", "security", "review"].map((k) => (
              <option key={k}>{k}</option>
            ))}
          </select>
          <label className="flex items-center gap-1 text-sm">
            <input type="checkbox" checked={required} onChange={(e) => setRequired(e.target.checked)} /> Pflicht
          </label>
          <button className={ghostButtonCls} disabled={a.busy}>
            Prüfung hinzufügen
          </button>
        </form>
      )}
      <p className="text-xs text-slate-500">
        Vom System ausgeführte Prüfungen lassen sich nicht manuell überschreiben. Manuell angelegte Prüfungen werden als
        „gemeldet von: user“ gekennzeichnet.
      </p>
      <ErrorBox error={a.error} />
    </div>
  );
}

function Messages({ task }: { task: T }) {
  const msgs = useLiveQuery(() => api.messages(task.id), [task.id]);
  const agents = useLiveQuery(api.agents);
  const [recipient, setRecipient] = useState<string>("team");
  const [type, setType] = useState<MessageType>("instruction");
  const [content, setContent] = useState("");
  const a = useAction();
  const assigned = task.assignments.filter((x) => !x.ended_at);
  const name = (id: string | null) => (id ? (agents.data?.find((x) => x.id === id)?.name ?? id) : "");

  const send = async (e: FormEvent) => {
    e.preventDefault();
    const isAgent = !["team", "orchestrator"].includes(recipient);
    const body = {
      recipient_kind: (isAgent ? "agent" : recipient) as RecipientKind,
      recipient_agent_id: isAgent ? recipient : null,
      message_type: type,
      content,
    };
    if (await a.run(() => api.postMessage(task.id, body))) setContent("");
  };

  return (
    <div className="space-y-3">
      {msgs.data?.length === 0 && <Empty>Noch keine Nachrichten zu dieser Aufgabe.</Empty>}
      <ul className="space-y-2">
        {(msgs.data ?? []).map((m) => (
          <li key={m.id} className="rounded border border-slate-800 p-2 text-sm">
            <div className="mb-1 flex flex-wrap items-center gap-2 text-xs text-slate-400">
              <span>{formatTime(m.created_at)}</span>
              <span>
                {m.sender_kind === "agent" ? name(m.sender_agent_id) : m.sender_kind} →{" "}
                {m.recipient_kind === "agent" ? name(m.recipient_agent_id) : m.recipient_kind}
              </span>
              <Badge>{messageTypeLabel[m.message_type]}</Badge>
              <Badge kind={m.status === "delivered" || m.status === "read" ? "ok" : "neutral"}
                title={m.status === "stored" ? "Gespeichert, aber keinem Agenten zugestellt (kein Adapter)" : undefined}>
                {m.status === "stored" ? "gespeichert, nicht zugestellt" : m.status}
              </Badge>
            </div>
            <p className="whitespace-pre-wrap">{m.content}</p>
          </li>
        ))}
      </ul>
      <form onSubmit={send} className="space-y-2">
        <div className="grid gap-2 md:grid-cols-2">
          <select className={inputCls} value={recipient} onChange={(e) => setRecipient(e.target.value)} aria-label="Empfänger">
            <option value="team">ganzes Team</option>
            <option value="orchestrator">Orchestrator</option>
            {assigned.map((x) => (
              <option key={x.id} value={x.agent_id}>
                {name(x.agent_id)}
              </option>
            ))}
          </select>
          <select className={inputCls} value={type} onChange={(e) => setType(e.target.value as MessageType)} aria-label="Nachrichtentyp">
            {Object.entries(messageTypeLabel).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        </div>
        <textarea className={inputCls} rows={3} value={content} onChange={(e) => setContent(e.target.value)} required />
        <ErrorBox error={a.error} />
        <button className={buttonCls} disabled={a.busy}>
          Nachricht senden (als Benutzer)
        </button>
      </form>
    </div>
  );
}

export function TaskDetail() {
  const { id = "" } = useParams();
  const task = useLiveQuery(() => api.task(id), [id]);
  const agents = useLiveQuery(api.agents);
  const events = useLiveQuery(() => api.events({ task_id: id, limit: 200 }), [id]);
  const projects = useLiveQuery(api.projects);
  const name = (aid: string | null) => (aid ? (agents.data?.find((x) => x.id === aid)?.name ?? aid) : "–");

  if (task.error) return <ErrorBox error={task.error} />;
  const t = task.data;
  if (!t) return <p className="text-slate-400">Lade …</p>;

  return (
    <div className="space-y-6">
      <div>
        <Link to="/tasks" className="text-sm text-sky-400 hover:underline">
          ← Aufgaben
        </Link>
        <h1 className="mt-1 flex flex-wrap items-center gap-3 text-2xl text-slate-50">
          {t.title} <TaskStatusBadge status={t.status} />
        </h1>
        {t.status_reason && <p className="text-sm text-slate-400">{t.status_reason}</p>}
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card title="Überblick">
          <dl>
            <Row label="Kategorie">{categoryLabel[t.category]}</Row>
            <Row label="Risiko / Priorität">
              {riskLabel[t.risk_level]} / {priorityLabel[t.priority]}
            </Row>
            <Row label="Komplexität">
              <ComplexityEditor key={`${t.id}:${t.version}`} task={t} />
            </Row>
            <Row label="Verantwortlich">{name(t.responsible_agent_id)}</Row>
            <Row label="Projekt">
              {t.project_id ? (projects.data?.find((p) => p.id === t.project_id)?.name ?? t.project_id) : "–"}
            </Row>
            <Row label="Erstellt von">{t.created_by_kind}</Row>
            <Row label="Erstellt / gestartet">
              {formatTime(t.created_at)} / {formatTime(t.started_at)}
            </Row>
            <Row label="Abgeschlossen">{formatTime(t.completed_at)}</Row>
            <Row label="Fortschritt">{t.progress === null ? "unbekannt (kein Agent meldet Fortschritt)" : `${t.progress} %`}</Row>
            <Row label="Abhängigkeiten">
              {t.depends_on.length === 0
                ? "keine"
                : t.depends_on.map((d) => (
                    <Link key={d} to={`/tasks/${d}`} className="mr-2 text-sky-400 underline">
                      {d.slice(0, 8)}
                    </Link>
                  ))}
            </Row>
            <Row label="Version">{t.version}</Row>
          </dl>
          {t.description && <p className="mt-3 text-sm whitespace-pre-wrap text-slate-300">{t.description}</p>}
        </Card>

        <Card title="Status ändern">
          <StatusActions task={t} />
        </Card>

        <Card title="Zuweisungen (wer, von wem, warum)">
          {t.assignments.length === 0 ? (
            <Empty>Noch niemand zugewiesen.</Empty>
          ) : (
            <ul className="mb-3 divide-y divide-slate-800">
              {t.assignments.map((x) => (
                <li key={x.id} className="py-2 text-sm">
                  <span className="font-medium">{name(x.agent_id)}</span> · {x.role} · zugewiesen von {x.assigned_by_kind} am{" "}
                  {formatTime(x.created_at)}
                  {x.ended_at && <span className="text-slate-500"> · beendet {formatTime(x.ended_at)}</span>}
                  <div className="text-slate-400">Grund: {x.reason}</div>
                </li>
              ))}
            </ul>
          )}
          {!["succeeded", "failed", "cancelled"].includes(t.status) && <AssignForm task={t} />}
        </Card>

        <Card title="Läufe (Agentenprozesse)">
          <RunsPanel task={t} agent={agents.data?.find((x) => x.id === t.responsible_agent_id)} />
        </Card>

        <Card title="Arbeitsbereich und Freigaben (Git)">
          <WorktreePanel task={t} />
        </Card>

        <Card title="Ergebnis">
          <ResultForm key={t.version} task={t} />
        </Card>

        <Card title="Qualitätsprüfungen">
          <Checks task={t} />
        </Card>

        <Card title="Kommunikation">
          <Messages task={t} />
        </Card>
      </div>

      <Card title="Verlauf dieser Aufgabe">
        <EventList events={(events.data ?? []).slice().reverse()} />
      </Card>
    </div>
  );
}
