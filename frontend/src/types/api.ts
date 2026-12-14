/**
 * Types mirroring docs/api.md (v1 contract). Keep in sync with the contract;
 * do not add fields the backend does not send. Runtime data is still treated
 * defensively by the UI because partially-implemented backends may omit fields.
 */

export type JsonObject = Record<string, unknown>;

/** Error envelope body: `{"error": {...}}` */
export interface ApiErrorBody {
  code: string;
  message: string;
  details?: JsonObject;
}

// ---------------------------------------------------------------- health / system

export interface HealthCheck {
  ok: boolean;
  detail?: string;
}

export interface Health {
  status: "ok" | "degraded";
  checks: Record<string, HealthCheck>;
  version: string;
}

export interface Killswitch {
  engaged: boolean;
  reason: string | null;
  since: string | null;
}

export interface ModelInfo {
  id: string;
  capabilities: string[];
  context_window: number | null;
  tier: string;
}

export interface ProviderStatus {
  name: string;
  configured: boolean;
  healthy: boolean | null;
  detail: string;
  models: ModelInfo[];
}

export interface ComputerAvailability {
  available: boolean;
  detail: string;
}

/** Desktop availability; the macOS backend adds permission state (all optional for other hosts). */
export interface DesktopAvailability extends ComputerAvailability {
  capabilities?: string[];
  platform?: string;
  host_control?: boolean;
  sandboxed?: boolean;
  accessibility?: boolean;
  screen_recording?: boolean;
  responsible_app?: string | null;
  python?: string;
}

export interface SystemStatus {
  version: string;
  killswitch: Killswitch;
  providers: ProviderStatus[];
  tools: { count: number; categories: Record<string, number> };
  computer: { browser: ComputerAvailability; desktop: DesktopAvailability };
  memory: { backend: "sqlite-vector" | "qdrant" | "lexical"; embeddings: boolean; detail: string };
  sandboxed: boolean;
  workspace_dirs: string[];
  running_tasks: number;
}

// ---------------------------------------------------------------- tasks

export const TASK_STATUSES = [
  "pending",
  "planning",
  "running",
  "paused",
  "waiting_approval",
  "completed",
  "failed",
  "cancelled",
  "interrupted",
] as const;
export type TaskStatus = (typeof TASK_STATUSES)[number];

export type Environment = "browser" | "desktop" | "none";

export interface TaskOptions {
  environment?: Environment;
  max_steps?: number;
  start_url?: string;
  delegate?: boolean;
  skill?: string;
  skill_inputs?: JsonObject;
}

export type SubtaskStatus = "pending" | "in_progress" | "done" | "failed" | "skipped";

export interface Subtask {
  id: string;
  title: string;
  description: string;
  depends_on: string[];
  priority: number;
  preconditions: string[];
  postconditions: string[];
  status: SubtaskStatus;
  assigned_agent: string | null;
  max_steps: number;
}

export interface Plan {
  summary: string;
  subtasks: Subtask[];
  assumptions: string[];
  missing_information: string[];
  version: number;
}

export interface TaskResult {
  success: boolean;
  summary: string;
  completed: string[];
  incomplete: string[];
  verification: JsonObject | null;
}

