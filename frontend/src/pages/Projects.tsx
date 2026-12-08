import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import type { CheckDefinition, CheckKind, Project } from "../api/types";
import { Badge, buttonCls, Card, Empty, ErrorBox, Field, ghostButtonCls, inputCls, PageHeader } from "../components/ui";
import { joinCommand, splitCommand } from "../labels";
import { useLiveQuery } from "../live";

const KINDS: CheckKind[] = ["test", "build", "lint", "typecheck", "validation", "security", "review"];

interface CheckRow {
  name: string;
  kind: CheckKind;
  command: string;
  required: boolean;
  timeout_seconds: number;
}

const emptyRow = (): CheckRow => ({ name: "", kind: "test", command: "", required: true, timeout_seconds: 900 });

function toDefinitions(rows: CheckRow[]): CheckDefinition[] {
  return rows
    .filter((r) => r.name.trim() || r.command.trim())
    .map((r) => {
      const command = splitCommand(r.command);
      if (!r.name.trim()) throw new Error("Jede Prüfung braucht einen Namen.");
      if (command.length === 0) throw new Error(`Prüfung „${r.name}“ hat keinen Befehl.`);
      return { name: r.name.trim(), kind: r.kind, command, required: r.required, timeout_seconds: r.timeout_seconds };
    });
}

function ChecksEditor({ rows, onChange }: { rows: CheckRow[]; onChange: (rows: CheckRow[]) => void }) {
  const set = (i: number, patch: Partial<CheckRow>) => onChange(rows.map((r, j) => (i === j ? { ...r, ...patch } : r)));
  return (
    <div className="space-y-2">
      {rows.map((r, i) => (
        <div key={i} className="grid gap-2 md:grid-cols-[10rem_8rem_1fr_auto_auto]">
          <input className={inputCls} placeholder="Name, z. B. pytest" value={r.name} aria-label="Name der Prüfung"
            onChange={(e) => set(i, { name: e.target.value })} />
          <select className={inputCls} value={r.kind} aria-label="Art der Prüfung"
            onChange={(e) => set(i, { kind: e.target.value as CheckKind })}>
            {KINDS.map((k) => <option key={k}>{k}</option>)}
          </select>
          <input className={`${inputCls} font-mono`} placeholder="Befehl, z. B. uv run pytest" value={r.command}
            aria-label="Befehl" onChange={(e) => set(i, { command: e.target.value })} />
          <label className="flex items-center gap-1 text-sm">
            <input type="checkbox" checked={r.required} onChange={(e) => set(i, { required: e.target.checked })} /> Pflicht
          </label>
          <button type="button" className={ghostButtonCls} onClick={() => onChange(rows.filter((_, j) => j !== i))}>
            Entfernen
          </button>
        </div>
      ))}
      <button type="button" className={ghostButtonCls} onClick={() => onChange([...rows, emptyRow()])}>
        + Prüfung
      </button>
      <p className="text-xs text-slate-500">
        Befehle werden ohne Shell im Projektordner ausgeführt (kein <code>&amp;&amp;</code>, keine Umleitungen). Exitcode 0 =
        bestanden. Keine Zugangsdaten in Befehle schreiben – sie werden abgelehnt.
      </p>
    </div>
  );
}

function ProjectForm({ project, onDone }: { project?: Project; onDone: () => void }) {
  const [name, setName] = useState(project?.name ?? "");
  const [path, setPath] = useState(project?.path ?? "");
  const [description, setDescription] = useState(project?.description ?? "");
  const [isolate, setIsolate] = useState(project?.use_worktrees ?? true);
  const [rows, setRows] = useState<CheckRow[]>(
    project?.check_commands.map((c) => ({ ...c, command: joinCommand(c.command) })) ?? [emptyRow()],
  );
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const check_commands = toDefinitions(rows);
      if (project) await api.updateProject(project.id, { path, description, check_commands, use_worktrees: isolate });
      else await api.createProject({ name, path, description, check_commands, use_worktrees: isolate });
      onDone();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-3">
      <div className="grid gap-3 md:grid-cols-2">
        <Field label="Name">
          <input className={inputCls} value={name} onChange={(e) => setName(e.target.value)} required disabled={!!project} />
        </Field>
        <Field label="Arbeitsordner (absoluter Pfad auf diesem Rechner)">
          <input className={`${inputCls} font-mono`} value={path} onChange={(e) => setPath(e.target.value)} required
            placeholder="C:\Users\…\Projekte\demo" />
        </Field>
      </div>
      <Field label="Beschreibung">
        <textarea className={inputCls} rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
      </Field>
      <label className="flex items-start gap-2 text-sm text-slate-300">
        <input type="checkbox" className="mt-1" checked={isolate} onChange={(e) => setIsolate(e.target.checked)} />
        <span>
          Schreibende Agenten in einem eigenen Git-Worktree arbeiten lassen (empfohlen)
          <span className="block text-xs text-slate-500">
            Gilt, wenn der Ordner ein Git-Repository ist. Änderungen kommen erst nach deiner Freigabe ins Projekt.
          </span>
        </span>
      </label>
      <fieldset>
        <legend className="mb-1 text-sm text-slate-400">Prüfbefehle (führt das System selbst aus)</legend>
        <ChecksEditor rows={rows} onChange={setRows} />
      </fieldset>
      <ErrorBox error={error} />
      <button className={buttonCls} disabled={busy}>
        {project ? "Speichern" : "Projekt anlegen"}
      </button>
    </form>
  );
}

export function Projects() {
  const projects = useLiveQuery(api.projects);
  const [editing, setEditing] = useState<string | null>(null);

  return (
    <div className="space-y-6">
      <PageHeader title="Projekte" />
      <ErrorBox error={projects.error} />
      <Card title="Projekte">
        {projects.data?.length === 0 && <Empty>Noch keine Projekte. Ein Projekt legt fest, wo Agenten arbeiten und welche Prüfungen laufen.</Empty>}
        <ul className="divide-y divide-slate-800">
          {(projects.data ?? []).map((p) => (
            <li key={p.id} className="space-y-2 py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="font-medium">{p.name}</p>
                  <p className="font-mono text-xs text-slate-400">{p.path}</p>
                </div>
                <button className={ghostButtonCls} onClick={() => setEditing(editing === p.id ? null : p.id)}>
                  {editing === p.id ? "Schließen" : "Bearbeiten"}
                </button>
              </div>
              {p.description && <p className="text-sm text-slate-300">{p.description}</p>}
              <div className="flex flex-wrap gap-2">
                {p.check_commands.length === 0 ? (
                  <span className="text-xs text-slate-500">keine Prüfbefehle</span>
                ) : (
                  p.check_commands.map((c) => (
                    <Badge key={c.name} title={joinCommand(c.command)}>
                      {c.name} · {c.kind}{c.required ? "" : " (optional)"}
                    </Badge>
                  ))
                )}
              </div>
              {editing === p.id && (
                <div className="rounded border border-slate-800 p-3">
                  <ProjectForm project={p} onDone={() => { setEditing(null); projects.reload(); }} />
                </div>
              )}
            </li>
          ))}
        </ul>
        <p className="mt-3 text-xs text-slate-500">
          Git-Anbindung, Branches/Worktrees und Commit-Anzeige folgen in einer späteren Phase.
        </p>
      </Card>
      <Card title="Neues Projekt">
        <ProjectForm onDone={projects.reload} />
      </Card>
    </div>
  );
}
