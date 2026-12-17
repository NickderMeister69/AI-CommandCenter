// Typen spiegeln backend/aicc/schemas.py. Bei Änderungen dort hier nachziehen.

export type AgentStatus =
  | "offline"
  | "connecting"
  | "ready"
  | "waiting"
  | "busy"
  | "reviewing"
  | "error"
  | "paused"
  | "stopped";

export type TaskStatus =
  | "new"
  | "planned"
  | "waiting"
  | "assigned"
  | "in_progress"
  | "blocked"
  | "in_review"
  | "succeeded"
  | "failed"
  | "cancelled";

export type TaskCategory =
  | "programming"
  | "debugging"
  | "research"
  | "documentation"
  | "log_analysis"
  | "architecture"
  | "testing"
  | "automation"
  | "other";

export type RiskLevel = "low" | "medium" | "high" | "critical";
/** null = nicht eingestuft (Altbestand), gilt bei Freigaben als "complex" (ADR 0031). */
export type TaskComplexity = "simple" | "normal" | "complex";
export type TaskPriority = "low" | "normal" | "high" | "critical";
export type ActorKind = "user" | "orchestrator" | "agent" | "system";
export type RecipientKind = "agent" | "team" | "orchestrator" | "user";
export type MessageType =
  | "instruction"
  | "question"
  | "answer"
  | "finding"
  | "result"
  | "handover"
  | "status"
  | "note";
export type CheckKind = "test" | "build" | "lint" | "typecheck" | "validation" | "security" | "review";
export type CheckStatus = "pending" | "passed" | "failed" | "skipped" | "error";
export type AssignmentRole = "responsible" | "contributor" | "reviewer";
export type RunStatus = "queued" | "running" | "succeeded" | "failed" | "timed_out" | "cancelled" | "interrupted";
export type MeasurementQuality = "measured" | "provider_reported" | "calculated" | "estimated" | "unavailable";

export interface Agent {
  id: string;
  name: string;
  provider: string;
  model: string | null;
  adapter_type: string;
  adapter_implemented: boolean;
  kind: "local" | "external";
  enabled: boolean;
  status: AgentStatus;
  status_reason: string | null;
  capabilities: string[];
  permissions: string[];
  config: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  last_activity_at: string | null;
  current_task_id: string | null;
}

export interface AdapterType {
  type_name: string;
  display_name: string;
  implemented: boolean;
  interface: string;
  note: string;
  capabilities: Record<string, boolean>;
  config_help: string;
  /** Berechtigung zum Ausführen (null = keine, z. B. lokales Modell) */
  required_permission?: string | null;
}

export interface OllamaModel {
  name: string;
  size_bytes: number | null;
  family: string | null;
  parameter_size: string | null;
  quantization: string | null;
}

export interface CheckDefinition {
  name: string;
  kind: CheckKind;
  command: string[];
  required: boolean;
  timeout_seconds: number;
}

export interface Project {
  id: string;
  name: string;
  path: string;
  description: string;
  check_commands: CheckDefinition[];
  use_worktrees?: boolean;
  /** ADR 0029; fehlen bei älteren Backends */
  status?: ProjectStatus;
  repo_url?: string | null;
  paths?: ProjectPath[];
  created_at: string;
  updated_at: string;
  /** Arbeitsprojekt des Benchmarks: bleibt archiviert (nicht reaktivierbar) */
  benchmark?: boolean;
}

export type ProjectStatus = "active" | "archived";

export interface ProjectPath {
  id: number;
  path: string;
  is_primary: boolean;
  created_at: string;
}

export interface Worktree {
  branch: string;
  path: string;
  workdir: string;
  base_commit: string;
  status: "active" | "merged" | "discarded";
  created_at: string;
  closed_at: string | null;
  uncommitted: { path: string; state: string }[];
  commits: string[];
  diffstat: string;
  target_branch: string | null;
  problem: string | null;
}

export type ApprovalAction = "worktree.merge" | "worktree.discard";

export interface Approval {
  id: string;
  task_id: string;
  action: ApprovalAction;
  status: "pending" | "approved" | "rejected" | "failed";
  requested_by_kind: ActorKind;
  requested_by_id: string | null;
  reason: string;
  decision_note: string | null;
  result: string | null;
  created_at: string;
  decided_at: string | null;
}

export interface Run {
  id: string;
  task_id: string;
  agent_id: string;
  status: RunStatus;
  started_by_kind: ActorKind;
  working_directory: string;
  command: string[];
  pid: number | null;
  exit_code: number | null;
  error: string | null;
  output_lines: number;
  created_at: string;
  started_at: string | null;
  ended_at: string | null;
  failure_kind: FailureKind | null;
  /** Aus den Ereignissen run.retry / run.retry_skipped abgeleitet (ADR 0028). */
  retry_of: string | null;
  attempt: number | null;
  retry_skipped_reason: string | null;
}

