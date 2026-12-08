import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { AgentProfile, CategoryProfile, ReleaseLevel, TaskCategory } from "../api/types";
import { Badge, buttonCls, Card, Empty, ErrorBox, Field, ghostButtonCls, inputCls, PageHeader, type Tone } from "../components/ui";
import { categoryLabel, formatTime, levelLabel, levelSourceLabel } from "../labels";
import { useLiveQuery } from "../live";

const levelTone: Record<ReleaseLevel, Tone> = { locked: "bad", assisted: "info", review: "ok", autonomous: "ok" };
const categories = Object.keys(categoryLabel) as TaskCategory[];
const pct = (v: number | null) => (v === null ? "–" : `${Math.round(v * 100)} %`);

function Cell({ c }: { c: CategoryProfile }) {
  const title = [
    c.reason,
    c.runs ? `Benchmark ${c.passed}/${c.runs}, 95-%-Intervall ${pct(c.lower)} – ${pct(c.upper)}` : "Noch kein Benchmark",
    c.real_finished ? `Echte Aufgaben: ${c.real_failed} von ${c.real_finished} gescheitert` : null,
    c.finished ? `Korrekturquote: ${c.corrected} von ${c.finished} erst nach abgelehntem Review fertig` : null,
  ]
    .filter(Boolean)
    .join("\n");
  return (
    <td className="py-2 pr-3 align-top" title={title}>
      <Badge kind={levelTone[c.level]}>{levelLabel[c.level]}</Badge>
      <div className="tnum mt-1 text-xs text-slate-500">
        {c.runs ? `${c.passed}/${c.runs} · ab ${pct(c.lower)}` : "kein Lauf"}
        {c.source === "user" && " · manuell"}
      </div>
      {c.finished > 0 && (
        <div className="tnum text-xs text-slate-500">
          Korrektur {c.corrected}/{c.finished}
        </div>
      )}
    </td>
  );
}

function StartForm({ profiles, onDone }: { profiles: AgentProfile[]; onDone: () => void }) {
  const agents = useLiveQuery(() => api.agents(), []);
  const tasks = useLiveQuery(() => api.benchmarkTasks(), []);
  const candidates = (agents.data ?? []).filter((a) => a.enabled && a.adapter_implemented);
  const [agentId, setAgentId] = useState("");
  const [category, setCategory] = useState<TaskCategory | "">("");
  const [repeat, setRepeat] = useState(5);
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const counts = new Map<TaskCategory, number>();
  for (const t of tasks.data ?? []) counts.set(t.category, (counts.get(t.category) ?? 0) + 1);
  const chosen = agentId || candidates[0]?.id || "";

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const r = await api.startBenchmark({ agent_id: chosen, category: category || null, repeat });
      setMsg(`${r.queued} Läufe eingereiht – sie laufen nacheinander.`);
      onDone();
    } catch (err) {
      setError(err);
    }
  }

  return (
    <Card title="Benchmark starten">
      <p className="mb-3 text-sm text-slate-400">
        Feste, synthetische Aufgaben mit Lösungsschlüssel (Ordner <code>benchmarks/</code>). Der Schlüssel geht nie an den
        Agenten; ein gescheiterter Lauf zählt als Fehlschlag. Code-Aufgaben werden mit versteckten Tests geprüft; Agenten mit
        Arbeitsordner (z. B. Claude Code) arbeiten in einem eigenen Benchmark-Ordner und verbrauchen dabei ihr Kontingent.
      </p>
      <ErrorBox error={tasks.error ?? agents.error ?? error} />
      {candidates.length === 0 ? (
        <Empty>Kein aktiver Agent mit ausführbarem Adapter vorhanden.</Empty>
      ) : (
        <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
          <Field label="Agent">
            <select className={inputCls} value={chosen} onChange={(e) => setAgentId(e.target.value)}>
              {candidates.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Kategorie">
            <select className={inputCls} value={category} onChange={(e) => setCategory(e.target.value as TaskCategory | "")}>
              <option value="">alle ({tasks.data?.length ?? 0} Aufgaben)</option>
              {[...counts].map(([c, n]) => (
                <option key={c} value={c}>
                  {categoryLabel[c]} ({n})
                </option>
              ))}
            </select>
          </Field>
          <Field label="Wiederholungen">
            <input
              type="number"
              min={1}
              max={20}
              className={`${inputCls} w-24`}
              value={repeat}
              onChange={(e) => setRepeat(Number(e.target.value))}
            />
          </Field>
          <button className={buttonCls} type="submit">
            Starten
          </button>
        </form>
      )}
      {msg && <p className="mt-2 text-sm text-emerald-300">{msg}</p>}
      {profiles.length > 0 && (
        <p className="mt-3 text-xs text-slate-500">
          Aufstieg auf „eigenständig mit Review“ erst, wenn die untere 95-%-Grenze mindestens 80 % erreicht (z. B. 16 von 16
          bestanden). Gesperrt, wenn die obere Grenze unter 50 % liegt. Eine Stufe zurück, wenn 3 der letzten 10 echten
          Aufgaben scheitern.
        </p>
      )}
    </Card>
  );
}

