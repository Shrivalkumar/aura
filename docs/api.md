# AURA HTTP & WebSocket API (v1 contract)

Base path: `/api`. JSON everywhere. Timestamps are ISO-8601 UTC with an offset. If `AURA_API_TOKEN` is set,
every HTTP request (including `GET /api/screenshots/{id}`) needs `Authorization: Bearer <token>`.
Only the WebSocket takes `?token=<token>` instead (browsers cannot set headers on a WebSocket); an
invalid token closes it with code 4401. HTTP endpoints do **not** accept `?token=`.

Errors: `{"error": {"code": "permission_denied", "message": "...", "details": {}}}`, sent with an appropriate HTTP status.

## Health & system
| Method | Path | Response |
|---|---|---|
| GET | `/api/health` | `{"status":"ok"|"degraded","checks":{"database":{"ok":true,"detail":"..."}, ...},"version":"0.1.0"}` |
| GET | `/api/system/status` | `SystemStatus` (below) |

```ts
SystemStatus = {
  version: string,
  killswitch: { engaged: boolean, reason: string|null, since: string|null },
  providers: ProviderStatus[],
  tools: { count: number, categories: Record<string, number> },
  computer: { browser: { available: boolean, detail: string }, desktop: DesktopStatus },
  memory: { backend: "sqlite-vector"|"qdrant"|"lexical", embeddings: boolean, detail: string },
  sandboxed: boolean,
  workspace_dirs: string[],
  running_tasks: number
}
DesktopStatus = {
  available: boolean, detail: string,
  capabilities?: string[],          // e.g. screenshot, accessibility, windows, active_window, click, type, keys, scroll, drag, open_app
  platform?: "darwin"|"linux"|string,
  host_control?: boolean,           // AURA_DESKTOP_HOST_CONTROL opt-in (input on a non-sandboxed host)
  sandboxed?: boolean,
  accessibility?: boolean,          // macOS: Accessibility permission granted to the responsible app
  screen_recording?: boolean,       // macOS: Screen Recording permission granted
  responsible_app?: string|null,    // macOS: the app permissions must be granted to (usually the terminal)
  python?: string                   // the Python binary path (fallback target for permissions)
}
```

## Tasks
Child tasks created by delegation carry `options.parent_subtask_id`; delegate steps record `output.child_task_id`. Step error codes include `interrupted`, `stopped_before_run`, `delegation_stopped`.

Task status values: `pending | planning | running | paused | waiting_approval | completed | failed | cancelled | interrupted`.

```ts
TaskOptions = { environment?: "browser"|"desktop"|"none"  /* default "browser" */,
                max_steps?: number /* 1..500 */, start_url?: string, delegate?: boolean, parallel?: boolean,
                skill?: string /* skill id */, skill_inputs?: object,
                allowed_tools?: string[]|null /* set by delegation; null = all tools for the role */ }
Task = { id, objective, status, parent_id: string|null, agent_role: string, options: TaskOptions,
         plan: Plan|null, result: TaskResult|null, error: ApiError|null,
         step_count: number, replan_count: number,
         created_at, updated_at, started_at: string|null, finished_at: string|null }
Plan = { summary: string, subtasks: Subtask[], assumptions: string[], missing_information: string[], version: number }
Subtask = { id: string, title: string, description: string, depends_on: string[], priority: number,
            preconditions: string[], postconditions: string[], status: "pending"|"in_progress"|"done"|"failed"|"skipped",
            assigned_agent: string|null, max_steps: number }
TaskResult = { success: boolean, summary: string, completed: string[], incomplete: string[], verification: object|null }
Step = { id, task_id, index: number, subtask_id: string|null,
         kind: "plan"|"action"|"verify"|"replan"|"delegate"|"finish"|"note"|"observe",
         tool: string|null, args: object|null, rationale: string|null,
         status: "proposed"|"denied"|"awaiting_approval"|"running"|"succeeded"|"failed",
         permission_decision: "allow"|"deny"|"needs_approval"|"approved"|"rejected"|null,
         output: object|null, error: ApiError|null, verification: {status:"passed"|"failed"|"skipped", detail:string}|null,
         attempt: number, duration_ms: number|null, screenshot_id: string|null, created_at }
Checkpoint = { id, task_id, step_index: number, created_at }
```

| Method | Path | Body / Query | Response |
|---|---|---|---|
| POST | `/api/tasks` | `{objective: string, options?: TaskOptions}` | `Task` (201) |
| GET | `/api/tasks` | `?status=&limit=50&offset=0` | `{items: Task[], total: number}` |
| GET | `/api/tasks/{id}` | | `Task & {steps: Step[], checkpoints: Checkpoint[], children: Task[]}` |
| POST | `/api/tasks/{id}/cancel` | | `Task` |
| POST | `/api/tasks/{id}/pause` | | `Task` |
| POST | `/api/tasks/{id}/resume` | | `Task` (resumes paused, or interrupted from the last checkpoint) |
| DELETE | `/api/tasks/{id}` | | 204 (only terminal tasks) |

