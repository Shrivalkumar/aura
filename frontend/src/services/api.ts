import type {
  Approval,
  AuditEntry,
  CreateTaskBody,
  EmergencyStopResponse,
  Health,
  JsonObject,
  LLMTestBody,
  LLMTestResponse,
  LLMUsage,
  MemoryIn,
  MemoryKind,
  MemoryOut,
  ProviderStatus,
  ReleaseResponse,
  RetrievedMemory,
  Route,
  SafetyStatus,
  Skill,
  Step,
  SystemStatus,
  Task,
  TaskDetail,
  TaskList,
  ToolInfo,
} from "../types/api";
import { getApiToken } from "./settings";

/** Base URL for the API. Empty string means same-origin (Vite proxy in dev). */
export const API_BASE: string = (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/$/, "") ?? "";

const DEFAULT_TIMEOUT_MS = 30_000;

/**
 * Error thrown for every failed request. `status` is 0 for network/timeout errors.
 * `code` comes from the contract's error envelope when present.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: JsonObject;

  constructor(status: number, code: string, message: string, details: JsonObject = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }

  get isNetwork(): boolean {
    return this.status === 0;
  }
  get isAuth(): boolean {
    return this.status === 401 || this.status === 403;
  }
  get isNotFound(): boolean {
    return this.status === 404;
  }
}

export function isApiError(e: unknown): e is ApiError {
  return e instanceof ApiError;
}

/** Human-readable message for any thrown value. */
export function errorMessage(e: unknown): string {
  if (isApiError(e)) {
    if (e.isNetwork) return e.message || "Cannot reach the AURA backend.";
    return e.message || `Request failed (${e.status})`;
  }
  if (e instanceof Error) return e.message;
  return String(e);
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  query?: Record<string, string | number | boolean | null | undefined>;
  timeoutMs?: number;
  signal?: AbortSignal;
  /** Expected response type. Defaults to json. */
  responseType?: "json" | "blob";
}

export function buildUrl(path: string, query?: RequestOptions["query"]): string {
  let url = `${API_BASE}${path}`;
  if (query) {
    const params = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) {
      if (v === undefined || v === null || v === "") continue;
      params.set(k, String(v));
    }
    const qs = params.toString();
    if (qs) url += `?${qs}`;
  }
  return url;
}

export function authHeaders(): Record<string, string> {
  const token = getApiToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function parseError(res: Response): Promise<ApiError> {
  let text = "";
  try {
    text = await res.text();
  } catch {
    /* ignore */
  }
  if (text) {
    try {
      const body = JSON.parse(text) as unknown;
      if (body && typeof body === "object") {
        const env = (body as { error?: unknown }).error;
        if (env && typeof env === "object") {
          const e = env as { code?: unknown; message?: unknown; details?: unknown };
          return new ApiError(
            res.status,
            typeof e.code === "string" ? e.code : "http_error",
            typeof e.message === "string" ? e.message : `${res.status} ${res.statusText}`.trim(),
            e.details && typeof e.details === "object" ? (e.details as JsonObject) : {},
          );
        }
        // FastAPI default shape {"detail": ...} — tolerate it even though the contract uses the envelope.
        const detail = (body as { detail?: unknown }).detail;
        if (detail !== undefined) {
          return new ApiError(
            res.status,
            res.status === 422 ? "validation_error" : "http_error",
            typeof detail === "string" ? detail : JSON.stringify(detail),
            { detail } as JsonObject,
          );
        }
      }
    } catch {
      /* not JSON */
    }
  }
  const snippet = text && text.length < 200 ? `: ${text}` : "";
  return new ApiError(res.status, "http_error", `${res.status} ${res.statusText}${snippet}`.trim());
}

export async function request<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const { method = "GET", body, query, timeoutMs = DEFAULT_TIMEOUT_MS, signal, responseType = "json" } = opts;
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);
  const onAbort = () => controller.abort();
  signal?.addEventListener("abort", onAbort);

  const headers: Record<string, string> = { Accept: responseType === "json" ? "application/json" : "*/*", ...authHeaders() };
  if (body !== undefined) headers["Content-Type"] = "application/json";

  let res: Response;
  try {
    res = await fetch(buildUrl(path, query), {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
  } catch (e) {
    if (timedOut) throw new ApiError(0, "timeout", `Request timed out after ${Math.round(timeoutMs / 1000)}s`);
    if (signal?.aborted) throw new ApiError(0, "aborted", "Request was cancelled");
    throw new ApiError(0, "network_error", "Cannot reach the AURA backend. Is it running on :8000?", {
      cause: e instanceof Error ? e.message : String(e),
    });
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", onAbort);
  }

  if (!res.ok) throw await parseError(res);
  if (res.status === 204) return undefined as T;
  if (responseType === "blob") return (await res.blob()) as T;

  const text = await res.text();
  if (!text) return undefined as T;
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new ApiError(res.status, "invalid_response", "The backend returned a response that is not valid JSON.");
  }
}

const enc = encodeURIComponent;

