import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockFetch, renderAt } from "../test/helpers";
import { ClaudeCode } from "./ClaudeCode";

// Testdaten im Format der Backend-API (keine echten Sitzungen).
const now = "2026-12-08T09:00:00+00:00";
const zero = {
  input_tokens: 0, output_tokens: 0, cache_read_tokens: 0, cache_creation_tokens: 0, cost_usd_micros: 0, api_request_count: 0,
};
const agent = (over: Record<string, unknown>) => ({
  agent_id: "main", agent_type: "Haupt-Agent", status: "idle", tool_count: 0, current_tool: null,
  last_message: null, started_at: now, last_event_at: now, ended_at: null, ...zero, ...over,
});
const session = {
  id: "s1", source: "claude_code", account_label: "privat", capture: "full", cwd: "C:\\proj\\shop",
  model: "claude-test", permission_mode: "default", title: null, status: "active",
  status_detail: "Explore: Grep", last_prompt: "Finde den Fehler", last_message: null, end_reason: null,
  prompt_count: 1, tool_count: 3, error_count: 1, started_at: now, last_event_at: now, ended_at: null,
  account_email: null, claude_version: null, ...zero, api_error_count: 0, last_usage_at: null,
  agents: [
    agent({ status: "active", tool_count: 2, current_tool: "Agent" }),
    agent({ agent_id: "agent-1", agent_type: "Explore", status: "active", tool_count: 1, current_tool: "Grep" }),
  ],
};
const detail = {
  ...session,
  tool_calls: [
    { id: 3, agent_id: "agent-1", tool_use_id: "t3", tool_name: "Grep", summary: "Timeout in /proj/logs",
      status: "running", error: null, duration_ms: null, started_at: now, ended_at: null },
    { id: 1, agent_id: "main", tool_use_id: "t1", tool_name: "Read", summary: "/proj/app.py",
      status: "succeeded", error: null, duration_ms: 12, started_at: now, ended_at: now },
  ],
  usage: null,
};
const noAccounts = { profiles: [], default_profile_id: null, default_config_dir: null, claude_available: true, can_switch: true };
const base = { "/api/claude/accounts": noAccounts, "/api/projects": [] };

// Verbrauchsdaten wie vom Backend nach OpenTelemetry-Ereignissen (künstliche Werte)
const used = { input_tokens: 1200, output_tokens: 300, cache_read_tokens: 5000, cache_creation_tokens: 800,
  cost_usd_micros: 12500, api_request_count: 2 };
const total = { ...used, total_tokens: 7300, cost_complete: true };

const profile = (over: Record<string, unknown>) => ({
  id: 1, label: "privat", config_dir: null, effective_dir: "C:\\Users\\nick\\.claude", capture: "full", is_default: true,
  auth: { state: "logged_in", auth_method: "claude.ai", email: "privat@example.invalid", organization: null,
    login_expires_at: null, config_directory: null, detail: null },
  integration: { hooks: true, telemetry: true, account_matches: true, problem: null },
  activity: { active_sessions: 1, open_sessions: 1, last_seen_email: null, last_activity_at: now, total_tokens: 7300, cost_usd_micros: 12500 },
  ...over,
});
const twoAccounts = {
  profiles: [
    profile({}),
    profile({ id: 2, label: "petaFuel", config_dir: "C:\\cfg\\arbeit", effective_dir: "C:\\cfg\\arbeit", is_default: false,
      capture: "metadata", auth: { ...profile({}).auth, email: "firma@example.invalid" },
      integration: { hooks: false, telemetry: false, account_matches: false, problem: null },
      activity: { active_sessions: 0, open_sessions: 0, last_seen_email: null, last_activity_at: null, total_tokens: 0, cost_usd_micros: 0 } }),
  ],
  default_profile_id: 1, default_config_dir: null, claude_available: true, can_switch: true,
};

