import { screen, waitFor, within } from "@testing-library/react";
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

  describe("Detailansicht", () => {
    const session = (delegations: object[] = []) => ({ session_id: "s-123", delegations });
    const openCard = async () => {
      renderAt("/routing", "/routing", <Routing />);
      const card = await screen.findByRole("button", { name: /Details öffnen/ });
      await userEvent.click(card);
      return card;
    };

    it("öffnet per Klick, zeigt alle Felder und schließt per Button", async () => {
      mockFetch({ "/api/routing-decisions": [decision()], "/api/observe/sessions/s-123": session() });
      const card = await openCard();
      const dlg = await screen.findByRole("dialog", { name: /Routing-Entscheidung/ });
      expect(dlg).toHaveAttribute("aria-modal", "true");
      expect(within(dlg).getByText("d1")).toBeInTheDocument();
      expect(within(dlg).getByText("a1")).toBeInTheDocument();
      expect(within(dlg).getByText("Keine.")).toBeInTheDocument();
      await userEvent.click(within(dlg).getByRole("button", { name: "Schließen" }));
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      expect(card).toHaveFocus();
    });

    it("öffnet per Tastatur und schließt mit Escape", async () => {
      mockFetch({ "/api/routing-decisions": [decision()], "/api/observe/sessions/s-123": session() });
      renderAt("/routing", "/routing", <Routing />);
      await screen.findByRole("button", { name: /Details öffnen/ });
      await userEvent.tab();
      await userEvent.tab(); // Filter-Feld, "Filtern", dann Karte
      await userEvent.tab();
      await userEvent.keyboard("{Enter}");
      expect(await screen.findByRole("dialog")).toBeInTheDocument();
      await userEvent.keyboard("{Escape}");
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    it("schließt per Klick auf den Hintergrund", async () => {
      mockFetch({ "/api/routing-decisions": [decision()], "/api/observe/sessions/s-123": session() });
      await openCard();
      const dlg = await screen.findByRole("dialog");
      await userEvent.click(dlg.parentElement as HTMLElement);
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    it("sagt klar, dass keine Aufgabe zugeordnet ist, und erfindet keinen Button", async () => {
      mockFetch({ "/api/routing-decisions": [decision()], "/api/observe/sessions/s-123": session() });
      await openCard();
      expect(await screen.findByText(/Keine Aufgabe dieser Entscheidung zugeordnet/)).toBeInTheDocument();
      expect(screen.queryByRole("link", { name: "Aufgabe öffnen" })).not.toBeInTheDocument();
    });

    it("verlinkt Aufgaben der Session, als Session-Aufgaben gekennzeichnet", async () => {
      mockFetch({
        "/api/routing-decisions": [decision()],
        "/api/observe/sessions/s-123": session([{ agent_id: "a1", task_id: "t-77", created_at: "2026-12-16T09:01:00+00:00" }]),
      });
      await openCard();
      const link = await screen.findByRole("link", { name: "Aufgabe öffnen" });
      expect(link).toHaveAttribute("href", "/tasks/t-77");
      expect(screen.getByText(/derselben Session delegiert/)).toBeInTheDocument();
    });

    it("ohne Session: kein Abruf, klarer Hinweis", async () => {
      const f = mockFetch({ "/api/routing-decisions": [decision({ session_id: null })] });
      await openCard();
      expect(await screen.findByText(/Keine Session erfasst/)).toBeInTheDocument();
      expect(f.mock.calls.some((c) => String(c[0]).includes("/api/observe/sessions"))).toBe(false);
    });

    it("zeigt einen Fehler beim Laden der Session-Aufgaben", async () => {
      mockFetch({ "/api/routing-decisions": [decision()] });
      await openCard();
      expect(await screen.findByRole("alert")).toBeInTheDocument();
      expect(screen.queryByRole("link", { name: "Aufgabe öffnen" })).not.toBeInTheDocument();
    });
  });
});
