# AURA HTTP & WebSocket API (v1 contract)

Base path: `/api`. JSON everywhere. Timestamps are ISO-8601 UTC. If `AURA_API_TOKEN` is set,
every request needs `Authorization: Bearer <token>`. The WebSocket takes `?token=<token>` instead.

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
  computer: { browser: { available: boolean, detail: string }, desktop: { available: boolean, detail: string } },
  memory: { backend: "sqlite-vector"|"qdrant"|"lexical", embeddings: boolean, detail: string },
  sandboxed: boolean,
  workspace_dirs: string[],
  running_tasks: number
}
```

## Tasks
Task status values: `pending | planning | running | paused | waiting_approval | completed | failed | cancelled | interrupted`.

```ts
TaskOptions = { environment?: "browser"|"desktop"|"none"  /* default "browser" */,
                max_steps?: number, start_url?: string, delegate?: boolean, skill?: string, skill_inputs?: object }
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
| GET | `/api/memory` | `?kind=&limit=100&include_superseded=false` | `MemoryOut[]` |
| GET | `/api/memory/search` | `?q=&kind=&limit=10` | `{memory: MemoryOut, score, method}[]` |
| POST | `/api/memory` | `MemoryIn` | `MemoryOut` |
| DELETE | `/api/memory/{id}` | | 204 |

```ts
Skill = { id, name, version, status: "proposed"|"validated"|"deprecated", source, success_count, failure_count,
          last_validated_at: string|null, validation_report: object|null,
          definition: { name, description, input_schema: object, preconditions: string[],
                        steps: {tool: string, args: object, description: string}[],
                        expected_outcomes: string[], required_permissions: string[], validation: object } }
```
| GET | `/api/skills` | | `Skill[]` |
| POST | `/api/skills/propose` | `{task_id: string, name?: string}` | `Skill` (status proposed) |
| POST | `/api/skills/{id}/validate` | `{inputs?: object}` | `Skill` |
| POST | `/api/skills/{id}/run` | `{inputs: object}` | `Task` |
| DELETE | `/api/skills/{id}` | | 204 |

## Screenshots
| GET | `/api/screenshots/{id}` | | `image/png` |

## WebSocket `/api/ws`
The server pushes `{seq: number, type: string, task_id: string|null, ts: string, data: object}`.
Event types:
- `task.created`, `task.status` `{status, error?}`, `task.plan` `{plan}`, `task.step` `{step: Step}`, `task.observation` `{url, title, screenshot_id, active_app}`, `task.result` `{result}`
- `approval.requested` `{approval}`, `approval.decided` `{approval}`
- `safety.killswitch` `{killswitch}`
- `llm.call` `{provider, model, purpose, success, duration_ms, error_code}`
- `memory.updated` `{id, kind, action}`
- `hello` `{version}` on connect. The client may send `{"type":"ping"}` and receive `{"type":"pong"}`.
