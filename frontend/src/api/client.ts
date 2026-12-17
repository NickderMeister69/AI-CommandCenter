import type {
  NetworkStats,
  AgentProfile,
  BenchmarkRun,
  BenchmarkTask,
  ReleaseLevel,
  AdapterType,
  Approval,
  ApprovalAction,
  Worktree,
  OllamaModel,
  Agent,
  AiccEvent,
  AssignmentRole,
  CheckDefinition,
  CheckKind,
  CheckStatus,
  ClaudeAccounts,
  Gate,
  Health,
  Message,
  MessageType,
  ObservedSession,
  ObservedSessionDetail,
  Project,
  QualityCheck,
  RecipientKind,
  RiskLevel,
  RoutingDecision,
  TaskComplexity,
  Run,
  RunLog,
  Task,
  TaskCategory,
  TaskDetail,
  TaskPriority,
  TaskStatus,
  UsageOverview,
  UsageSummaryRow,
} from "./types";

/** Fehler des Backends inkl. fachlicher Begründungen (z. B. Qualitätsgate). */
export class ApiError extends Error {
  readonly status: number;
  readonly reasons: string[];

  constructor(status: number, message: string, reasons: string[] = []) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.reasons = reasons;
  }
}

function describeValidation(detail: unknown): string {
  // FastAPI-Validierungsfehler: [{loc: [...], msg: "..."}]
  if (Array.isArray(detail)) {
    return detail
      .map((d: { loc?: unknown[]; msg?: string }) => {
        const field = Array.isArray(d.loc) ? d.loc.filter((p) => p !== "body").join(".") : "";
        return field ? `${field}: ${d.msg ?? ""}` : (d.msg ?? "");
      })
      .join("; ");
  }
  return typeof detail === "string" ? detail : "Unbekannter Fehler";
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      ...init,
      // X-AICC-Client: Pflicht für schreibende Anfragen (Schutz vor fremden Webseiten, siehe backend/aicc/api/security.py)
      headers: { "Content-Type": "application/json", "X-AICC-Client": "web", ...(init?.headers ?? {}) },
    });
  } catch {
    throw new ApiError(0, "Backend nicht erreichbar. Läuft es auf 127.0.0.1:8765?");
  }
  if (!res.ok) {
    let body: { detail?: unknown; reasons?: unknown } = {};
    try {
      body = (await res.json()) as typeof body;
    } catch {
      // Antwort ohne JSON – Statuscode genügt
    }
    const reasons = Array.isArray(body.reasons) ? body.reasons.map(String) : [];
    throw new ApiError(res.status, describeValidation(body.detail) || `HTTP ${res.status}`, reasons);
  }
  return (await res.json()) as T;
}

const post = <T>(path: string, body: unknown) => request<T>(path, { method: "POST", body: JSON.stringify(body) });
const patch = <T>(path: string, body: unknown) => request<T>(path, { method: "PATCH", body: JSON.stringify(body) });

export interface AgentCreate {
  name: string;
  provider: string;
  model?: string | null;
  adapter_type: string;
  kind: "local" | "external";
  capabilities?: string[];
  permissions?: string[];
  config?: Record<string, unknown>;
}

export interface ProjectCreate {
  name: string;
  path: string;
  description?: string;
  check_commands?: CheckDefinition[];
  use_worktrees?: boolean;
  repo_url?: string | null;
}

export interface TaskCreate {
  title: string;
  description?: string;
  category: TaskCategory;
  risk_level?: RiskLevel;
  complexity?: TaskComplexity | null;
  priority?: TaskPriority;
  project_id?: string | null;
  depends_on?: string[];
}