describe("Claude Code live", () => {
  it("zeigt Haupt-Agent und Subagent mit aktuellem Werkzeug", async () => {
    mockFetch({
      ...base,
      "/api/observe/sessions?active_only=true": [session],
      "/api/observe/sessions/s1": detail,
    });
    renderAt("/claude-code", "/claude-code", <ClaudeCode />);
    const main = await screen.findByLabelText("Agent Haupt-Agent");
    expect(within(main).getByText("Agent")).toBeInTheDocument();
    const sub = screen.getByLabelText("Agent Explore");
    expect(within(sub).getAllByText("Grep").length).toBeGreaterThan(0);
    expect(within(sub).getByText("agent-1")).toBeInTheDocument();
    expect(screen.getByText("Konto: privat")).toBeInTheDocument();
    // Ohne Telemetrie keine erfundenen Zahlen, sondern ein Hinweis
    expect(screen.getByText(/Noch keine Verbrauchsdaten gemeldet/)).toBeInTheDocument();
    expect(screen.getByText("12 ms")).toBeInTheDocument();
  });

  it("zeigt Projekt, Modell und abgeleiteten Zustand; geschätzte Zustände sind markiert", async () => {
    const withState = {
      ...session, project: "Shop",
      state: { phase: "inference", basis: "estimated", reason: "Anfrage läuft, kein Werkzeug offen" },
    };
    mockFetch({
      ...base,
      "/api/observe/sessions?active_only=true": [withState],
      "/api/observe/sessions/s1": { ...detail, ...withState, last_usage_at: now },
    });
    renderAt("/claude-code", "/claude-code", <ClaudeCode />);
    await screen.findByLabelText("Agent Haupt-Agent"); // Detailansicht geladen
    expect(screen.getAllByText("Inferenz läuft (geschätzt)")).toHaveLength(2);
    expect(screen.getAllByText("Shop").length).toBeGreaterThan(0);
    expect(screen.getAllByText("claude-test").length).toBeGreaterThan(0);
    expect(screen.getByText(/gemeldet nach Abschluss/)).toBeInTheDocument();
  });

  it("zeigt fehlende Angaben als nicht verfügbar bzw. nicht zugeordnet", async () => {
    const bare = { ...session, model: null, project: null };
    mockFetch({
      ...base,
      "/api/observe/sessions?active_only=true": [bare],
      "/api/observe/sessions/s1": { ...detail, ...bare },
    });
    renderAt("/claude-code", "/claude-code", <ClaudeCode />);
    await screen.findByLabelText("Agent Haupt-Agent"); // Detailansicht geladen
    expect(screen.getAllByText("Projekt nicht zugeordnet")).toHaveLength(2);
    expect(screen.getByText("Modell nicht verfügbar")).toBeInTheDocument();
    // Ohne state (älteres Backend) und ohne Telemetrie: nichts erfinden
    expect(screen.getAllByText("nicht verfügbar").length).toBeGreaterThanOrEqual(3);
  });

  it("filtert nach Konto", async () => {
    mockFetch({
      ...base,
      "/api/observe/sessions?active_only=true": [session, { ...session, id: "s2", account_label: "petaFuel", cwd: "C:\\arbeit" }],
      "/api/observe/sessions/s1": detail,
      "/api/observe/sessions/s2": { ...detail, id: "s2", account_label: "petaFuel" },
    });
    renderAt("/claude-code", "/claude-code", <ClaudeCode />);
    const select = await screen.findByRole("combobox", { name: "Konto" });
    expect(within(select).getByRole("option", { name: "privat" })).toBeInTheDocument();
    expect(await screen.findByText("Konto: privat")).toBeInTheDocument();
    // Nach dem Filterwechsel muss die Detailansicht zur gefilterten Sitzung wechseln.
    await userEvent.selectOptions(select, "petaFuel");
    expect(await screen.findByText("Konto: petaFuel")).toBeInTheDocument();
    expect(screen.queryByText("Konto: privat")).not.toBeInTheDocument();
  });

  it("erklärt die Einrichtung, wenn noch nichts gemeldet wurde", async () => {
    mockFetch({ ...base, "/api/observe/sessions?active_only=true": [], "/api/observe/sessions": [] });
    renderAt("/claude-code", "/claude-code", <ClaudeCode />);
    expect(await screen.findAllByText(/install-claude-hooks.ps1/)).not.toHaveLength(0);
    expect(screen.getAllByText(/Claude-App \(Chat\) bietet keine solche Schnittstelle/).length).toBeGreaterThan(0);
  });

  it("zeigt Tokens je Sitzung und je Agent mit Herkunft", async () => {
    const withUsage = {
      ...detail,
      ...used,
      account_email: "privat@example.invalid",
      agents: [agent({ status: "active", ...used }), agent({ agent_id: "agent-1", agent_type: "Explore", input_tokens: 40, api_request_count: 1 })],
      usage: {
        total,
        by_model: [{ ...total, model: "claude-test" }],
        recent: [{ id: 1, agent_id: "main", model: "claude-test", query_source: null, agent_name: null, ...used,
          api_request_count: undefined, cost_usd_micros: 6000, duration_ms: 900, occurred_at: now }],
      },
    };
    mockFetch({ ...base, "/api/observe/sessions?active_only=true": [{ ...session, ...used }], "/api/observe/sessions/s1": withUsage });
    renderAt("/claude-code", "/claude-code", <ClaudeCode />);
    const meter = await screen.findByLabelText("Tokenverbrauch");
    expect(within(meter).getByText("7.300")).toBeInTheDocument();
    expect(within(meter).getByText(/in 2 API-Aufrufen/)).toBeInTheDocument();
    expect(within(meter).getByText(/geschätzt/)).toBeInTheDocument();
    expect(within(meter).getByText(/vom Anbieter gemeldet/)).toBeInTheDocument();
    expect(screen.getByText("angemeldet als privat@example.invalid")).toBeInTheDocument();
    expect(within(screen.getByLabelText("Agent Explore")).getByText("40 Tokens")).toBeInTheDocument();
    expect(within(screen.getByLabelText("Letzte API-Aufrufe")).getByText("1.200")).toBeInTheDocument();
  });

  it("zeigt Konten mit Anmeldung und setzt ein anderes als Standard", async () => {
    let activated = false;
    const fetchMock = mockFetch({
      ...base,
      "/api/claude/accounts": () => ({ status: 200, body: activated
        ? { ...twoAccounts, default_profile_id: 2, profiles: twoAccounts.profiles.map((p) => ({ ...p, is_default: p.id === 2 })) }
        : twoAccounts }),
      "POST /api/claude/profiles/2/activate": () => { activated = true; return { status: 200, body: twoAccounts }; },
      "/api/observe/sessions?active_only=true": [],
    });
    renderAt("/claude-code", "/claude-code", <ClaudeCode />);
    const firma = await screen.findByRole("article", { name: "Konto petaFuel" });
    expect(within(firma).getByText("firma@example.invalid")).toBeInTheDocument();
    expect(within(firma).getByText("Abläufe (Hooks)")).toBeInTheDocument();
    expect(within(firma).getByRole("button", { name: "Anbindung einrichten" })).toBeInTheDocument();
    const privat = screen.getByRole("article", { name: "Konto privat" });
    expect(within(privat).getByText("Standard")).toBeInTheDocument();
    await userEvent.click(within(firma).getByRole("button", { name: "Als Standard setzen" }));
    expect(fetchMock).toHaveBeenCalledWith("/api/claude/profiles/2/activate", expect.objectContaining({ method: "POST" }));
    expect(await within(screen.getByRole("article", { name: "Konto petaFuel" })).findByText("Standard")).toBeInTheDocument();
  });

  it("startet Claude Code mit dem gewählten Konto im Projektordner", async () => {
    const fetchMock = mockFetch({
      ...base,
      "/api/claude/accounts": twoAccounts,
      "/api/projects": [{ id: "p1", name: "Shop", path: "C:\\proj\\shop", description: "", check_commands: [], created_at: now, updated_at: now }],
      "POST /api/claude/profiles/1/launch": { message: "Claude Code mit Konto „privat“ in neuem Fenster gestartet." },
      "/api/observe/sessions?active_only=true": [],
    });
    renderAt("/claude-code", "/claude-code", <ClaudeCode />);
    const privat = await screen.findByRole("article", { name: "Konto privat" });
    await userEvent.selectOptions(await within(privat).findByRole("combobox", { name: "Startordner für privat" }), "Shop");
    await userEvent.click(within(privat).getByRole("button", { name: "Claude Code starten" }));
    expect(await within(privat).findByRole("status")).toHaveTextContent("in neuem Fenster gestartet");
    const call = fetchMock.mock.calls.find(([url]) => url === "/api/claude/profiles/1/launch");
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ cwd: "C:\\proj\\shop" });
  });
});
