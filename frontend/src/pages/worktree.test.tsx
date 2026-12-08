import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockFetch, renderAt, taskFixture } from "../test/helpers";
import { WorktreePanel } from "./WorktreePanel";

// Künstliche Testdaten im Format der Backend-API.
const wt = {
  branch: "aicc/logs-1234abcd", path: "C:\\data\\worktrees\\t1", workdir: "C:\\data\\worktrees\\t1",
  base_commit: "abc", status: "active", created_at: "2026-12-08T09:00:00+00:00", closed_at: null,
  uncommitted: [{ path: "app.txt", state: "geändert" }, { path: "neu.txt", state: "neu" }],
  commits: [], diffstat: "", target_branch: "main", problem: null,
};
const pending = {
  id: "ap1", task_id: "t1", action: "worktree.merge", status: "pending", requested_by_kind: "orchestrator",
  requested_by_id: "claude-code", reason: "Ergebnis geprüft", decision_note: null, result: null,
  created_at: "2026-12-08T09:05:00+00:00", decided_at: null,
};

describe("Arbeitsbereich und Freigaben", () => {
  it("zeigt Änderungen und lässt Claude-Code-Anfragen nur durch dich freigeben", async () => {
    const f = mockFetch({
      "/api/tasks/t1/worktree": wt,
      "/api/approvals?task_id=t1": [pending],
      "POST /api/approvals/ap1/decide": { ...pending, status: "approved", result: "1 Commit(s) übernommen." },
      "/api/tasks/t1/worktree/diff": { text: "+vom Agenten" },
    });
    renderAt("/tasks/t1", "/tasks/:id", <WorktreePanel task={taskFixture({ status: "succeeded" }) as never} />);
    expect(await screen.findByText("aicc/logs-1234abcd")).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Geänderte Dateien" })).toHaveTextContent("neu neu.txt");
    expect(screen.getByText(/angefragt von Claude Code/)).toBeInTheDocument();
    // Solange eine Anfrage offen ist, keine zweite
    expect(screen.queryByRole("button", { name: "Übernehmen anfragen" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Änderungen anzeigen" }));
    expect(await screen.findByLabelText("Änderungen (Diff)")).toHaveTextContent("+vom Agenten");
    await userEvent.click(screen.getByRole("button", { name: "Freigeben" }));
    await waitFor(() =>
      expect(f.mock.calls.some((c) => String(c[0]) === "/api/approvals/ap1/decide" && c[1]?.method === "POST")).toBe(true),
    );
    const call = f.mock.calls.find((c) => String(c[0]) === "/api/approvals/ap1/decide");
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ approve: true, note: null });
  });

  it("Übernehmen erst nach erfolgreichem Abschluss", async () => {
    mockFetch({ "/api/tasks/t1/worktree": wt, "/api/approvals?task_id=t1": [] });
    renderAt("/tasks/t1", "/tasks/:id", <WorktreePanel task={taskFixture({ status: "in_review" }) as never} />);
    expect(await screen.findByRole("button", { name: "Übernehmen anfragen" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Verwerfen anfragen" })).toBeEnabled();
  });

  it("erklärt, wann es keinen Arbeitsbereich gibt", async () => {
    mockFetch({ "/api/tasks/t1/worktree": null, "/api/approvals?task_id=t1": [] });
    renderAt("/tasks/t1", "/tasks/:id", <WorktreePanel task={taskFixture() as never} />);
    expect(await screen.findByText(/Kein eigener Arbeitsbereich/)).toBeInTheDocument();
  });
});