export type FailureKind = "spawn_failed" | "exit_nonzero" | "timed_out" | "interrupted" | "internal_error" | "cancelled";

export type RoutingDecisionKind = "delegate" | "self" | "decompose" | "ask";

export interface RoutingDecision {
  id: string;
  session_id: string | null;
  agent_id: string | null;
  agent: string | null;
  category: TaskCategory;
  risk_level: RiskLevel;
  complexity: "simple" | "normal" | "complex";
  parts: number;
  open_questions: number;
  decision: RoutingDecisionKind;
  reason: string;
  required_level: ReleaseLevel;
  model_hint: "local" | "sonnet" | "opus";
  escalation_reasons: string[];
  created_at: string;
}

export interface RunLog {
  run_id: string;
  lines: string[];
  total_lines: number;
  truncated: boolean;
}

export interface Assignment {
  id: number;
  task_id: string;
  agent_id: string;
  role: AssignmentRole;
  assigned_by_kind: ActorKind;
  assigned_by_id: string | null;
  reason: string;
  created_at: string;
  ended_at: string | null;
}

export interface QualityCheck {
  id: number;
  task_id: string;
  name: string;
  kind: CheckKind;
  required: boolean;
  status: CheckStatus;
  details: string | null;
  reported_by_kind: ActorKind | null;
  reported_by_id: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface Task {
  id: string;
  title: string;
  description: string;
  category: TaskCategory;
  risk_level: RiskLevel;
  complexity: TaskComplexity | null;
  priority: TaskPriority;
  status: TaskStatus;
  status_reason: string | null;
  created_by_kind: ActorKind;
  created_by_id: string | null;
  responsible_agent_id: string | null;
  parent_id: string | null;
  project_id: string | null;
  progress: number | null;
  result: string | null;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  completed_at: string | null;
  version: number;
  depends_on: string[];
}

export interface TaskDetail extends Task {
  assignments: Assignment[];
  checks: QualityCheck[];
  attempts: number;
  round_attempts: number;
  max_run_attempts: number;
}

export interface Gate {
  passed: boolean;
  reasons: string[];
}

export interface Message {
  id: string;
  task_id: string;
  sender_kind: ActorKind;
  sender_agent_id: string | null;
  recipient_kind: RecipientKind;
  recipient_agent_id: string | null;
  message_type: MessageType;
  content: string;
  artifacts: string[];
  status: "stored" | "delivered" | "read" | "failed";
  reply_to_id: string | null;
  created_at: string;
}

export interface AiccEvent {
  id: number;
  created_at: string;
  type: string;
  actor_kind: ActorKind;
  actor_id: string | null;
  task_id: string | null;
  agent_id: string | null;
  data: Record<string, unknown>;
}

export interface UsageValue {
  value: number | null;
  quality: MeasurementQuality;
  missing_records: number;
}

export interface UsageSummaryRow {
  agent_id: string;
  records: number;
  input_tokens: UsageValue;
  output_tokens: UsageValue;
  cost: UsageValue;
  currency: string | null;
  duration_ms: UsageValue;
}

export interface Health {
  status: string;
  version: string;
  schema_revision: string | null;
  websocket_subscribers: number;
  desktop?: boolean;
}

// ------------------------------------------------------------------ Beobachtete Claude-Code-Sitzungen
export type ObservedStatus = "active" | "waiting_user" | "idle" | "ended" | "error";
export type ObservedToolStatus = "running" | "succeeded" | "failed" | "unknown";

/** Auslastung (letzte 60 min) und Durchsatz – nur aus gemessenen Zeiten und Tokens (GET /api/network/stats). */
export interface LoadStats {
  load: number;
  tokens_per_s: number | null;
  tokens_per_s_recent: number | null;
}

export interface AgentLoadStats extends LoadStats {
  runs: number;
  succeeded: number;
  failed: number;
  active: number;
  working_since: string | null;
  input_tokens: number;
  output_tokens: number;
  tokens_measured_runs: number;
  cost: number | null;
  currency: string | null;
}

export interface ObservedLoadStats extends LoadStats {
  api_seconds: number;
}

export interface NetworkStats {
  agents: Record<string, AgentLoadStats>;
  observed: Record<string, ObservedLoadStats>;
}

export interface ObservedAgent {
  agent_id: string;
  agent_type: string;
  status: ObservedStatus;
  tool_count: number;
  current_tool: string | null;
  last_message: string | null;
  started_at: string;
  last_event_at: string;
  ended_at: string | null;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_creation_tokens: number;
  cost_usd_micros: number;
  api_request_count: number;
}

export interface ObservedToolCall {
  id: number;
  agent_id: string;
  tool_use_id: string;
  tool_name: string;
  summary: string | null;
  status: ObservedToolStatus;
  error: string | null;
  duration_ms: number | null;
  started_at: string;
  ended_at: string | null;
}

export interface ObservedDelegation {
  agent_id: string;
  task_id: string;
  created_at: string;
}

/** Abgeleiteter Sitzungszustand (ADR 0025): bei jeder Abfrage berechnet, nicht gespeichert. */
export type SessionPhase = "exists" | "active" | "request" | "inference" | "ended" | "stale";

export interface SessionState {
  phase: SessionPhase;
  /** measured = durch ein Ereignis belegt; estimated = aus Zeit oder fehlenden Ereignissen gefolgert */
  basis: "measured" | "estimated";
  reason: string;
}

export interface ObservedSession {
  id: string;
  /** Abgeleiteter Zustand; fehlt bei älteren Backends */
  state?: SessionState | null;
  /** Name des Projekts, in dessen Ordner die Sitzung läuft; null = nicht zugeordnet */
  project?: string | null;
  project_id?: string | null;
  source: string;
  account_label: string;
  capture: "full" | "metadata";
  cwd: string | null;
  model: string | null;
  permission_mode: string | null;
  title: string | null;
  status: ObservedStatus;
  status_detail: string | null;
  last_prompt: string | null;
  last_message: string | null;
  end_reason: string | null;
  prompt_count: number;
  tool_count: number;
  error_count: number;
  started_at: string;
  last_event_at: string;
  ended_at: string | null;
  /** Angemeldetes Konto laut Telemetrie (user.email), nur bei OAuth-Anmeldung. */
  account_email: string | null;
  claude_version: string | null;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_creation_tokens: number;
  cost_usd_micros: number;
  api_request_count: number;
  api_error_count: number;
  last_usage_at: string | null;
  agents: ObservedAgent[];
  /** Aufgaben, die diese Sitzung über den MCP-Server delegiert bzw. bearbeitet hat */
  delegations?: ObservedDelegation[];
}

/** Tokens: vom Anbieter gemeldet (Claude Code). Kosten: geschätzt (laut Claude-Code-Doku). */
export interface UsageTotals {
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_creation_tokens: number;
  total_tokens: number;
  cost_usd_micros: number;
  cost_complete: boolean;
  api_request_count: number;
}

export interface ObservedApiRequest {
  id: number;
  agent_id: string;
  model: string | null;
  query_source: string | null;
  agent_name: string | null;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_creation_tokens: number;
  cost_usd_micros: number | null;
  duration_ms: number | null;
  occurred_at: string;
}

export interface ObservedSessionDetail extends ObservedSession {
  tool_calls: ObservedToolCall[];
  usage: {
    total: UsageTotals;
    by_model: (UsageTotals & { model: string | null })[];
    recent: ObservedApiRequest[];
  } | null;
}

export interface UsageOverview {
  days: number;
  since: string;
  total: UsageTotals;
  today: UsageTotals;
  by_account: (UsageTotals & { account_label: string; account_email: string | null })[];
  by_model: (UsageTotals & { model: string | null })[];
  by_day: (UsageTotals & { day: string })[];
}

export type AuthState = "logged_in" | "logged_out" | "unknown" | "unavailable";

export interface ClaudeProfile {
  id: number;
  label: string;
  config_dir: string | null;
  effective_dir: string;
  capture: "full" | "metadata";
  is_default: boolean;
  auth: {
    state: AuthState;
    auth_method: string | null;
    email: string | null;
    organization: string | null;
    login_expires_at: string | null;
    config_directory: string | null;
    detail: string | null;
  };
  integration: { hooks: boolean; telemetry: boolean; account_matches: boolean; mcp?: boolean; problem: string | null };
  activity: {
    active_sessions: number;
    open_sessions: number;
    last_seen_email: string | null;
    last_activity_at: string | null;
    total_tokens: number;
    cost_usd_micros: number;
  };
}

export interface ClaudeAccounts {
  profiles: ClaudeProfile[];
  default_profile_id: number | null;
  default_config_dir: string | null;
  claude_available: boolean;
  can_switch: boolean;
}

export type ReleaseLevel = "locked" | "assisted" | "review" | "autonomous";
export type LevelSource = "default" | "benchmark" | "performance" | "user";

export interface BenchmarkTask {
  id: string;
  title: string;
  category: TaskCategory;
  difficulty: string;
  checks: number;
  kind: "text" | "code";
}

export interface CategoryProfile {
  category: TaskCategory;
  passed: number;
  runs: number;
  lower: number | null;
  upper: number | null;
  level: ReleaseLevel;
  source: LevelSource;
  reason: string;
  real_failed: number;
  real_finished: number;
  corrected: number;
  finished: number;
}

export interface AgentProfile {
  agent_id: string;
  agent: string;
  enabled: boolean;
  categories: CategoryProfile[];
}

export interface BenchmarkRun {
  id: string;
  benchmark_id: string;
  category: TaskCategory;
  agent_id: string;
  agent: string;
  task_id: string;
  status: "pending" | "passed" | "failed";
  score: number | null;
  missing: string[];
  forbidden: string[];
  run_status: string | null;
  duration_ms: number | null;
  created_at: string;
}
