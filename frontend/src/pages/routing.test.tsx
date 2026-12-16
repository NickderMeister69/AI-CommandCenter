import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockFetch, renderAt } from "../test/helpers";
import { Routing } from "./Routing";

// Künstliche Testdaten im Format von GET /api/routing-decisions.
const decision = (over: object = {}) => ({
  id: "d1", session_id: "s-123", agent_id: "a1", category: "log_analysis", risk_level: "low", complexity: "simple",
  parts: 1, open_questions: 0, decision: "delegate", reason: "Qwen lokal ist für Log-Analyse freigegeben.",
  required_level: "review", model_hint: "local", escalation_reasons: [], agent: "Qwen lokal",
  created_at: "2026-12-16T09:00:00+00:00", ...over,
});

describe("Routing", () => {
  it("zeigt Entscheidung, Agent, Modell, Begründung und Eskalation", async () => {
    mockFetch({
      "/api/routing-decisions": [
        decision(),
        decision({ id: "d2", decision: "self", agent: null, agent_id: null, model_hint: "opus", risk_level: "high",
          reason: "Kein freigegebener Agent.", escalation_reasons: ["Architekturentscheidung"] }),
      ],
    });
    renderAt("/routing", "/routing", <Routing />);
    expect(await screen.findByText("Qwen lokal ist für Log-Analyse freigegeben.")).toBeInTheDocument();
    expect(screen.getByText("Delegieren")).toBeInTheDocument();
    expect(screen.getByText("Selbst (Fallback)")).toBeInTheDocument();
    expect(screen.getByText("Modell: Opus")).toBeInTheDocument();
    expect(screen.getByText("Eskalation: Architekturentscheidung")).toBeInTheDocument();
    expect(screen.getByText("– keiner geeignet –")).toBeInTheDocument();
    expect(screen.getAllByText("s-123")).toHaveLength(2);
  });

  it("zeigt den leeren Zustand", async () => {
    mockFetch({ "/api/routing-decisions": [] });
    renderAt("/routing", "/routing", <Routing />);
    expect(await screen.findByText(/Noch keine Routing-Entscheidungen/)).toBeInTheDocument();
  });

  it("zeigt einen Fehler statt leerer Liste", async () => {
    mockFetch({});
    renderAt("/routing", "/routing", <Routing />);
    expect(await screen.findByText(/kein Mock für GET \/api\/routing-decisions/)).toBeInTheDocument();
    expect(screen.queryByText(/Noch keine Routing-Entscheidungen/)).not.toBeInTheDocument();
  });

  it("filtert nach Session", async () => {
    const f = mockFetch({
      "/api/routing-decisions": [decision()],
      "/api/routing-decisions?session_id=s%201": [],
    });
    renderAt("/routing", "/routing", <Routing />);
    await screen.findByText("Delegieren");
    await userEvent.type(screen.getByLabelText("Nach Session filtern"), "s 1");
    await userEvent.click(screen.getByRole("button", { name: "Filtern" }));
    await waitFor(() =>
      expect(f.mock.calls.some((c) => String(c[0]) === "/api/routing-decisions?session_id=s%201")).toBe(true),
    );
    expect(await screen.findByText(/Noch keine Routing-Entscheidungen/)).toBeInTheDocument();
  });
});
