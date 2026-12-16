import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { agentFixture, mockFetch, renderAt, taskFixture } from "../test/helpers";
import { Projects } from "./Projects";
import { TaskDetail } from "./TaskDetail";

const run = {
  id: "r1", task_id: "t1", agent_id: "a1", status: "succeeded", started_by_kind: "user",
  working_directory: "C:\\proj", command: ["python", "agent.py", "< Aufgabenbeschreibung über stdin"],
  pid: 4711, exit_code: 0, error: null, output_lines: 2, created_at: "2026-12-08T08:00:00+00:00",
  started_at: "2026-12-08T08:00:00+00:00", ended_at: "2026-12-08T08:00:05+00:00",
  failure_kind: null, retry_of: null, attempt: null, retry_skipped_reason: null,
};

function routes(over: Record<string, unknown> = {}) {
  return {
    "/api/tasks/t1": taskFixture({ status: "assigned", project_id: null }),
    "/api/agents": [agentFixture()],
    "/api/projects": [],
    "/api/events?task_id=t1&limit=200": [],
    "/api/tasks/t1/messages": [],
    "/api/tasks/t1/gate": { passed: false, reasons: [] },
    "/api/tasks/t1/runs": [],
    ...over,
  };
}

describe("Läufe", () => {
  it("erklärt, warum kein Lauf gestartet werden kann", async () => {
    mockFetch(routes());
    renderAt("/tasks/t1", "/tasks/:id", <TaskDetail />);
    const start = await screen.findByRole("button", { name: "Lauf starten" });
    expect(start).toBeDisabled();
    expect(screen.getByText(/keinen ausführbaren Adapter/)).toBeInTheDocument();
    expect(screen.getByText(/fehlt die Berechtigung exec.shell/)).toBeInTheDocument();
    expect(screen.getByText(/keinem Projekt/)).toBeInTheDocument();
  });

  it("startet einen Lauf, wenn alle Voraussetzungen erfüllt sind", async () => {
    const f = mockFetch(
      routes({
        "/api/tasks/t1": taskFixture({ status: "assigned", project_id: "p1" }),
        "/api/agents": [agentFixture({ adapter_type: "cli", adapter_implemented: true, permissions: ["exec.shell"] })],
        "POST /api/tasks/t1/runs": { ...run, status: "queued" },
      }),
    );
    renderAt("/tasks/t1", "/tasks/:id", <TaskDetail />);
    const start = await screen.findByRole("button", { name: "Lauf starten" });
    await waitFor(() => expect(start).toBeEnabled());
    await userEvent.click(start);
    await waitFor(() => expect(f.mock.calls.some((c) => c[1]?.method === "POST" && String(c[0]) === "/api/tasks/t1/runs")).toBe(true));
  });

  it("lokales Modell: Lauf ohne Projekt und ohne exec.shell möglich", async () => {
    mockFetch(
      routes({
        "/api/agents": [agentFixture({ adapter_type: "ollama", adapter_implemented: true, permissions: [], name: "Lokal Qwen" })],
        "/api/adapters": [
          { type_name: "ollama", display_name: "Ollama", implemented: true, interface: "HTTP", note: "",
            capabilities: { supports_working_directory: false }, config_help: "", required_permission: null },
        ],
      }),
    );
    renderAt("/tasks/t1", "/tasks/:id", <TaskDetail />);
    const start = await screen.findByRole("button", { name: "Lauf starten" });
    await waitFor(() => expect(start).toBeEnabled());
    expect(screen.queryByText(/keinem Projekt/)).not.toBeInTheDocument();
    expect(screen.queryByText(/exec.shell/)).not.toBeInTheDocument();
  });

  it("zeigt Ausgabe und Exitcode eines Laufs aus dem Protokoll", async () => {
    mockFetch(
      routes({
        "/api/tasks/t1/runs": [run],
        "/api/runs/r1/log?tail=1000": { run_id: "r1", lines: ["Analyse läuft", "Ursache: Timeout"], total_lines: 2, truncated: false },
      }),
    );
    renderAt("/tasks/t1", "/tasks/:id", <TaskDetail />);
    const out = await screen.findByLabelText("Ausgabe des Laufs");
    await waitFor(() => expect(out).toHaveTextContent("Ursache: Timeout"));
    expect(screen.getByText("Exitcode 0")).toBeInTheDocument();
    expect(screen.getByText("beendet (Exitcode 0)")).toBeInTheDocument();
  });
});

