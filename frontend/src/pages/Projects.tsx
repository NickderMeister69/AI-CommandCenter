import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import type { CheckDefinition, CheckKind, Project, ProjectStatus } from "../api/types";
import { Badge, buttonCls, Card, Empty, ErrorBox, Field, ghostButtonCls, inputCls, PageHeader } from "../components/ui";
import { joinCommand, projectStatusLabel, splitCommand } from "../labels";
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
  const [repoUrl, setRepoUrl] = useState(project?.repo_url ?? "");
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
      const fields = { path, description, check_commands, use_worktrees: isolate, repo_url: repoUrl.trim() || null };
      if (project) await api.updateProject(project.id, fields);
      else await api.createProject({ name, ...fields });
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
      <Field label="Repository-Adresse (optional, ohne Zugangsdaten)">
        <input className={`${inputCls} font-mono`} value={repoUrl} onChange={(e) => setRepoUrl(e.target.value)}
          placeholder="https://github.com/…/repo.git" />
      </Field>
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

function PathsEditor({ project, onChange }: { project: Project; onChange: () => void }) {
  const [path, setPath] = useState("");
  const [error, setError] = useState<unknown>(null);
  const run = async (action: () => Promise<unknown>) => {
    setError(null);
    try {
      await action();
      onChange();
    } catch (err) {
      setError(err);
    }
  };
  const extra = (project.paths ?? []).filter((p) => !p.is_primary);
  return (
    <div className="space-y-1">
      {extra.map((p) => (
        <div key={p.id} className="flex items-center gap-2">
          <span className="font-mono text-xs text-slate-400">{p.path}</span>
          <button type="button" className={ghostButtonCls} onClick={() => run(() => api.removeProjectPath(project.id, p.id))}>
            Entfernen
          </button>
        </div>
      ))}
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); void run(async () => { await api.addProjectPath(project.id, path); setPath(""); }); }}>
        <input className={`${inputCls} font-mono`} value={path} onChange={(e) => setPath(e.target.value)} required
          aria-label="Weiterer Ordner" placeholder="Weiterer Ordner (absoluter Pfad)" />
        <button className={ghostButtonCls}>+ Ordner</button>
      </form>
      <ErrorBox error={error} />
    </div>
  );
}

export function Projects() {
  const projects = useLiveQuery(api.projects);
  const [editing, setEditing] = useState<string | null>(null);
  const [filter, setFilter] = useState<ProjectStatus | "all">("active");
  const [error, setError] = useState<unknown>(null);
  const shown = (projects.data ?? []).filter((p) => filter === "all" || (p.status ?? "active") === filter);
  const toggleArchive = async (p: Project) => {
    setError(null);
    try {
      if (p.status === "archived") await api.reactivateProject(p.id);
      else await api.archiveProject(p.id);
      projects.reload();
    } catch (err) {
      setError(err);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader title="Projekte" />
      <ErrorBox error={projects.error} />
      <ErrorBox error={error} />
      <Card title="Projekte">
        <label className="mb-2 flex items-center gap-2 text-sm text-slate-400">
          Anzeigen
          <select className={inputCls} value={filter} aria-label="Projektstatus"
            onChange={(e) => setFilter(e.target.value as ProjectStatus | "all")}>
            <option value="active">{projectStatusLabel.active}</option>
            <option value="archived">{projectStatusLabel.archived}</option>
            <option value="all">Alle</option>
          </select>
        </label>
        {projects.data?.length === 0 && <Empty>Noch keine Projekte. Ein Projekt legt fest, wo Agenten arbeiten und welche Prüfungen laufen.</Empty>}
        <ul className="divide-y divide-slate-800">
          {projects.data && projects.data.length > 0 && shown.length === 0 && <Empty>Keine Projekte mit diesem Status.</Empty>}
          {shown.map((p) => (
            <li key={p.id} className="space-y-2 py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="font-medium">
                    {p.name} {p.status === "archived" && <Badge>{projectStatusLabel.archived}</Badge>}
                  </p>
                  <p className="font-mono text-xs text-slate-400">{p.path}</p>
                  {p.repo_url && <p className="font-mono text-xs text-slate-500">{p.repo_url}</p>}
                </div>
                <div className="flex gap-2">
                  {!(p.benchmark && p.status === "archived") && (
                    <button className={ghostButtonCls} onClick={() => void toggleArchive(p)}>
                      {p.status === "archived" ? "Reaktivieren" : "Archivieren"}
                    </button>
                  )}
                  <button className={ghostButtonCls} onClick={() => setEditing(editing === p.id ? null : p.id)}>
                    {editing === p.id ? "Schließen" : "Bearbeiten"}
                  </button>
                </div>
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
                <div className="space-y-3 rounded border border-slate-800 p-3">
                  <fieldset>
                    <legend className="mb-1 text-sm text-slate-400">Weitere Ordner des Projekts</legend>
                    <PathsEditor project={p} onChange={projects.reload} />
                  </fieldset>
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