## Approvals & safety
```ts
Approval = { id, task_id: string|null, step_id: string|null, tool: string, args: object, permissions: string[],
             reason: string, status: "pending"|"approved"|"denied"|"expired", decided_by: string|null,
             decision_note: string|null, created_at, decided_at: string|null }
AuditEntry = { id, ts, task_id: string|null, event: string, tool: string|null, decision: string|null, detail: object }
```
| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/approvals` | `?status=pending` | `Approval[]` |
| POST | `/api/approvals/{id}/decide` | `{approved: boolean, note?: string}` | `Approval` |
| GET | `/api/safety/status` | | `{killswitch, permission_levels: {level, description, auto_approved}[], sandboxed, workspace_dirs, command_allowlist: string[], browser_blocked_domains: string[]}` |
| POST | `/api/safety/emergency-stop` | `{reason?: string}` | `{killswitch, cancelled_tasks: string[]}` |
| POST | `/api/safety/release` | | `{killswitch}` |
| GET | `/api/audit` | `?task_id=&limit=100` | `AuditEntry[]` |

## Tools
```ts
ToolInfo = { name, description, permissions: string[], environment, timeout_s, reversible, idempotent,
             requires_approval, category, input_schema: object, output_schema: object, healthy: boolean, health_detail: string }
```
| GET | `/api/tools` | | `ToolInfo[]` |
| GET | `/api/tools/executions` | `?limit=50&tool=` | `Step[]` (action steps across tasks, newest first) |

## Models / LLM
```ts
ProviderStatus = { name, configured: boolean, healthy: boolean|null, detail: string,
                   models: {id, capabilities: string[], context_window: number|null, tier: string}[] }
LLMUsage = { totals: {calls, failures, input_tokens, output_tokens, rate_limited},
             by_provider: {provider, model, calls, failures, input_tokens, output_tokens, avg_duration_ms, estimated_cost_usd: number|null}[],
             recent: {id, ts, task_id, provider, model, purpose, operation, input_tokens, output_tokens, duration_ms,
                      retries, success, error_code, estimated_cost_usd, routing_reason}[] }
Route = { purpose: string, candidates: {provider, model}[] }
```
| GET | `/api/llm/providers` | | `ProviderStatus[]` |
| POST | `/api/llm/providers/{name}/health` | | `ProviderStatus` (runs a live check) |
| GET | `/api/llm/usage` | `?limit=50` | `LLMUsage` |
| GET | `/api/llm/routing` | | `Route[]` |
| POST | `/api/llm/test` | `{purpose?: string, prompt: string}` | `{text, provider, model, duration_ms}` |

## Memory & skills
`MemoryOut` and `MemoryIn` are defined in `backend/app/memory/base.py`. `kind` is one of `episodic | semantic | preference`.

```ts
MemoryIn  = { kind, content: string /* 1..8000 */, key?: string|null, data?: object, tags?: string[],
              source?: string /* default "user" */, source_task_id?: string|null, confidence?: number /* 0..1 */ }
MemoryOut = { id, kind, content, key: string|null, data: object, tags: string[], source: string,
              source_task_id: string|null, confidence: number, superseded_by: string|null,
              created_at, updated_at, access_count: number }
SearchHit = { memory: MemoryOut, score: number /* 0..1, weighted by confidence and recency */,
              method: "lexical"|"vector"|"hybrid" }
```
- `superseded_by`: `null` for an active memory. A preference with the same `key` supersedes the older
  row, which then holds the newer row's id. When the newer row is deleted, the rows it had superseded
  are **not** resurrected: their `superseded_by` becomes the marker string `"deleted"` (never a dangling id).
  Only active rows (`superseded_by = null`) are listed by default and searched.
- Search `method`: `lexical` (BM25 only), `vector` (embedding similarity only) or `hybrid` (found by both,
  fused with reciprocal-rank fusion). Without an embedding provider every hit is `lexical`. Internally,
  task-planning context also uses `method: "key"` for preferences included because they are keyed rather
  than because they matched the query; `/api/memory/search` never returns `key`.

| Method | Path | Body / Query | Response |
|---|---|---|---|
| GET | `/api/memory` | `?kind=&limit=100&include_superseded=false` (limit max 1000) | `MemoryOut[]` |
| GET | `/api/memory/search` | `?q=&kind=&limit=10` (limit max 50) | `SearchHit[]` |
| POST | `/api/memory` | `MemoryIn` | `MemoryOut` (201) |
| DELETE | `/api/memory/{id}` | | 204 |

```ts
Skill = { id, name, version: number, status: "proposed"|"validated"|"deprecated",
          source: string /* "builtin" | "user" | "demonstration:<task_id>" */,
          success_count: number, failure_count: number,
          last_validated_at: string|null, validation_report: object|null, created_at, updated_at,
          definition: SkillDefinition }