function LevelForm({ profiles, onDone }: { profiles: AgentProfile[]; onDone: () => void }) {
  const [agentId, setAgentId] = useState("");
  const [category, setCategory] = useState<TaskCategory>("programming");
  const [level, setLevel] = useState<ReleaseLevel>("assisted");
  const [reason, setReason] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const chosen = agentId || profiles[0]?.agent_id || "";

  async function run(action: () => Promise<{ message: string }>) {
    setError(null);
    try {
      setMsg((await action()).message);
      setReason("");
      onDone();
    } catch (err) {
      setError(err);
    }
  }

  return (
    <Card title="Stufe manuell festlegen">
      <p className="mb-3 text-sm text-slate-400">
        Deine Entscheidung hat Vorrang vor der Automatik – außer bei wiederholt gescheiterten echten Aufgaben. Jede
        Änderung wird mit Begründung protokolliert.
      </p>
      <ErrorBox error={error} />
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          void run(() => api.setLevel(chosen, category, level, reason));
        }}
      >
        <Field label="Agent">
          <select className={inputCls} value={chosen} onChange={(e) => setAgentId(e.target.value)}>
            {profiles.map((p) => (
              <option key={p.agent_id} value={p.agent_id}>
                {p.agent}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Kategorie">
          <select className={inputCls} value={category} onChange={(e) => setCategory(e.target.value as TaskCategory)}>
            {categories.map((c) => (
              <option key={c} value={c}>
                {categoryLabel[c]}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Stufe">
          <select className={inputCls} value={level} onChange={(e) => setLevel(e.target.value as ReleaseLevel)}>
            {(Object.keys(levelLabel) as ReleaseLevel[]).map((l) => (
              <option key={l} value={l}>
                {levelLabel[l]}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Begründung">
          <input className={`${inputCls} w-64`} value={reason} onChange={(e) => setReason(e.target.value)} required minLength={3} />
        </Field>
        <button className={buttonCls} type="submit" disabled={!chosen}>
          Festlegen
        </button>
        <button
          className={ghostButtonCls}
          type="button"
          disabled={!chosen}
          onClick={() => void run(() => api.resetLevel(chosen, category))}
        >
          Automatik wiederherstellen
        </button>
      </form>
      {msg && <p className="mt-2 text-sm text-emerald-300">{msg}</p>}
    </Card>
  );
}

export function Benchmark() {
  const profiles = useLiveQuery(() => api.benchmarkProfiles(), []);
  const runs = useLiveQuery(() => api.benchmarkRuns(), []);
  const reload = () => {
    profiles.reload();
    runs.reload();
  };
  const list = profiles.data ?? [];

  return (
    <div className="space-y-6">
      <PageHeader title="Benchmark & Performance">
        Nachgewiesene Leistung je Agent und Kategorie – kein globaler Score. Gesperrte Kategorien delegiert Claude Code nicht.
      </PageHeader>
      <StartForm profiles={list} onDone={reload} />
      <Card title="Freigabestufen je Agent und Kategorie">
        <ErrorBox error={profiles.error} />
        {list.length === 0 ? (
          <Empty>Noch keine Agenten.</Empty>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-slate-400">
                <tr>
                  <th className="py-2 pr-3">Agent</th>
                  {categories.map((c) => (
                    <th key={c} className="pr-3 font-normal">
                      {categoryLabel[c]}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {list.map((p) => (
                  <tr key={p.agent_id} className="border-t border-slate-800">
                    <td className="py-2 pr-3 align-top text-slate-200">
                      {p.agent}
                      {!p.enabled && <div className="text-xs text-slate-500">deaktiviert</div>}
                    </td>
                    {p.categories.map((c) => (
                      <Cell key={c.category} c={c} />
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <p className="mt-3 text-xs text-slate-500">
          Herkunft der Stufe im Tooltip ({Object.values(levelSourceLabel).join(", ")}). „ab x %“ = untere Grenze des
          95-%-Konfidenzintervalls (Wilson).
        </p>
      </Card>
      {list.length > 0 && <LevelForm profiles={list} onDone={reload} />}
      <Card title="Letzte Benchmark-Läufe">
        <ErrorBox error={runs.error} />
        {(runs.data ?? []).length === 0 ? (
          <Empty>Noch keine Läufe.</Empty>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-slate-400">
                <tr>
                  <th className="py-2 pr-3">Zeit</th>
                  <th className="pr-3">Agent</th>
                  <th className="pr-3">Aufgabe</th>
                  <th className="pr-3">Ergebnis</th>
                  <th className="pr-3 text-right">Schlüssel</th>
                  <th className="pr-3 text-right">Dauer</th>
                  <th className="pr-3">Befund</th>
                </tr>
              </thead>
              <tbody>
                {(runs.data ?? []).map((r) => (
                  <tr key={r.id} className="border-t border-slate-800">
                    <td className="tnum py-2 pr-3 text-slate-400">{formatTime(r.created_at)}</td>
                    <td className="pr-3">{r.agent}</td>
                    <td className="pr-3">
                      <Link className="text-sky-300 hover:underline" to={`/tasks/${r.task_id}`}>
                        {r.benchmark_id}
                      </Link>
                    </td>
                    <td className="pr-3">
                      {r.status === "pending" ? (
                        <Badge kind="warn">läuft / wartet</Badge>
                      ) : r.status === "passed" ? (
                        <Badge kind="ok">bestanden</Badge>
                      ) : (
                        <Badge kind="bad">{r.run_status && r.run_status !== "succeeded" ? `Lauf: ${r.run_status}` : "nicht bestanden"}</Badge>
                      )}
                    </td>
                    <td className="tnum pr-3 text-right">{pct(r.score)}</td>
                    <td className="tnum pr-3 text-right">{r.duration_ms === null ? "–" : `${(r.duration_ms / 1000).toFixed(1)} s`}</td>
                    <td className="pr-3 text-xs text-slate-400">{[...r.missing, ...r.forbidden.map((f) => `verboten: ${f}`)].join(", ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
