import { describe, expect, it } from "vitest";
import { buildNetwork, layoutMindmap } from "./network";
import type { ClaudeAccounts, ObservedSession } from "./api/types";

// Künstliche Testdaten im Format der Backend-API.
const now = "2026-12-08T09:00:00+00:00";
const zero = { input_tokens: 0, output_tokens: 0, cache_read_tokens: 0, cache_creation_tokens: 0, cost_usd_micros: 0, api_request_count: 0 };
const agent = (agent_id: string, agent_type: string, status = "idle", over: Record<string, unknown> = {}) => ({
  agent_id, agent_type, status, tool_count: 0, current_tool: null, last_message: null,
  started_at: now, last_event_at: now, ended_at: null, ...zero, ...over,
});
const session = (id: string, account: string, agents: ReturnType<typeof agent>[], over: Record<string, unknown> = {}) =>
  ({
    id, source: "claude_code", account_label: account, capture: "metadata", cwd: `/home/x/${id}`, model: null,
    permission_mode: null, title: null, status: "active", status_detail: null, last_prompt: null, last_message: null,
    end_reason: null, prompt_count: 0, tool_count: 0, error_count: 0, started_at: now, last_event_at: now, ended_at: null,
    account_email: null, claude_version: null, ...zero, api_error_count: 0, last_usage_at: null, agents, ...over,
  }) as unknown as ObservedSession;

const accounts = {
  profiles: [{ label: "privat", auth: { email: "p@example.invalid" }, activity: { last_seen_email: null } }],
} as unknown as ClaudeAccounts;

