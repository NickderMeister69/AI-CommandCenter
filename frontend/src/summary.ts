import type { Agent, Task } from "./api/types";

/** Kennzahlen für das Dashboard – ausschließlich aus Backend-Daten. */
export function summarize(agents: Agent[], tasks: Task[]) {
  const active = agents.filter((a) => a.enabled && !["offline", "stopped"].includes(a.status)).length;
  const running = tasks.filter((t) => t.status === "in_progress" || t.status === "in_review").length;
  const waiting = tasks.filter((t) => ["new", "planned", "waiting", "assigned"].includes(t.status)).length;
  const problems = tasks.filter((t) => t.status === "blocked" || t.status === "failed").length;
  const agentErrors = agents.filter((a) => a.status === "error").length;
  return { active, running, waiting, problems, agentErrors };
}
