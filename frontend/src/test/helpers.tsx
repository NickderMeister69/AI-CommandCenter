// Nur für Tests: Attrappen für fetch und WebSocket. Nie im Produktivcode verwenden.
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { vi } from "vitest";
import { LiveProvider } from "../LiveProvider";

export class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  url: string;
  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }
  close() {}
  emit(payload: unknown) {
    this.onmessage?.({ data: JSON.stringify(payload) });
  }
}

type Routes_ = Record<string, unknown | ((init?: RequestInit) => { status: number; body: unknown })>;

export function mockFetch(routes: Routes_) {
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const key = `${init?.method ?? "GET"} ${url}`;
    const hit = key in routes ? routes[key] : routes[url];
    if (hit === undefined) return new Response(JSON.stringify({ detail: `kein Mock für ${key}` }), { status: 404 });
    if (typeof hit === "function") {
      const r = (hit as (i?: RequestInit) => { status: number; body: unknown })(init);
      return new Response(JSON.stringify(r.body), { status: r.status });
    }
    return new Response(JSON.stringify(hit), { status: 200 });
  });
  vi.stubGlobal("fetch", fn);
  return fn;
}

export function renderAt(path: string, routePath: string, element: ReactElement) {
  FakeWebSocket.instances = [];
  vi.stubGlobal("WebSocket", FakeWebSocket);
  return render(
    <LiveProvider>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path={routePath} element={element} />
        </Routes>
      </MemoryRouter>
    </LiveProvider>,
  );
}

const now = "2026-12-08T08:00:00+00:00";

export function agentFixture(over: Record<string, unknown> = {}) {
  return {
    id: "a1", name: "Claude Code", provider: "Anthropic", model: null, adapter_type: "claude_code",
    adapter_implemented: false, kind: "external", enabled: true, status: "offline",
    status_reason: "Adapter „Claude Code“ ist noch nicht implementiert – keine Verbindung möglich.",
    capabilities: [], permissions: ["fs.read"], config: {}, created_at: now, updated_at: now,
    last_activity_at: null, current_task_id: null, ...over,
  };
}

export function taskFixture(over: Record<string, unknown> = {}) {
  return {
    id: "t1", title: "Logs analysieren", description: "", category: "log_analysis", risk_level: "medium", complexity: null,
    priority: "normal", status: "in_review", status_reason: null, created_by_kind: "user", created_by_id: null,
    responsible_agent_id: "a1", parent_id: null, project_id: null, progress: null, result: "Ursache: Timeout", created_at: now,
    updated_at: now, started_at: now, completed_at: null, version: 4, depends_on: [], assignments: [], checks: [], attempts: 0, round_attempts: 0,
    max_run_attempts: 3, ...over,
  };
}