export const api = {
  health: () => request<Health>("/api/health"),
  shutdown: () => post<{ message: string }>("/api/system/shutdown", {}),
  adapters: () => request<AdapterType[]>("/api/adapters"),
  worktree: (taskId: string) => request<Worktree | null>(`/api/tasks/${taskId}/worktree`),
  worktreeDiff: (taskId: string) => request<{ text: string }>(`/api/tasks/${taskId}/worktree/diff`),
  approvals: (params: { task_id?: string; pending_only?: boolean } = {}) => {
    const q = new URLSearchParams();
    if (params.task_id) q.set("task_id", params.task_id);
    if (params.pending_only) q.set("pending_only", "true");
    const qs = q.toString();
    return request<Approval[]>(`/api/approvals${qs ? `?${qs}` : ""}`);
  },
  requestApproval: (taskId: string, action: ApprovalAction, reason: string) =>
    post<Approval>(`/api/tasks/${taskId}/approvals`, { action, reason }),
  decideApproval: (id: string, approve: boolean, note: string | null) =>
    post<Approval>(`/api/approvals/${id}/decide`, { approve, note }),
  ollamaModels: () => request<OllamaModel[]>("/api/adapters/ollama/models"),

  agents: () => request<Agent[]>("/api/agents"),
  createAgent: (body: AgentCreate) => post<Agent>("/api/agents", body),
  setAgentEnabled: (id: string, enabled: boolean) =>
    post<Agent>(`/api/agents/${id}/${enabled ? "enable" : "disable"}`, {}),
  checkAgentHealth: (id: string) => post<Agent>(`/api/agents/${id}/health`, {}),
  deleteAgent: (id: string) => request<{ message: string }>(`/api/agents/${id}`, { method: "DELETE" }),

  benchmarkTasks: () => request<BenchmarkTask[]>("/api/benchmark/tasks"),
  benchmarkRuns: () => request<BenchmarkRun[]>("/api/benchmark/runs"),
  benchmarkProfiles: () => request<AgentProfile[]>("/api/benchmark/profiles"),
  routingDecisions: (sessionId = "") =>
    request<RoutingDecision[]>(`/api/routing-decisions${sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : ""}`),
  startBenchmark: (body: { agent_id: string; category?: TaskCategory | null; repeat: number }) =>
    post<{ queued: number }>("/api/benchmark/runs", body),
  setLevel: (agentId: string, category: TaskCategory, level: ReleaseLevel, reason: string) =>
    request<{ message: string }>(`/api/agents/${agentId}/levels/${category}`, {
      method: "PUT",
      body: JSON.stringify({ level, reason }),
    }),
  resetLevel: (agentId: string, category: TaskCategory) =>
    request<{ message: string }>(`/api/agents/${agentId}/levels/${category}`, { method: "DELETE" }),

  projects: () => request<Project[]>("/api/projects"),
  createProject: (body: ProjectCreate) => post<Project>("/api/projects", body),
  updateProject: (id: string, body: Partial<Omit<ProjectCreate, "name">>) => patch<Project>(`/api/projects/${id}`, body),
  addProjectPath: (id: string, path: string) => post<Project>(`/api/projects/${id}/paths`, { path }),
  removeProjectPath: (id: string, pathId: number) =>
    request<Project>(`/api/projects/${id}/paths/${pathId}`, { method: "DELETE" }),
  archiveProject: (id: string) => post<Project>(`/api/projects/${id}/archive`, {}),
  reactivateProject: (id: string) => post<Project>(`/api/projects/${id}/reactivate`, {}),

  runs: (taskId: string) => request<Run[]>(`/api/tasks/${taskId}/runs`),
  startRun: (taskId: string) => post<Run>(`/api/tasks/${taskId}/runs`, {}),
  cancelRun: (runId: string) => post<Run>(`/api/runs/${runId}/cancel`, {}),
  runLog: (runId: string, tail = 500) => request<RunLog>(`/api/runs/${runId}/log?tail=${tail}`),
  runChecks: (taskId: string) => post<QualityCheck[]>(`/api/tasks/${taskId}/checks/run`, {}),

  tasks: (status?: TaskStatus) => request<Task[]>(`/api/tasks${status ? `?status=${status}` : ""}`),
  task: (id: string) => request<TaskDetail>(`/api/tasks/${id}`),
  createTask: (body: TaskCreate) => post<TaskDetail>("/api/tasks", body),
  updateTask: (id: string, body: Partial<TaskCreate> & { progress?: number | null; expected_version: number }) =>
    patch<TaskDetail>(`/api/tasks/${id}`, body),
  transition: (id: string, to: TaskStatus, expectedVersion: number, reason?: string) =>
    post<TaskDetail>(`/api/tasks/${id}/transition`, { to, reason: reason || null, expected_version: expectedVersion }),
  assign: (id: string, agentId: string, role: AssignmentRole, reason: string) =>
    post<TaskDetail>(`/api/tasks/${id}/assignments`, { agent_id: agentId, role, reason }),
  submitResult: (id: string, result: string, expectedVersion: number) =>
    post<TaskDetail>(`/api/tasks/${id}/result`, { result, expected_version: expectedVersion }),
  gate: (id: string) => request<Gate>(`/api/tasks/${id}/gate`),
  addCheck: (id: string, name: string, kind: CheckKind, required: boolean) =>
    post<QualityCheck>(`/api/tasks/${id}/checks`, { name, kind, required }),
  reportCheck: (checkId: number, status: CheckStatus, details?: string) =>
    post<QualityCheck>(`/api/checks/${checkId}/report`, { status, details: details || null }),

  messages: (taskId: string) => request<Message[]>(`/api/tasks/${taskId}/messages`),
  postMessage: (
    taskId: string,
    body: { recipient_kind: RecipientKind; recipient_agent_id?: string | null; message_type: MessageType; content: string },
  ) => post<Message>(`/api/tasks/${taskId}/messages`, body),

  events: (params: { after_id?: number; task_id?: string; agent_id?: string; limit?: number } = {}) => {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v !== undefined) q.set(k, String(v));
    const qs = q.toString();
    return request<AiccEvent[]>(`/api/events${qs ? `?${qs}` : ""}`);
  },
  usageSummary: () => request<UsageSummaryRow[]>("/api/usage/summary"),

  observedSessions: (activeOnly = false) =>
    request<ObservedSession[]>(`/api/observe/sessions${activeOnly ? "?active_only=true" : ""}`),
  observedSession: (id: string) => request<ObservedSessionDetail>(`/api/observe/sessions/${encodeURIComponent(id)}`),
  networkStats: () => request<NetworkStats>("/api/network/stats"),
  observedUsage: (days = 7) => request<UsageOverview>(`/api/observe/usage?days=${days}`),

  claudeAccounts: (refresh = false) => request<ClaudeAccounts>(`/api/claude/accounts${refresh ? "?refresh=true" : ""}`),
  createClaudeProfile: (body: { label: string; config_dir: string | null; capture: "full" | "metadata" }) =>
    post<ClaudeAccounts>("/api/claude/profiles", body),
  deleteClaudeProfile: (id: number) => request<ClaudeAccounts>(`/api/claude/profiles/${id}`, { method: "DELETE" }),
  activateClaudeProfile: (id: number) => post<ClaudeAccounts>(`/api/claude/profiles/${id}/activate`, {}),
  launchClaudeProfile: (id: number, cwd: string | null = null) =>
    post<{ message: string }>(`/api/claude/profiles/${id}/launch`, { cwd }),
  setupClaudeProfile: (id: number, mcp = true) =>
    post<{ message: string }>(`/api/claude/profiles/${id}/setup?mcp_on=${mcp}`, {}),
  teardownClaudeProfile: (id: number) => post<{ message: string }>(`/api/claude/profiles/${id}/teardown`, {}),
};
