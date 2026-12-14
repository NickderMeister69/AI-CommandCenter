import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Project } from "../api/types";
import { mockFetch, renderAt } from "../test/helpers";
import { Projects } from "./Projects";

const project = (over: Partial<Project> = {}): Project => ({
  id: "p1",
  name: "Demo",
  path: "C:\\Arbeit\\demo",
  description: "",
  check_commands: [],
  use_worktrees: true,
  status: "active",
  repo_url: null,
  paths: [{ id: 1, path: "C:\\Arbeit\\demo", is_primary: true, created_at: "2026-12-14T08:00:00Z" }],
  created_at: "2026-12-14T08:00:00Z",
  updated_at: "2026-12-14T08:00:00Z",
  ...over,
});

describe("Projekte (ADR 0029)", () => {
  it("zeigt standardmäßig nur aktive Projekte und archivierte über den Filter", async () => {
    mockFetch({ "/api/projects": [project(), project({ id: "p2", name: "Alt", status: "archived" })] });
    renderAt("/projects", "/projects", <Projects />);
    expect(await screen.findByText("Demo")).toBeInTheDocument();
    expect(screen.queryByText("Alt")).not.toBeInTheDocument();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Projektstatus" }), "archived");
    expect(await screen.findByText("Alt")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reaktivieren" })).toBeInTheDocument();
  });

  it("bietet bei Arbeitsprojekten des Benchmarks kein Reaktivieren an", async () => {
    mockFetch({
      "/api/projects": [
        project({ status: "archived" }),
        project({ id: "p2", name: "Benchmark x", status: "archived", benchmark: true }),
      ],
    });
    renderAt("/projects", "/projects", <Projects />);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Projektstatus" }), "archived");
    expect(await screen.findByText("Benchmark x")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Reaktivieren" })).toHaveLength(1);
  });

  it("archiviert ein Projekt über die API", async () => {
    const f = mockFetch({
      "/api/projects": [project()],
      "POST /api/projects/p1/archive": project({ status: "archived" }),
    });
    renderAt("/projects", "/projects", <Projects />);
    await userEvent.click(await screen.findByRole("button", { name: "Archivieren" }));
    await waitFor(() => expect(f.mock.calls.some((c) => String(c[0]).endsWith("/api/projects/p1/archive"))).toBe(true));
  });

  it("fügt einen weiteren Ordner hinzu", async () => {
    const f = mockFetch({
      "/api/projects": [project()],
      "POST /api/projects/p1/paths": project(),
    });
    renderAt("/projects", "/projects", <Projects />);
    await userEvent.click(await screen.findByRole("button", { name: "Bearbeiten" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Weiterer Ordner" }), "D:\\Daten\\demo-assets");
    await userEvent.click(screen.getByRole("button", { name: "+ Ordner" }));
    await waitFor(() => expect(f.mock.calls.some((c) => c[1]?.method === "POST")).toBe(true));
    const call = f.mock.calls.find((c) => c[1]?.method === "POST");
    expect(String(call?.[0])).toMatch(/\/api\/projects\/p1\/paths$/);
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ path: "D:\\Daten\\demo-assets" });
  });
});
