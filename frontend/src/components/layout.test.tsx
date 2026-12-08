import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { mockFetch, renderAt } from "../test/helpers";
import { Layout } from "./Layout";

// Künstliche Testdaten im Format der Backend-API.
const health = { status: "ok", version: "0.11.0", schema_revision: "0006", websocket_subscribers: 1 };
const approval = {
  id: "ap1", task_id: "t1", action: "worktree.merge", status: "pending", requested_by_kind: "orchestrator",
  requested_by_id: null, reason: "geprüft", decision_note: null, result: null, created_at: "2026-12-08T09:00:00Z", decided_at: null,
};

function renderLayout() {
  renderAt(
    "/",
    "/*",
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<p>Inhalt</p>} />
      </Route>
    </Routes>,
  );
}

describe("Layout", () => {
  it("zeigt offene Freigaben an den Aufgaben und keinen Beenden-Knopf im Browserbetrieb", async () => {
    mockFetch({ "/api/health": health, "/api/approvals?pending_only=true": [approval], "/api/claude/accounts": { profiles: [] } });
    renderLayout();
    expect(await screen.findByText("Freigaben warten")).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Hauptnavigation" });
    expect(within(nav).getByRole("link", { name: /Aufgaben/ })).toHaveTextContent("1");
    expect(screen.queryByText(/Command Center beenden/)).not.toBeInTheDocument();
  });

  it("Desktop-App: Beenden mit Rückfrage", async () => {
    const f = mockFetch({
      "/api/health": { ...health, desktop: true },
      "/api/approvals?pending_only=true": [],
      "/api/claude/accounts": { profiles: [] },
      "POST /api/system/shutdown": { message: "Command Center wird beendet." },
    });
    renderLayout();
    await userEvent.click(await screen.findByRole("button", { name: /Command Center beenden/ }));
    expect(screen.getByText(/Laufende Läufe werden abgebrochen/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Beenden" }));
    await waitFor(() => expect(screen.getByText(/Beendet – dieses Fenster/)).toBeInTheDocument());
    expect(f.mock.calls.some((c) => String(c[0]) === "/api/system/shutdown" && c[1]?.method === "POST")).toBe(true);
  });
});