describe("Project Hub", () => {
  it("sendet Prüfbefehle als Argumentliste", async () => {
    const f = mockFetch({
      "/api/projects": [],
      "POST /api/projects": { id: "p1" },
    });
    renderAt("/projects", "/projects", <Projects />);
    await screen.findByText(/Noch keine Projekte/);
    await userEvent.type(screen.getByLabelText("Name"), "Demo");
    await userEvent.type(screen.getByLabelText(/Arbeitsordner/), "C:\\proj");
    await userEvent.type(screen.getByLabelText("Name der Prüfung"), "pytest");
    await userEvent.type(screen.getByLabelText("Befehl"), 'uv run pytest -k "nicht langsam"');
    await userEvent.click(screen.getByRole("button", { name: "Projekt anlegen" }));
    await waitFor(() => expect(f.mock.calls.some((c) => c[1]?.method === "POST")).toBe(true));
    const call = f.mock.calls.find((c) => c[1]?.method === "POST");
    const body = JSON.parse(String(call?.[1]?.body));
    expect(body.check_commands[0].command).toEqual(["uv", "run", "pytest", "-k", "nicht langsam"]);
    expect(body.path).toBe("C:\\proj");
  });

  it("zeigt Versuche, Fehlerklasse, Wiederholung und Grund für ausgelassene Wiederholung", async () => {
    const first = { ...run, id: "r1aaaaaaaa", status: "failed", exit_code: 1, failure_kind: "exit_nonzero", attempt: 1,
      error: "Exitcode 1" };
    const retry = { ...run, id: "r2", status: "timed_out", exit_code: null, failure_kind: "timed_out", attempt: 2,
      retry_of: "r1aaaaaaaa", retry_skipped_reason: "Zeitlimit: keine automatische Wiederholung", error: "Zeitlimit" };
    mockFetch(
      routes({
        "/api/tasks/t1": taskFixture({ status: "assigned", attempts: 2, round_attempts: 2, max_run_attempts: 3 }),
        "/api/agents": [agentFixture({ model: "qwen3:8b" })],
        "/api/tasks/t1/runs": [retry, first],
        "/api/runs/r2/log?tail=1000": { run_id: "r2", lines: [], total_lines: 0, truncated: false },
      }),
    );
    renderAt("/tasks/t1", "/tasks/:id", <TaskDetail />);
    expect(await screen.findByText("Versuche dieser Runde: 2/3 · insgesamt 2")).toBeInTheDocument();
    expect(screen.getByText("Versuch 2/3")).toBeInTheDocument();
    expect(screen.getByText("Versuch 1/3")).toBeInTheDocument();
    expect(screen.getByText("Wiederholung von r1aaaaaa")).toBeInTheDocument();
    expect(screen.getByText(/Wiederholung nicht gestartet: Zeitlimit/)).toBeInTheDocument();
    expect(screen.getByText(/aktuelles Modell des Agenten: qwen3:8b/)).toBeInTheDocument();
  });

  it("alter Lauf ohne Versuchsdaten zeigt keine Versuchsangaben", async () => {
    mockFetch(
      routes({
        "/api/tasks/t1/runs": [run],
        "/api/runs/r1/log?tail=1000": { run_id: "r1", lines: [], total_lines: 0, truncated: false },
      }),
    );
    renderAt("/tasks/t1", "/tasks/:id", <TaskDetail />);
    await screen.findByLabelText("Ausgabe des Laufs");
    expect(screen.queryByText(/^Versuch \d/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Wiederholung/)).not.toBeInTheDocument();
  });
});