describe("Agentennetz", () => {
  it("Sitzungen hängen am Kern, Subagenten an ihrer Sitzung, Farbe nach Konto", () => {
    const s = session("shop", "privat", [
      agent("main", "Haupt-Agent", "active", { current_tool: "Agent", input_tokens: 500 }),
      agent("a1", "Explore", "active", { current_tool: "Grep", input_tokens: 40 }),
    ]);
    const { nodes, accounts: acc } = buildNetwork(accounts, [s], [], []);
    expect(nodes.map((n) => [n.id, n.parent])).toEqual([
      ["user", null],
      ["ses:shop", "user"],
      ["sub:shop:a1", "ses:shop"],
    ]);
    const main = nodes.find((n) => n.id === "ses:shop");
    expect(main).toMatchObject({ label: "shop", sublabel: "Agent", tokens: 500, group: "privat", email: "p@example.invalid" });
    expect(acc).toEqual([{ label: "privat", email: "p@example.invalid", color: 0, sessions: 1, working: 1 }]);
  });

  it("führt Konten ohne angelegtes Profil auf und übernimmt Zustände", () => {
    const s = session("doku", "petaFuel", [agent("main", "Haupt-Agent", "waiting_user")], { status: "waiting_user" });
    const { nodes, accounts: acc } = buildNetwork(accounts, [s], [], []);
    expect(acc.map((a) => [a.label, a.sessions])).toEqual([
      ["privat", 0],
      ["petaFuel", 1],
    ]);
    expect(nodes.find((n) => n.id === "ses:doku")?.state).toBe("waiting");
  });

  it("hängt Agenten des Command Centers mit aktueller Aufgabe an", () => {
    const cc = { id: "c1", name: "Skript", provider: "lokal", status: "busy", enabled: true, current_task_id: "t1" };
    const task = { id: "t1", title: "Logs prüfen", status: "in_progress" };
    const { nodes } = buildNetwork(null, [], [cc] as never, [task] as never);
    expect(nodes.map((n) => [n.id, n.parent, n.state])).toEqual([
      ["user", null, "idle"],
      ["cc:c1", "user", "active"],
      ["task:t1", "cc:c1", "active"],
    ]);
  });

  it("ordnet symmetrisch an: Kugeln links und rechts, Kapseln außen, keine Überlappung", () => {
    const sessions = [
      session("shop", "privat", [agent("main", "Haupt-Agent", "active"), agent("a1", "Explore"), agent("a2", "Plan", "ended")]),
      session("api", "privat", [agent("main", "Haupt-Agent"), agent("b1", "code-reviewer")]),
      session("doku", "petaFuel", [agent("main", "Haupt-Agent")]),
      session("web", "petaFuel", Array.from({ length: 7 }, (_, i) => agent(i === 0 ? "main" : `w${i}`, `Worker ${i}`))),
    ];
    const net = buildNetwork(accounts, sessions, [], []);
    const map = layoutMindmap(net);
    expect(map.nodes).toHaveLength(net.nodes.length);
    expect(map.nodes[0]).toMatchObject({ id: "user", x: 0, y: 0 });
    const orbs = map.nodes.filter((n) => n.depth === 1);
    expect(new Set(orbs.map((o) => o.side))).toEqual(new Set([1, -1]));
    const byId = new Map(map.nodes.map((n) => [n.id, n]));
    for (const n of map.nodes.filter((x) => x.depth === 2)) {
      const o = byId.get(n.parent as string);
      expect(o).toBeDefined();
      if (!o) continue;
      expect(n.side).toBe(o.side);
      expect(Math.abs(n.x)).toBeGreaterThan(Math.abs(o.x)); // Kapseln liegen außen
      expect(n.color).toBe(o.color); // Farbe des Asts
    }
    // gleiche Konten haben gleiche Farbe, verschiedene Konten verschiedene
    const color = (id: string) => byId.get(id)?.color;
    expect(color("ses:shop")).toBe(color("ses:api"));
    expect(color("ses:shop")).not.toBe(color("ses:doku"));
    // keine zwei Knoten überlappen sich (Kugeln mit Beschriftung gerechnet)
    const box = (n: (typeof map.nodes)[number]) =>
      n.depth === 1 ? { x: n.x, y: n.y + 18, w: 150, h: n.h + 40 } : { x: n.x, y: n.y, w: n.w, h: n.h };
    const list = map.nodes.filter((n) => n.depth > 0);
    for (const [i, a] of list.entries()) {
      for (const b of list.slice(i + 1)) {
        const A = box(a);
        const B = box(b);
        const hit = Math.abs(A.x - B.x) < (A.w + B.w) / 2 && Math.abs(A.y - B.y) < (A.h + B.h) / 2;
        expect(hit, `${a.id} überlappt ${b.id}`).toBe(false);
      }
    }
    // alles liegt in der Zeichenfläche
    for (const n of map.nodes) {
      expect(n.x - n.w / 2).toBeGreaterThanOrEqual(map.minX);
      expect(n.x + n.w / 2).toBeLessThanOrEqual(map.minX + map.width);
      expect(n.y - n.h / 2).toBeGreaterThanOrEqual(map.minY);
      expect(n.y + n.h / 2).toBeLessThanOrEqual(map.minY + map.height);
    }
  });

  it("zeichnet Delegationen nur aus gemeldeten MCP-Aufrufen: Sitzung bzw. Subagent → Agent", () => {
    const cc = { id: "ag1", name: "Lokal Qwen", provider: "Ollama", status: "busy", enabled: true, current_task_id: "t1" } as never;
    const tasks = [
      { id: "t1", title: "Logs", status: "in_progress", responsible_agent_id: "ag1" },
      { id: "t2", title: "Doku", status: "in_review", responsible_agent_id: "ag1" },
      { id: "t3", title: "Fremd", status: "in_review", responsible_agent_id: "fehlt" },
    ] as never[];
    const s = session("shop", "privat", [agent("main", "Haupt-Agent"), agent("w1", "Explore")], {
      delegations: [
        { agent_id: "main", task_id: "t1", created_at: now },
        { agent_id: "main", task_id: "t2", created_at: now },
        { agent_id: "w1", task_id: "t2", created_at: now },
        { agent_id: "main", task_id: "t3", created_at: now },
        { agent_id: "main", task_id: "unbekannt", created_at: now },
      ],
    });
    const net = buildNetwork(accounts, [s], [cc], tasks);
    expect(net.links).toEqual([
      { from: "ses:shop", to: "cc:ag1", taskIds: ["t1", "t2"], active: true },
      { from: "sub:shop:w1", to: "cc:ag1", taskIds: ["t2"], active: false },
    ]);
    expect(layoutMindmap(net).links).toHaveLength(2);
    // ohne Delegationen keine Linien
    expect(buildNetwork(accounts, [session("x", "privat", [agent("main", "Haupt-Agent")])], [cc], tasks).links).toEqual([]);
  });
});