SkillDefinition = {
  name: string /* ^[a-z][a-z0-9_]{1,63}$ */, description: string, version: number,
  input_schema: object /* JSON-schema subset, type "object"; format "relative_path" inputs are re-rooted during validation */,
  preconditions: string[],
  steps: { tool: string, args: object /* may use {{inputs.x}}; {{item}} inside for_each */, description: string,
           continue_on_error: boolean, for_each: string|null /* name of an array input */ }[]  /* 1..100 */,
  expected_outcomes: string[], required_permissions: ("READ"|"WRITE"|"EXECUTE"|"EXTERNAL"|"SENSITIVE")[],
  validation: { checks: { type: "file_exists"|"file_contains"|"exit_code_zero"|"step_succeeded",
                          path?: string, contains?: string, step?: number, description: string }[],
                sample_inputs: object,
                setup_files: Record<string, string> /* fixtures written into the scratch dir before the run */ } }
```
- A skill is `validated` only after `POST /validate` ran it for real: its steps execute through the
  ActionExecutor (policy, approvals and audit apply) with `inputs` (default `validation.sample_inputs`)
  in a fresh scratch directory `.aura_skill_validation/<name>_v<version>_<id>/` inside the workspace,
  after `setup_files` are written there, and every check passes. A skill with no checks can never be
  validated. A failed re-validation demotes a validated skill (builtin or not) to `proposed`.
- **Builtin skills** (`backend/app/skills/builtin/*.yaml`) install as `proposed` with source `builtin`;
  validate them like any other skill. Their status survives restarts while the definition is unchanged.
- `validation_report` holds the last run report (`steps`, `checks`, `success`, `error`, `scratch_dir`).
- Only `validated` skills can be run or are suggested to the planner.

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/skills` | | `Skill[]` (all versions) |
| POST | `/api/skills/propose` | `{task_id: string, name?: string}` | `Skill` (status proposed; task must be completed) |
| POST | `/api/skills/{id}/validate` | `{inputs?: object}` | `Skill` (validated or not; see `validation_report`) |
| POST | `/api/skills/{id}/run` | `{inputs: object, environment?: "browser"|"desktop"|"none"}` | `Task` (201; 422 unless validated) |
| DELETE | `/api/skills/{id}` | | 204 |

## Screenshots
| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/screenshots/{id}` | | `image/png` |

Screenshots use the same `Authorization: Bearer` header as every HTTP endpoint; `?token=` is **not**
accepted (it would leak the token into logs and browser history). The dashboard therefore fetches
them with `fetch()` as blobs instead of plain `<img src>` URLs.

## WebSocket `/api/ws`
The server pushes `{seq: number, type: string, task_id: string|null, ts: string, data: object}`.
Event types:
- `task.created` `{task: Task}` (the `Task` shape above: no steps, checkpoints or children), `task.status` `{status, error?}`, `task.plan` `{plan}`, `task.step` `{step: Step}`, `task.observation` `{url, title, screenshot_id, active_app}`, `task.result` `{result}`
- `approval.requested` `{approval}`, `approval.decided` `{approval}`
- `safety.killswitch` `{killswitch}`
- `llm.call` `{provider, model, purpose, success, duration_ms, error_code}`
- `memory.updated` `{id, kind, action}`
- `hello` `{version}` on connect. The client may send `{"type":"ping"}` and receive `{"type":"pong"}`.

## Configuration that affects the API
Environment variables (prefix `AURA_`), see `.env.example`:

| Setting | Default | Effect |
|---|---|---|
| `AURA_API_TOKEN` | unset | Require `Authorization: Bearer` on HTTP and `?token=` on the WebSocket. |
| `AURA_MCP_ENABLED` | `false` | Start MCP servers from `<data_dir>/mcp_servers.json` and register their tools (they then appear in `/api/tools`). |
| `AURA_OTEL_ENABLED` | `false` | Export OpenTelemetry traces (one server span per HTTP request, `aura.task.run` spans per task). Needs the `otel` extra. |
| `AURA_OTEL_ENDPOINT` | unset | OTLP/HTTP traces endpoint, e.g. `http://localhost:4318/v1/traces`; unset uses the `OTEL_EXPORTER_OTLP_*` env vars or the exporter default. |
| `AURA_OTEL_SERVICE_NAME` | `aura-backend` | `service.name` resource attribute. |
