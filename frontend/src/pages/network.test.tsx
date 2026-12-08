import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockFetch, renderAt } from "../test/helpers";
import { Network } from "./Network";

const now = "2026-12-08T09:00:00+00:00";
const zero = { input_tokens: 0, output_tokens: 0, cache_read_tokens: 0, cache_creation_tokens: 0, cost_usd_micros: 0, api_request_count: 0 };
const agent = (over: Record<string, unknown>) => ({
  agent_id: "main", agent_type: "Haupt-Agent", status: "idle", tool_count: 0, current_tool: null, last_message: null,
  started_at: now, last_event_at: now, ended_at: null, ...zero, ...over,
});
const session = {
  id: "s1", source: "claude_code", account_label: "privat", capture: "full", cwd: "/home/nick/shop", model: "m",
  permission_mode: null, title: null, status: "active", status_detail: "Explore: Grep", last_prompt: null, last_message: null,
  end_reason: null, prompt_count: 1, tool_count: 3, error_count: 0, started_at: now, last_event_at: now, ended_at: null,
  account_email: "privat@example.invalid", claude_version: null, ...zero, api_error_count: 0, last_usage_at: null,
  agents: [
    agent({ status: "active", current_tool: "Agent" }),
    agent({ agent_id: "a1", agent_type: "Explore", status: "active", current_tool: "Grep", tool_count: 4,
      input_tokens: 900, output_tokens: 100, api_request_count: 2, cost_usd_micros: 3000 }),
  ],
};
const noAccounts = { profiles: [], default_profile_id: null, default_config_dir: null, claude_available: true, can_switch: true };

describe("Agentennetz-Seite", () => {
  it("zeigt arbeitende Agenten als Knoten und Details per Klick", async () => {
    mockFetch({
      "/api/claude/accounts": noAccounts,
      "/api/observe/sessions?active_only=true": [session],
      "/api/agents": [],
      "/api/tasks": [],
      "/api/network/stats": {
        agents: {},
        observed: {
          "s1:main": { load: 0.62, tokens_per_s: 111.5, tokens_per_s_recent: 109.5, api_seconds: 10 },
          "s1:a1": { load: 0.25, tokens_per_s: 40, tokens_per_s_recent: null, api_seconds: 2 },
        },
      },
    });
    renderAt("/netz", "/netz", <Network />);
    expect(await screen.findByText("2 von 2 Agenten arbeiten gerade.")).toBeInTheDocument();
    const node = screen.getByRole("button", { name: "Subagent (Worker) Explore, arbeitet" });
    await userEvent.click(node);
    const details = screen.getByLabelText("Details zum Knoten");
    expect(within(details).getByText("Explore")).toBeInTheDocument();
    expect(within(details).getByText("Grep")).toBeInTheDocument();
    expect(within(details).getByText("1.000")).toBeInTheDocument();
    expect(within(details).getByText("25 %")).toBeInTheDocument(); // Auslastung letzte 60 min
    expect(within(details).getByText("40 Tokens/s")).toBeInTheDocument();
    expect(screen.getByText(/62 % ausgelastet · 111,5 Tok\/s/)).toBeInTheDocument(); // an der Kugel
    expect(within(details).getByRole("link", { name: "Sitzung öffnen" })).toHaveAttribute("href", "/claude-code?sitzung=s1");
  });

  it("erklärt, was zu tun ist, wenn noch nichts gemeldet wurde", async () => {
    mockFetch({ "/api/claude/accounts": noAccounts, "/api/observe/sessions?active_only=true": [], "/api/agents": [], "/api/tasks": [] });
    renderAt("/netz", "/netz", <Network />);
    expect(await screen.findByRole("link", { name: "Anbindung einrichten" })).toBeInTheDocument();
  });
});