/** Typed endpoint functions, one per row of docs/api.md. */
export const api = {
  health: () => request<Health>("/api/health"),
  systemStatus: () => request<SystemStatus>("/api/system/status"),

  // tasks
  listTasks: (q: { status?: string; limit?: number; offset?: number } = {}) =>
    request<TaskList>("/api/tasks", { query: { limit: 50, offset: 0, ...q } }),
  getTask: (id: string) => request<TaskDetail>(`/api/tasks/${enc(id)}`),
  createTask: (body: CreateTaskBody) => request<Task>("/api/tasks", { method: "POST", body }),
  cancelTask: (id: string) => request<Task>(`/api/tasks/${enc(id)}/cancel`, { method: "POST" }),
  pauseTask: (id: string) => request<Task>(`/api/tasks/${enc(id)}/pause`, { method: "POST" }),
  resumeTask: (id: string) => request<Task>(`/api/tasks/${enc(id)}/resume`, { method: "POST" }),
  deleteTask: (id: string) => request<void>(`/api/tasks/${enc(id)}`, { method: "DELETE" }),

  // approvals & safety
  listApprovals: (status?: string) => request<Approval[]>("/api/approvals", { query: { status } }),
  decideApproval: (id: string, approved: boolean, note?: string) =>
    request<Approval>(`/api/approvals/${enc(id)}/decide`, {
      method: "POST",
      body: note ? { approved, note } : { approved },
    }),
  safetyStatus: () => request<SafetyStatus>("/api/safety/status"),
  emergencyStop: (reason?: string) =>
    request<EmergencyStopResponse>("/api/safety/emergency-stop", { method: "POST", body: reason ? { reason } : {} }),
  release: () => request<ReleaseResponse>("/api/safety/release", { method: "POST" }),
  audit: (q: { task_id?: string; limit?: number } = {}) =>
    request<AuditEntry[]>("/api/audit", { query: { limit: 100, ...q } }),

  // tools
  listTools: () => request<ToolInfo[]>("/api/tools"),
  toolExecutions: (q: { limit?: number; tool?: string } = {}) =>
    request<Step[]>("/api/tools/executions", { query: { limit: 50, ...q } }),

  // llm
  providers: () => request<ProviderStatus[]>("/api/llm/providers"),
  providerHealth: (name: string) =>
    request<ProviderStatus>(`/api/llm/providers/${enc(name)}/health`, { method: "POST", timeoutMs: 60_000 }),
  usage: (limit = 50) => request<LLMUsage>("/api/llm/usage", { query: { limit } }),
  routing: () => request<Route[]>("/api/llm/routing"),
  testPrompt: (body: LLMTestBody) =>
    request<LLMTestResponse>("/api/llm/test", { method: "POST", body, timeoutMs: 120_000 }),

  // memory
  listMemory: (q: { kind?: MemoryKind; limit?: number; include_superseded?: boolean } = {}) =>
    request<MemoryOut[]>("/api/memory", { query: { limit: 100, include_superseded: false, ...q } }),
  searchMemory: (q: { q: string; kind?: MemoryKind; limit?: number }) =>
    request<RetrievedMemory[]>("/api/memory/search", { query: { limit: 10, ...q } }),
  addMemory: (body: MemoryIn) => request<MemoryOut>("/api/memory", { method: "POST", body }),
  deleteMemory: (id: string) => request<void>(`/api/memory/${enc(id)}`, { method: "DELETE" }),

  // skills
  listSkills: () => request<Skill[]>("/api/skills"),
  proposeSkill: (task_id: string, name?: string) =>
    request<Skill>("/api/skills/propose", { method: "POST", body: name ? { task_id, name } : { task_id }, timeoutMs: 120_000 }),
  validateSkill: (id: string, inputs?: JsonObject) =>
    request<Skill>(`/api/skills/${enc(id)}/validate`, { method: "POST", body: inputs ? { inputs } : {}, timeoutMs: 120_000 }),
  runSkill: (id: string, inputs: JsonObject) =>
    request<Task>(`/api/skills/${enc(id)}/run`, { method: "POST", body: { inputs } }),
  deleteSkill: (id: string) => request<void>(`/api/skills/${enc(id)}`, { method: "DELETE" }),

  // screenshots (fetched as blob so the bearer token can be attached)
  screenshot: (id: string, signal?: AbortSignal) =>
    request<Blob>(`/api/screenshots/${enc(id)}`, { responseType: "blob", signal }),
};

/** WebSocket URL for /api/ws, with `?token=` when a token is configured. */
export function wsUrl(loc: Pick<Location, "protocol" | "host"> = window.location): string {
  let base: string;
  if (API_BASE && /^https?:\/\//.test(API_BASE)) {
    base = API_BASE.replace(/^http/, "ws");
  } else {
    base = `${loc.protocol === "https:" ? "wss" : "ws"}://${loc.host}${API_BASE}`;
  }
  const token = getApiToken();
  return `${base}/api/ws${token ? `?token=${encodeURIComponent(token)}` : ""}`;
}
