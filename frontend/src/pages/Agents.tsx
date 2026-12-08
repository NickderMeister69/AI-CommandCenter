import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { OllamaModel } from "../api/types";
import { AgentStatusBadge, Badge, buttonCls, Card, Empty, ErrorBox, Field, ghostButtonCls, inputCls, PageHeader } from "../components/ui";
import { formatTime, splitCommand } from "../labels";
import { useLiveQuery } from "../live";

const PERMISSIONS = [
  "fs.read",
  "fs.write",
  "fs.create",
  "fs.delete",
  "exec.tests",
  "exec.shell",
  "git.read",
  "git.commit",
  "git.push",
  "git.destructive",
  "net.access",
  "project.cross",
];

function formatSize(bytes: number | null): string {
  if (!bytes) return "";
  return `${(bytes / 1e9).toLocaleString("de-DE", { maximumFractionDigits: 1 })} GB`;
}

/** Installierte Modelle laut Ollama (GET /api/tags über das Backend). */
function useOllamaModels(enabled: boolean) {
  const [models, setModels] = useState<OllamaModel[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [nonce, setNonce] = useState(0);
  useEffect(() => {
    if (!enabled) return;
    let stale = false;
    api.ollamaModels().then(
      (m) => {
        if (stale) return;
        setModels(m);
        setError(null);
      },
      (e: unknown) => {
        if (stale) return;
        setModels(null);
        setError(e);
      },
    );
    return () => {
      stale = true;
    };
  }, [enabled, nonce]);
  const reload = useCallback(() => {
    setModels(null);
    setError(null);
    setNonce((n) => n + 1);
  }, []);
  return { models, error, loading: enabled && models === null && error === null, reload };
}

function RegisterAgent({ onDone }: { onDone: () => void }) {
  const adapters = useLiveQuery(api.adapters);
  const [name, setName] = useState("");
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [adapter, setAdapter] = useState("ollama");
  const [kind, setKind] = useState<"local" | "external">("external");
  const [perms, setPerms] = useState<string[]>(["fs.read"]);
  const [command, setCommand] = useState("");
  const [promptMode, setPromptMode] = useState<"stdin" | "argument" | "none">("stdin");
  const [timeout, setTimeoutSec] = useState(1800);
  const [systemPrompt, setSystemPrompt] = useState("");
  const [temperature, setTemperature] = useState("");
  const isOllama = adapter === "ollama";
  const isClaude = adapter === "claude_code";
  const ollama = useOllamaModels(isOllama);
  const accounts = useLiveQuery(() => api.claudeAccounts());
  const [ccAccount, setCcAccount] = useState("");
  const [ccMode, setCcMode] = useState("dontAsk");
  const [ccTurns, setCcTurns] = useState("30");
  const [ccBudget, setCcBudget] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (isOllama) {
        const config: Record<string, unknown> = { model };
        if (systemPrompt.trim()) config.system_prompt = systemPrompt.trim();
        if (temperature !== "") config.temperature = Number(temperature);
        // Ein lokales Modell liest keine Dateien und führt nichts aus – es braucht keine Berechtigungen.
        await api.createAgent({
          name, provider: "Ollama", model, adapter_type: "ollama", kind: "local", permissions: [], config,
        });
      } else if (isClaude) {
        const config: Record<string, unknown> = { permission_mode: ccMode };
        if (model.trim()) config.model = model.trim();
        if (ccAccount) config.config_dir = ccAccount;
        if (ccTurns) config.max_turns = Number(ccTurns);
        if (ccBudget) config.max_budget_usd = Number(ccBudget);
        if (systemPrompt.trim()) config.append_system_prompt = systemPrompt.trim();
        await api.createAgent({
          name, provider: "Anthropic", model: model.trim() || null, adapter_type: "claude_code", kind: "external",
          permissions: perms, config,
        });
      } else {
        const config =
          adapter === "cli" ? { argv: splitCommand(command), prompt_mode: promptMode, timeout_seconds: timeout } : {};
        await api.createAgent({ name, provider, model: model || null, adapter_type: adapter, kind, permissions: perms, config });
      }
      setName("");
      setProvider("");
      setModel("");
      setSystemPrompt("");
      onDone();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  const selected = adapters.data?.find((a) => a.type_name === adapter);

  return (
    <form onSubmit={submit} className="space-y-3">
      <div className="grid gap-3 md:grid-cols-2">
        <Field label="Name">
          <input className={inputCls} value={name} onChange={(e) => setName(e.target.value)} required maxLength={100} />
        </Field>
        {!isOllama && !isClaude && (
          <>
            <Field label="Anbieter">
              <input className={inputCls} value={provider} onChange={(e) => setProvider(e.target.value)} required />
            </Field>
            <Field label="Modell (optional)">
              <input className={inputCls} value={model} onChange={(e) => setModel(e.target.value)} />
            </Field>
          </>
        )}
        <Field label="Adapter">
          <select className={inputCls} value={adapter} onChange={(e) => setAdapter(e.target.value)}>
            {(adapters.data ?? []).map((a) => (
              <option key={a.type_name} value={a.type_name}>
                {a.display_name}
                {a.implemented ? "" : " (noch nicht implementiert)"}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Art">
          <select className={inputCls} value={isOllama ? "local" : isClaude ? "external" : kind} disabled={isOllama || isClaude}
            onChange={(e) => setKind(e.target.value as "local" | "external")}>
            <option value="external">extern (Anbieter-Cloud)</option>
            <option value="local">lokal (dieser Rechner)</option>
          </select>
        </Field>
      </div>
      {selected && (
        <p className="text-xs text-slate-400">
          Schnittstelle: {selected.interface}. {selected.note}
        </p>
      )}
      {isOllama && (
        <div className="grid gap-3 rounded border border-slate-800 p-3 md:grid-cols-[1fr_10rem]">
          <Field label="Lokales Modell">
            <select className={inputCls} value={model} onChange={(e) => setModel(e.target.value)} required
              disabled={!ollama.models?.length}>
              <option value="">{ollama.loading ? "wird geladen …" : "Modell wählen"}</option>
              {(ollama.models ?? []).map((m) => (
                <option key={m.name} value={m.name}>
                  {[m.name, m.parameter_size, m.quantization, formatSize(m.size_bytes)].filter(Boolean).join(" · ")}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Temperatur (optional)">
            <input type="number" min={0} max={2} step={0.1} className={inputCls} value={temperature}
              onChange={(e) => setTemperature(e.target.value)} placeholder="Standard" />
          </Field>
          <div className="md:col-span-2">
            <Field label="Rolle / Systemanweisung (optional)">
              <textarea className={`${inputCls} min-h-20`} value={systemPrompt} maxLength={8000}
                onChange={(e) => setSystemPrompt(e.target.value)}
                placeholder="Du fasst Logdateien sachlich zusammen und nennst die wahrscheinlichste Ursache." />
            </Field>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-xs text-slate-400 md:col-span-2">
            {ollama.error ? (
              <span className="text-amber-300">
                Ollama ist nicht erreichbar. Läuft die Ollama-App bzw. „ollama serve“? Modelle holst du mit „ollama pull
                &lt;name&gt;“.
              </span>
            ) : ollama.models && ollama.models.length === 0 ? (
              <span className="text-amber-300">Ollama läuft, aber es ist noch kein Modell installiert („ollama pull &lt;name&gt;“).</span>
            ) : (
              <span>
                Läuft auf deinem Rechner, kostet nichts. Tokens meldet Ollama selbst. Das Modell liest keine Dateien und führt
                nichts aus – den nötigen Kontext gibt die Aufgabe mit. Ein Projekt ist nicht nötig.
              </span>
            )}
            <button type="button" className={ghostButtonCls} onClick={ollama.reload}>
              Modelle neu laden
            </button>
          </div>
        </div>
      )}
      {isClaude && (
        <div className="grid gap-3 rounded border border-slate-800 p-3 md:grid-cols-2">
          <Field label="Konto">
            <select className={inputCls} value={ccAccount} onChange={(e) => setCcAccount(e.target.value)}>
              <option value="">Standardkonto (wie gerade eingestellt)</option>
              {(accounts.data?.profiles ?? []).map((p) => (
                <option key={p.id} value={p.effective_dir}>
                  {p.label}
                  {p.auth.email ? ` – ${p.auth.email}` : ""}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Modell (optional)">
            <input className={inputCls} value={model} onChange={(e) => setModel(e.target.value)} placeholder="z. B. sonnet, opus" />
          </Field>
          <Field label="Freigaben">
            <select className={inputCls} value={ccMode} onChange={(e) => setCcMode(e.target.value)}>
              <option value="dontAsk">Nur die Werkzeuge der Berechtigungen, alles andere verweigern</option>
              <option value="acceptEdits">Wie oben, Dateiänderungen und einfache Dateibefehle zusätzlich erlaubt</option>
              <option value="plan">Nur planen, nichts ändern</option>
            </select>
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Max. Schritte">
              <input type="number" min={1} max={500} className={inputCls} value={ccTurns} onChange={(e) => setCcTurns(e.target.value)} />
            </Field>
            <Field label="Max. Kosten (USD)">
              <input type="number" min={0.01} max={1000} step={0.01} className={inputCls} value={ccBudget}
                onChange={(e) => setCcBudget(e.target.value)} placeholder="ohne" />
            </Field>
          </div>
          <div className="md:col-span-2">
            <Field label="Zusätzliche Anweisung (optional)">
              <textarea className={`${inputCls} min-h-16`} value={systemPrompt} maxLength={8000}
                onChange={(e) => setSystemPrompt(e.target.value)} placeholder="Halte dich an die Konventionen im Projekt." />
            </Field>
          </div>
          <p className="text-xs text-slate-400 md:col-span-2">
            Läuft im Arbeitsordner des Projekts. Werkzeuge kommen aus den Berechtigungen: fs.read → Lesen/Suchen,
            fs.write → Bearbeiten, exec.shell → Befehle, net.access → Web. MCP-Werkzeuge sind gesperrt. Tokens und
            geschätzte Kosten meldet Claude Code selbst.
          </p>
        </div>
      )}
      {adapter === "cli" && (
        <div className="grid gap-3 rounded border border-slate-800 p-3 md:grid-cols-[1fr_12rem_8rem]">
          <Field label="Befehl (Programm und Argumente, ohne Shell)">
            <input className={`${inputCls} font-mono`} value={command} onChange={(e) => setCommand(e.target.value)} required
              placeholder="python C:\agenten\mein_agent.py" />
          </Field>
          <Field label="Aufgabe übergeben über">
            <select className={inputCls} value={promptMode} onChange={(e) => setPromptMode(e.target.value as typeof promptMode)}>
              <option value="stdin">Standardeingabe (stdin)</option>
              <option value="argument">letztes Argument</option>
              <option value="none">gar nicht</option>
            </select>
          </Field>
          <Field label="Zeitlimit (s)">
            <input type="number" min={10} max={86400} className={inputCls} value={timeout}
              onChange={(e) => setTimeoutSec(Number(e.target.value))} />
          </Field>
          <p className="text-xs text-slate-500 md:col-span-3">
            Zum Ausführen braucht der Agent die Berechtigung <code>exec.shell</code>. Tokens und Kosten liefert ein beliebiges
            Programm nicht – sie werden als „nicht verfügbar“ geführt.
          </p>
        </div>
      )}
      {!isOllama && (
      <fieldset>
        <legend className="mb-1 text-sm text-slate-400">Berechtigungen (nur was nötig ist)</legend>
        <div className="flex flex-wrap gap-3">
          {PERMISSIONS.map((p) => (
            <label key={p} className="flex items-center gap-1 text-xs">
              <input
                type="checkbox"
                checked={perms.includes(p)}
                onChange={(e) => setPerms(e.target.checked ? [...perms, p] : perms.filter((x) => x !== p))}
              />
              {p}
            </label>
          ))}
        </div>
      </fieldset>
      )}
      <ErrorBox error={error} />
      <button className={buttonCls} disabled={busy}>
        Agent registrieren
      </button>
    </form>
  );
}

export function Agents() {
  const agents = useLiveQuery(api.agents);
  const [error, setError] = useState<unknown>(null);

  const health = async (id: string) => {
    setError(null);
    try {
      await api.checkAgentHealth(id);
      agents.reload();
    } catch (e) {
      setError(e);
    }
  };

  const toggle = async (id: string, enabled: boolean) => {
    setError(null);
    try {
      await api.setAgentEnabled(id, enabled);
      agents.reload();
    } catch (e) {
      setError(e);
    }
  };

  const remove = async (id: string, name: string) => {
    if (!window.confirm(`Agent „${name}“ endgültig löschen?`)) return;
    setError(null);
    try {
      await api.deleteAgent(id);
      agents.reload();
    } catch (e) {
      setError(e); // z. B. Agent mit Verlauf: Backend erklärt, warum nur Deaktivieren geht
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader title="Agenten" />
      <ErrorBox error={agents.error ?? error} />
      <Card title="Registrierte Agenten">
        {agents.data?.length === 0 && <Empty>Noch keine Agenten registriert.</Empty>}
        {agents.data && agents.data.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-slate-400">
                <tr>
                  <th className="py-2 pr-3">Name</th>
                  <th className="pr-3">Anbieter / Modell</th>
                  <th className="pr-3">Adapter</th>
                  <th className="pr-3">Status</th>
                  <th className="pr-3">Aktuelle Aufgabe</th>
                  <th className="pr-3">Berechtigungen</th>
                  <th className="pr-3">Letzte Aktivität</th>
                  <th />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {agents.data.map((a) => (
                  <tr key={a.id} className="align-top">
                    <td className="py-2 pr-3 font-medium">{a.name}</td>
                    <td className="pr-3">
                      {a.provider}
                      <div className="text-xs text-slate-500">{a.model ?? "Modell nicht angegeben"}</div>
                    </td>
                    <td className="pr-3">
                      {a.adapter_type}
                      {!a.adapter_implemented && (
                        <div>
                          <Badge kind="warn">nicht implementiert</Badge>
                        </div>
                      )}
                    </td>
                    <td className="pr-3">
                      <AgentStatusBadge status={a.status} reason={a.status_reason} />
                      {a.status_reason && <div className="mt-1 max-w-xs text-xs text-slate-500">{a.status_reason}</div>}
                    </td>
                    <td className="pr-3">
                      {a.current_task_id ? (
                        <Link className="text-sky-400 underline" to={`/tasks/${a.current_task_id}`}>
                          öffnen
                        </Link>
                      ) : (
                        "–"
                      )}
                    </td>
                    <td className="pr-3 text-xs">{a.permissions.join(", ") || "keine"}</td>
                    <td className="pr-3 text-xs">{formatTime(a.last_activity_at)}</td>
                    <td className="space-y-1 text-right">
                      {a.adapter_implemented && a.enabled && (
                        <button className={ghostButtonCls} onClick={() => health(a.id)}>
                          Verbindung prüfen
                        </button>
                      )}
                      <button className={ghostButtonCls} onClick={() => toggle(a.id, !a.enabled)}>
                        {a.enabled ? "Deaktivieren" : "Aktivieren"}
                      </button>
                      <button
                        className="px-2 py-1.5 text-sm text-slate-500 hover:text-rose-300"
                        onClick={() => remove(a.id, a.name)}
                      >
                        Löschen
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <p className="mt-3 text-xs text-slate-500">
          Erfolgsquote und Freigabestufe je Kategorie: Seite <Link className="text-sky-300 hover:underline" to="/benchmark">Benchmark</Link>.
          Läufe starten und abbrechen: in der jeweiligen Aufgabe.
        </p>
      </Card>
      <Card title="Agent registrieren">
        <RegisterAgent onDone={agents.reload} />
      </Card>
    </div>
  );
}
