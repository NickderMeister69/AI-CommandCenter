import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { RiskLevel, TaskCategory, TaskComplexity, TaskPriority, TaskStatus } from "../api/types";
import { buttonCls, Card, Empty, ErrorBox, Field, inputCls, TaskStatusBadge, PageHeader } from "../components/ui";
import { categoryLabel, complexityLabel, formatTime, priorityLabel, riskLabel, taskStatusLabel } from "../labels";
import { useLiveQuery } from "../live";

function CreateTask() {
  const navigate = useNavigate();
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [category, setCategory] = useState<TaskCategory>("other");
  const [risk, setRisk] = useState<RiskLevel>("medium");
  const [complexity, setComplexity] = useState<TaskComplexity | "">("");
  const [priority, setPriority] = useState<TaskPriority>("normal");
  const [projectId, setProjectId] = useState("");
  const projects = useLiveQuery(api.projects);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const t = await api.createTask({
        title,
        description,
        category,
        risk_level: risk,
        complexity: complexity || null,
        priority,
        project_id: projectId || null,
      });
      navigate(`/tasks/${t.id}`);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-3">
      <Field label="Titel">
        <input className={inputCls} value={title} onChange={(e) => setTitle(e.target.value)} required maxLength={300} />
      </Field>
      <Field label="Beschreibung">
        <textarea className={inputCls} rows={4} value={description} onChange={(e) => setDescription(e.target.value)} />
      </Field>
      <div className="grid gap-3 md:grid-cols-5">
        <Field label="Projekt (Arbeitsordner)">
          <select className={inputCls} value={projectId} onChange={(e) => setProjectId(e.target.value)}>
            <option value="">– kein Projekt –</option>
            {(projects.data ?? []).filter((p) => p.status !== "archived").map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Kategorie">
          <select className={inputCls} value={category} onChange={(e) => setCategory(e.target.value as TaskCategory)}>
            {Object.entries(categoryLabel).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Risiko (bestimmt die Prüfintensität)">
          <select className={inputCls} value={risk} onChange={(e) => setRisk(e.target.value as RiskLevel)}>
            {Object.entries(riskLabel).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Komplexität (bestimmt die nötige Agentenstufe)">
          <select
            className={inputCls}
            value={complexity}
            onChange={(e) => setComplexity(e.target.value as TaskComplexity | "")}
          >
            <option value="">nicht eingestuft (gilt als komplex)</option>
            {Object.entries(complexityLabel).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Priorität">
          <select className={inputCls} value={priority} onChange={(e) => setPriority(e.target.value as TaskPriority)}>
            {Object.entries(priorityLabel).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <ErrorBox error={error} />
      <button className={buttonCls} disabled={busy}>
        Aufgabe anlegen
      </button>
    </form>
  );
}

export function Tasks() {
  const [status, setStatus] = useState<TaskStatus | "">("");
  const tasks = useLiveQuery(() => api.tasks(status || undefined), [status]);
  const agents = useLiveQuery(api.agents);
  const agentName = (id: string | null) => (id ? (agents.data?.find((a) => a.id === id)?.name ?? id) : "–");

  return (
    <div className="space-y-6">
      <PageHeader title="Aufgaben" />
      <ErrorBox error={tasks.error} />
      <Card
        title="Aufgaben"
        actions={
          <select
            aria-label="Nach Status filtern"
            className={`${inputCls} w-52`}
            value={status}
            onChange={(e) => setStatus(e.target.value as TaskStatus | "")}
          >
            <option value="">alle Status</option>
            {Object.entries(taskStatusLabel).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        }
      >
        {tasks.data?.length === 0 && <Empty>Keine Aufgaben.</Empty>}
        {tasks.data && tasks.data.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-slate-400">
                <tr>
                  <th className="py-2 pr-3">Titel</th>
                  <th className="pr-3">Kategorie</th>
                  <th className="pr-3">Risiko</th>
                  <th className="pr-3">Verantwortlich</th>
                  <th className="pr-3">Status</th>
                  <th className="pr-3">Fortschritt</th>
                  <th>Aktualisiert</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {tasks.data.map((t) => (
                  <tr key={t.id}>
                    <td className="py-2 pr-3">
                      <Link className="hover:underline" to={`/tasks/${t.id}`}>
                        {t.title}
                      </Link>
                    </td>
                    <td className="pr-3">{categoryLabel[t.category]}</td>
                    <td className="pr-3">{riskLabel[t.risk_level]}</td>
                    <td className="pr-3">{agentName(t.responsible_agent_id)}</td>
                    <td className="pr-3">
                      <TaskStatusBadge status={t.status} />
                    </td>
                    <td className="pr-3 text-slate-400">{t.progress === null ? "unbekannt" : `${t.progress} %`}</td>
                    <td className="text-xs text-slate-400">{formatTime(t.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <Card title="Neue Aufgabe">
        <CreateTask />
      </Card>
    </div>
  );
}
