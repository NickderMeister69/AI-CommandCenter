import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockFetch, renderAt } from "../test/helpers";
import { Benchmark } from "./Benchmark";

// Künstliche Testdaten im Format der Backend-API.
const cat = (category: string, extra: object = {}) => ({
  category, passed: 0, runs: 0, lower: null, upper: null, level: "locked", source: "default",
  reason: "Startwert laut Konzept", real_failed: 0, real_finished: 0, corrected: 0, finished: 0, ...extra,
});
const profiles = [
  {
    agent_id: "a1", agent: "Qwen lokal", enabled: true,
    categories: [
      cat("research", {
        level: "review", source: "benchmark", passed: 16, runs: 16, lower: 0.806, upper: 1, corrected: 1, finished: 4,
      }),
      cat("programming"),
    ],
  },
];
const agent = { id: "a1", name: "Qwen lokal", adapter_type: "ollama", adapter_implemented: true, enabled: true };
const run = {
  id: "b1", benchmark_id: "research/02-ratenbegrenzung", category: "research", agent_id: "a1", agent: "Qwen lokal",
  task_id: "t1", status: "failed", score: 0.75, missing: ["15 Minuten"], forbidden: [], run_status: "succeeded",
  duration_ms: 4200, created_at: "2026-12-08T09:00:00Z",
};

describe("Benchmark", () => {
  it("zeigt Stufen, Läufe und startet einen Benchmark", async () => {
    const f = mockFetch({
      "/api/benchmark/profiles": profiles,
      "/api/benchmark/runs": [run],
      "/api/benchmark/tasks": [{ id: "research/02-ratenbegrenzung", title: "x", category: "research", difficulty: "leicht", checks: 4 }],
      "/api/agents": [agent],
      "POST /api/benchmark/runs": () => ({ status: 202, body: { queued: 5 } }),
    });
    renderAt("/benchmark", "/benchmark", <Benchmark />);
    const [table] = await screen.findAllByRole("table");
    if (!table) throw new Error("Tabelle fehlt");
    expect(within(table).getByText("eigenständig mit Review")).toBeInTheDocument();
    expect(within(table).getByText("16/16 · ab 81 %")).toBeInTheDocument();
    expect(within(table).getByText("Korrektur 1/4")).toBeInTheDocument();
    expect(within(table).getByText("gesperrt")).toBeInTheDocument();
    expect(await screen.findByText("nicht bestanden")).toBeInTheDocument();
    expect(screen.getByText("15 Minuten")).toBeInTheDocument();

    await userEvent.click(await screen.findByRole("button", { name: "Starten" }));
    expect(await screen.findByText(/5 Läufe eingereiht/)).toBeInTheDocument();
    const call = f.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ agent_id: "a1", category: null, repeat: 5 });
  });
});