export interface Task {
  id: string;
  objective: string;
  status: TaskStatus;
  parent_id: string | null;
  agent_role: string;
  options: TaskOptions;
  plan: Plan | null;
  result: TaskResult | null;
  error: ApiErrorBody | null;
  step_count: number;
  replan_count: number;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export type StepKind = "plan" | "action" | "verify" | "replan" | "delegate" | "finish" | "note" | "observe";
export type StepStatus = "proposed" | "denied" | "awaiting_approval" | "running" | "succeeded" | "failed";
export type PermissionDecision = "allow" | "deny" | "needs_approval" | "approved" | "rejected";

export interface StepVerification {
  status: "passed" | "failed" | "skipped";
  detail: string;
}

export interface Step {
  id: string;
  task_id: string;
  index: number;
  subtask_id: string | null;
  kind: StepKind;
  tool: string | null;
  args: JsonObject | null;
  rationale: string | null;
  status: StepStatus;
  permission_decision: PermissionDecision | null;
  output: JsonObject | null;
  error: ApiErrorBody | null;
  verification: StepVerification | null;
  attempt: number;
  duration_ms: number | null;
  screenshot_id: string | null;
  created_at: string;
}

export interface Checkpoint {
  id: string;
  task_id: string;
  step_index: number;
  created_at: string;
}

export type TaskDetail = Task & { steps: Step[]; checkpoints: Checkpoint[]; children: Task[] };

export interface TaskList {
  items: Task[];
  total: number;
}

export interface CreateTaskBody {
  objective: string;
  options?: TaskOptions;
}

// ---------------------------------------------------------------- approvals & safety

export type ApprovalStatus = "pending" | "approved" | "denied" | "expired";

export interface Approval {
  id: string;
  task_id: string | null;
  step_id: string | null;
  tool: string;
  args: JsonObject;
  permissions: string[];
  reason: string;
  status: ApprovalStatus;
  decided_by: string | null;
  decision_note: string | null;
  created_at: string;
  decided_at: string | null;
}

export interface AuditEntry {
  id: string;
  ts: string;
  task_id: string | null;
  event: string;
  tool: string | null;
  decision: string | null;
  detail: JsonObject;
}

export interface PermissionLevel {
  level: string;
  description: string;
  auto_approved: boolean;
}

export interface SafetyStatus {
  killswitch: Killswitch;
  permission_levels: PermissionLevel[];
  sandboxed: boolean;
  workspace_dirs: string[];
  command_allowlist: string[];
  browser_blocked_domains: string[];
}

export interface EmergencyStopResponse {
  killswitch: Killswitch;
  cancelled_tasks: string[];
}

export interface ReleaseResponse {
  killswitch: Killswitch;
}

// ---------------------------------------------------------------- tools

export interface ToolInfo {
  name: string;
  description: string;
  permissions: string[];
  environment: string;
  timeout_s: number;
  reversible: boolean;
  idempotent: boolean;
  requires_approval: boolean;
  category: string;
  input_schema: JsonObject;
  output_schema: JsonObject;
  healthy: boolean;
  health_detail: string;
}

// ---------------------------------------------------------------- llm

export interface UsageTotals {
  calls: number;
  failures: number;
  input_tokens: number;
  output_tokens: number;
  rate_limited: number;
}

export interface UsageByProvider {
  provider: string;
  model: string;
  calls: number;
  failures: number;
  input_tokens: number;
  output_tokens: number;
  avg_duration_ms: number;
  estimated_cost_usd: number | null;
}

export interface UsageCall {
  id: string;
  ts: string;
  task_id: string | null;
  provider: string;
  model: string;
  purpose: string;
  operation: string;
  input_tokens: number;
  output_tokens: number;
  duration_ms: number;
  retries: number;
  success: boolean;
  error_code: string | null;
  estimated_cost_usd: number | null;
  routing_reason: string;
}

export interface LLMUsage {
  totals: UsageTotals;
  by_provider: UsageByProvider[];
  recent: UsageCall[];
}

export interface Route {
  purpose: string;
  candidates: { provider: string; model: string }[];
}

export interface LLMTestBody {
  purpose?: string;
  prompt: string;
}

export interface LLMTestResponse {
  text: string;
  provider: string;
  model: string;
  duration_ms: number;
}

// ---------------------------------------------------------------- memory (backend/app/memory/base.py)

export type MemoryKind = "episodic" | "semantic" | "preference";

export interface MemoryIn {
  kind: MemoryKind;
  content: string;
  key?: string | null;
  data?: JsonObject;
  tags?: string[];
  source?: string;
  source_task_id?: string | null;
  confidence?: number;
}

export interface MemoryOut {
  id: string;
  kind: MemoryKind;
  content: string;
  key: string | null;
  data: JsonObject;
  tags: string[];
  source: string;
  source_task_id: string | null;
  confidence: number;
  superseded_by: string | null;
  created_at: string;
  updated_at: string;
  access_count: number;
}

export interface RetrievedMemory {
  memory: MemoryOut;
  score: number;
  method: string;
}

// ---------------------------------------------------------------- skills

export type SkillStatus = "proposed" | "validated" | "deprecated";

export interface SkillStepDef {
  tool: string;
  args: JsonObject;
  description: string;
}

export interface SkillDefinition {
  name: string;
  description: string;
  input_schema: JsonObject;
  preconditions: string[];
  steps: SkillStepDef[];
  expected_outcomes: string[];
  required_permissions: string[];
  validation: JsonObject;
}

export interface Skill {
  id: string;
  name: string;
  version: number | string;
  status: SkillStatus;
  source: string;
  success_count: number;
  failure_count: number;
  last_validated_at: string | null;
  validation_report: JsonObject | null;
  definition: SkillDefinition;
}

// ---------------------------------------------------------------- websocket

export interface ObservationData {
  url: string | null;
  title: string | null;
  screenshot_id: string | null;
  active_app: string | null;
}

export interface EventDataMap {
  hello: { version: string };
  "task.created": { task?: Task } & JsonObject;
  "task.status": { status: TaskStatus; error?: ApiErrorBody | null };
  "task.plan": { plan: Plan };
  "task.step": { step: Step };
  "task.observation": ObservationData;
  "task.result": { result: TaskResult };
  "approval.requested": { approval: Approval };
  "approval.decided": { approval: Approval };
  "safety.killswitch": { killswitch: Killswitch };
  "llm.call": {
    provider: string;
    model: string;
    purpose: string;
    success: boolean;
    duration_ms: number;
    error_code: string | null;
  };
  "memory.updated": { id: string; kind: MemoryKind; action: string };
}

export type EventType = keyof EventDataMap;

export interface ServerEvent<T extends string = string> {
  seq: number;
  type: T;
  task_id: string | null;
  ts: string;
  data: T extends EventType ? EventDataMap[T] : JsonObject;
}

export const TERMINAL_TASK_STATUSES: readonly TaskStatus[] = ["completed", "failed", "cancelled"];
