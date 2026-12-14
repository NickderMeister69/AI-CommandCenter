import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { agentFixture, mockFetch, renderAt, taskFixture } from "../test/helpers";
import { TaskDetail } from "./TaskDetail";
import { Tasks } from "./Tasks";

// Aufgabenkomplexität (ADR 0031, Migration 0014): nicht eingestuft = komplex, gespeichert wird nur per Klick.
const detailRoutes = (task: Record<string, unknown>) => ({
  "/api/tasks/t1": taskFixture(task),
  "/api/agents": [agentFixture()],
  "/api/events?task_id=t1&limit=200": [],
  "/api/tasks/t1/messages": [],
  "/api/tasks/t1/gate": { passed: true, reasons: [] },
  "/api/tasks/t1/runs": [],
  "/api/projects": [],
});

const bodiesOf = (f: ReturnType<typeof mockFetch>, method: string, url: string) =>
  f.mock.calls
    .filter((c) => String(c[0]) === url && c[1]?.method === method)
    .map((c) => JSON.parse(String(c[1]?.body)) as Record<string, unknown>);

describe("Aufgabenkomplexität", () => {
  it("zeigt nicht eingestufte Aufgaben als komplex mit Hinweis und speichert nichts beim Anzeigen", async () => {
    const f = mockFetch(detailRoutes({ complexity: null }));
    renderAt("/tasks/t1", "/tasks/:id", <TaskDetail />);
    expect(await screen.findByText(/nicht eingestuft – gilt bei Freigaben als komplex/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Komplexität speichern" })).toBeDisabled();
    expect(bodiesOf(f, "PATCH", "/api/tasks/t1")).toEqual([]);
  });

  it("speichert eine Einstufung erst per Klick, mit Versionsprüfung", async () => {
    const f = mockFetch({ ...detailRoutes({ complexity: null }), "PATCH /api/tasks/t1": taskFixture({ complexity: "simple" }) });
    renderAt("/tasks/t1", "/tasks/:id", <TaskDetail />);
    await userEvent.selectOptions(await screen.findByLabelText("Komplexität"), "simple");
    expect(bodiesOf(f, "PATCH", "/api/tasks/t1")).toEqual([]);
    await userEvent.click(screen.getByRole("button", { name: "Komplexität speichern" }));
    await waitFor(() => expect(bodiesOf(f, "PATCH", "/api/tasks/t1")).toEqual([{ complexity: "simple", expected_version: 4 }]));
  });

  it("zeigt eine gespeicherte Einstufung ohne Hinweis", async () => {
    mockFetch(detailRoutes({ complexity: "normal" }));
    renderAt("/tasks/t1", "/tasks/:id", <TaskDetail />);
    await screen.findByText("Logs analysieren");
    expect(screen.queryByText(/nicht eingestuft – gilt/)).not.toBeInTheDocument();
  });

  it("sendet beim Anlegen die gewählte Komplexität, ohne Auswahl null", async () => {
    const f = mockFetch({
      "/api/tasks": [],
      "/api/agents": [],
      "/api/projects": [],
      "POST /api/tasks": () => ({ status: 201, body: taskFixture() }),
    });
    renderAt("/tasks", "/tasks", <Tasks />);
    const title = await screen.findByLabelText("Titel");
    await userEvent.type(title, "A");
    await userEvent.click(screen.getByRole("button", { name: "Aufgabe anlegen" }));
    await waitFor(() => expect(bodiesOf(f, "POST", "/api/tasks")[0]?.complexity).toBeNull());
  });

  it("sendet eine ausdrücklich gewählte Komplexität", async () => {
    const f = mockFetch({
      "/api/tasks": [],
      "/api/agents": [],
      "/api/projects": [],
      "POST /api/tasks": () => ({ status: 201, body: taskFixture() }),
    });
    renderAt("/tasks", "/tasks", <Tasks />);
    await userEvent.type(await screen.findByLabelText("Titel"), "B");
    await userEvent.selectOptions(screen.getByLabelText(/^Komplexität/), "complex");
    await userEvent.click(screen.getByRole("button", { name: "Aufgabe anlegen" }));
    await waitFor(() => expect(bodiesOf(f, "POST", "/api/tasks")[0]?.complexity).toBe("complex"));
  });
});
