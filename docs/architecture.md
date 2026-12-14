# AURA Architecture

AURA is a **modular monolith**: one FastAPI process hosts the API, the agent runtime and all engines. The modules have explicit boundaries and dependency directions, so they can be split later if a real need appears. A React SPA talks to the API over REST and a WebSocket.

## Component map

```mermaid
flowchart LR
  UI[React dashboard] -- REST / WS --> API[FastAPI api/*]
  API --> SVC[services/container]
  SVC --> TM[TaskManager]
  TM --> TR[TaskRunner<br/>observe-decide-act-verify]
  TR --> PL[Planner<br/>strategic / tactical / action]
  TR --> OBS[Observer]
  TR --> EX[ActionExecutor<br/>security boundary]
  TR --> MEM[Memory engine]
  PL --> RT[LLM Router]
  RT --> PR[Provider adapters<br/>Gemini · Groq · OpenRouter · Cerebras · Ollama · Cohere]
  EX --> POL[PolicyEngine]
  EX --> APR[ApprovalService]
  EX --> AUD[AuditLog]
  EX --> KS[KillSwitch]
  EX --> REG[ToolRegistry]
  REG --> T1[browser tools] --> CM[ComputerManager]
  REG --> T2[filesystem tools] --> PG[PathGuard]
  REG --> T3[terminal/dev tools] --> CP[CommandPolicy]
  REG --> T4[MCP tools]
  CM --> BR[Playwright BrowserSession]
  CM --> DS[DesktopSession]
  OBS --> CM
  OBS --> PER[Perception<br/>DOM · a11y · OCR · diff]
  MEM --> DB[(SQLite / PostgreSQL)]
  MEM -. optional .-> QD[(Qdrant)]
  TM --> DB
  AUD --> DB
```

## Dependency direction (enforced by convention, checked in review)

```
api → services → agent → {llm, tools, memory, skills, computer, perception, security} → {core, config, database, observability}
```
Lower layers never import `api`, `services` or `agent`. Tools receive the computer manager through `ToolContext` (typed `Any`) to avoid import cycles. The runtime (`TaskManager`) and the composition root are typed against `ComputerManagerProtocol` (`computer/base.py`), which `ComputerManager` implements; tests can pass any object with the same methods.

**Errors** all live in `core/errors.py`, so every layer can raise and catch them without importing another layer. Layer-neutral bases have layer-specific subclasses: `CapabilityUnsupported` is the base, `LLMCapabilityUnsupported` (an `LLMError`, so the router falls back to the next model) is raised by `llm/`, and `ComputerCapabilityUnsupported` (a `ComputerError`) is raised by `computer/`. `BillingRequired` (HTTP 402) is an `LLMError` in core, re-exported from `app.llm.providers` for compatibility.

## Core loop (one task)

```mermaid
sequenceDiagram
  participant R as TaskRunner
  participant P as Planner (LLM)
  participant O as Observer
  participant E as ActionExecutor
  participant H as Human
  R->>P: make_plan(objective, tools, memory)
  P-->>R: Plan (subtasks, deps, postconditions)
  loop until finished / budget exhausted
    R->>O: observe()
    O-->>R: elements + text (wrapped as untrusted) + screenshot
    R->>P: next_action(plan, subtask, working memory, observation, last result)
    P-->>R: NextAction (act | subtask_done | finish | replan | ask_user | give_up)
    alt act
      R->>E: execute(tool, args)
      E->>E: validate args · kill switch · policy
      opt needs approval
        E->>H: approval request
        H-->>E: approve / deny / timeout
      end
      E->>E: run with timeout → verify postcondition → audit
      E-->>R: ActionResult
    else subtask_done / finish
      R->>P: verify(claim, postconditions, evidence)
      P-->>R: VerificationVerdict (fail-closed)
    end
    R->>R: checkpoint
  end
  R->>P: report() → honest completed / incomplete
```

### Planning hierarchy
- **Strategic and tactical** (`Planner.make_plan`): a single structured call returns a `Plan`. That plan is a strategy summary plus 1–20 subtasks, each with dependencies, priority, preconditions, postconditions and a step budget. The plan is validated: ids must be unique, every dependency must exist, and there must be no cycles.
- **Action** (`Planner.next_action`): one structured `NextAction` per step. The decision vocabulary is closed (`act`, `subtask_done`, `finish`, `replan`, `ask_user`, `give_up`).
- **Why structured output instead of native tool calling?** Free-tier models differ in how well they support tool calling, and some providers (Groq, Cerebras) cannot combine tools with `response_format`. Structured JSON validated by Pydantic is the most portable option. The executor validates tool arguments against each tool's own schema regardless (ADR-0003).
- Only concise rationales are stored, never free-form chain-of-thought.

### Verification and honesty
- **Action level:** every state-changing tool implements `verify()` as a deterministic postcondition check, for example a file sha256 read back, a field value, a page fingerprint change, or the exit code.
- **Subtask and task level:** an independent verification call judges the claim against recorded evidence. **It fails closed:** if the verifier is unavailable, the claim is rejected.
- A task becomes `completed` only after final verification passes. The completed and incomplete lists come from plan state, not from model prose.

### Recovery
`agent/recovery/policy.py` classifies errors into a strategy: `retry`, `reobserve`, `change_approach`, `replan` or `abort`. The resulting hint goes into working memory. An identical failing action (same tool and args) is blocked after 2 failures, 3 consecutive failures trigger a replan, and replans are capped by `max_replans`. Per-subtask and per-task step budgets and a task wall-clock timeout bound everything.

### State, checkpoints, resume
- The task lifecycle is an explicit state machine (`agent/state/machine.py`): `pending → planning → running ⇄ waiting_approval / paused → completed | failed | cancelled`, plus `interrupted`.
- After every step a checkpoint stores the plan, a working-memory snapshot, failure counters and evidence.
- On startup, tasks that were active are marked `interrupted`. Steps that were mid-flight are marked failed with *outcome unknown*, and on resume the planner is told to check the state before repeating them. Non-idempotent actions are never blindly replayed.
- On resume, `_reconcile_after_restart` rebuilds each subtask's action history from the step rows, including steps newer than the last checkpoint, so the planner sees what was already done. Replaying a non-idempotent action whose outcome is unknown, with identical arguments, is refused until another action has succeeded. A task that crashed before its first checkpoint still resumes from its stored plan.
- Step error codes: `interrupted` (outcome unknown), `stopped_before_run` (cancelled or paused before the tool ran), `delegation_stopped` (a child was cancelled).
- When **every** model candidate fails with a rate-limit, unavailable or timeout error, planning, action, verify and replan calls wait and retry a bounded number of times (20 s, then 45 s) before failing the task.

### Multi-agent delegation (optional, `options.delegate`)
Plan subtasks can carry an `assigned_agent` role: research, coding, browser, data_analysis, verification or reporting. Each delegated subtask runs as a **child task** with role-specific tool subsets (the verification role gets read-only tools). Children share the same executor, policy and audit trail. Execution is sequential by default; with `options.parallel`, only subtasks whose dependencies are satisfied run concurrently, each in its own browser session.
- The planning prompt lists the roles only when `delegate=true`. Unknown roles fall back to the coordinator, so a child never gets every tool.
- Delegation is re-checked every loop iteration, so subtasks unblocked later or added by a replan are delegated too.
- Delegate steps end `succeeded` or `failed` with `child_task_id`. The parent verifies from the children's real tool results, not only their summaries.
- A child records `parent_subtask_id`. Resuming a parent resumes its interrupted child, or reuses the child's result, instead of redoing the work. Pause and resume pass down to running children.

## Engines

| Module | Responsibility | Key types |
|---|---|---|
| `llm/` | Provider-independent model access, capability routing, retries and fallback, usage tracking | `LLMProvider`, `ModelInfo`, `LLMRouter`, `catalog.yaml` |
| `computer/` | Environment sessions: Playwright browser, desktop (macOS: Quartz CGEvent + Accessibility API via pyobjc; Linux X11: mss + xdotool) | `ComputerSession`, `ComputerManager`, `Observation`, `DisplayGeometry` |
| `perception/` | Layered perception (a11y/DOM → OCR → optional VLM), grounding, before/after diff | `PerceptionEngine`, `find_element`, `diff` |
| `tools/` | Typed, permission-annotated capabilities | `Tool`, `ToolSpec`, `ToolRegistry` |
| `security/` | Permissions, policy, approvals, audit, sandbox, kill switch, injection defenses | `PolicyEngine`, `PathGuard`, `CommandPolicy` |
| `memory/` | Working, episodic and semantic/preference memory with provenance and conflict handling | `MemoryStore`, `WorkingMemory` |
| `skills/` | Reusable validated workflows; proposal from demonstrations; validation before trust (builtins included: they install as `proposed` and become `validated` only by passing a real run) | `SkillDefinition`, `SkillRunner`, `validate_skill` |
| `agent/` | Planner, runtime loop, executor, recovery, delegation | `TaskRunner`, `TaskManager`, `ActionExecutor` |

### macOS desktop backend
`computer/desktop/session.py::DesktopSession` picks a backend per host. On macOS with the `macos` extra it delegates to `computer/desktop/macos.py`:
- **`MacHost`** is a thin protocol over OS primitives, implemented by **`PyObjCHost`**:
  - permission probes: `AXIsProcessTrusted`, `CGPreflightScreenCaptureAccess`;
  - cursor and display geometry: `CGEventGetLocation`, `CGDisplayBounds`, pixel width for the backing scale;
  - frontmost app: AX `AXFocusedApplication`, then the front layer-0 window from `CGWindowListCopyWindowInfo`, then `NSWorkspace`;
  - screenshots: mss, or `screencapture -x -m` via argv;
  - a bounded BFS over the focused window's AX tree plus the top-level menu bar (≤400 nodes, depth ≤30, a 1.5 s budget, a 0.25 s messaging timeout per element);
  - raw CGEvents for mouse, scroll wheel (pixel units), keys with modifier flags, and unicode strings.

  Tests replace it with a fake (`tests/macos_fakes.py`).
- **`MacDesktop`** holds the logic:
  - capability honesty (permissions plus the `AURA_DESKTOP_HOST_CONTROL` opt-in);
  - element refs `e1..eN` mapped to AX frames. Clicks go to the frame center; frameless elements use `AXPress`;
  - the failsafe corner;
  - input sequences.
- **Coordinates.** Everything the model sees (element bboxes, click x/y, scroll distances) is in the pixel space of the latest screenshot. Retina captures are downscaled to point resolution, and `Observation.display` (`DisplayGeometry`) records the screen size in points, the backing scale and the image size. `to_points()` converts every model coordinate before a CGEvent is posted, so a downscaled screenshot still lands correctly.
- **Tools** (`tools/desktop/`):
  - `desktop_observe` and `desktop_screenshot` (READ);
  - `desktop_click`, `desktop_type`, `desktop_press_keys`, `desktop_scroll`, `desktop_drag` and `desktop_open_app` (EXECUTE, escalating per call through `tools/desktop/risk.py`; see `docs/security.md`).

  They reach the session via `ctx.computer.desktop()` and run only through the `ActionExecutor`. The runtime offers them only for tasks with `environment="desktop"`.
- **Observation.** `agent/runtime/observer.py` renders the coordinate space and warnings as trusted metadata. Everything read from the screen goes inside one `wrap_untrusted` block: app name, window titles, elements with positions, and text.
- **Status.** `ComputerManager.status()["desktop"]` includes `platform`, `accessibility`, `screen_recording`, `host_control`, `responsible_app` and `python`. The dashboard turns these into setup hints.

## Persistence
- **SQL** (SQLite in development, PostgreSQL in Compose and production): tasks, steps (the execution audit), checkpoints, approvals, audit log, LLM calls, memories, skills and screenshot metadata. The schema is managed by Alembic, and migrations run automatically on startup.
- **Vectors:** embeddings are stored with each memory row and searched with numpy cosine similarity, which suits a single-user agent. Qdrant is an optional adapter, enabled when `AURA_QDRANT_URL` is set.
- **Embedding input type:** `LLMRouter.embed(texts, input_type=...)` takes an optional `"query"` / `"document"` hint for asymmetric retrieval models. Cohere maps it to `search_query` / `search_document`. Gemini follows the model quirk `embed_task_mode`: `prefix` (gemini-embedding-2, which rejects `task_type`) prepends the documented task prefix, and `task_type` (gemini-embedding-001) calls the native `batchEmbedContents` route with `RETRIEVAL_QUERY` / `RETRIEVAL_DOCUMENT`. Other providers ignore it. `RouterEmbedder` (services) forwards it. The memory store does not pass it yet, so memory currently embeds with the provider default (no hint) for both writes and searches.
- **Redis** is not required. The in-process `EventBus` handles live fan-out in a single process (ADR-0002).

## Observability
- structlog JSON or console logs, with secret redaction on every event.
- Every LLM call is recorded: provider, model, purpose, tokens, latency, retries, error code, and cost, which stays `null` when unknown.
- The audit log covers the full requested → decided → approved → result chain.
- Every step is persisted with an optional screenshot and streamed over the WebSocket.
- `/api/health` returns per-dependency checks.
- **OpenTelemetry (optional):** with `AURA_OTEL_ENABLED=true` and the `otel` extra installed (`pip install -e ".[otel]"`), `observability/tracing.py` sets up an SDK tracer provider with an OTLP/HTTP exporter (`AURA_OTEL_ENDPOINT`). FastAPI is instrumented (one server span per request; the WebSocket is excluded), and `TaskManager` wraps every task run, children included, in an `aura.task.run` span (`aura.task_id`, `aura.agent_role`, `aura.task.success`). Child task spans nest under their parent. Runtime code only uses the tiny `span()` helper, which is a no-op when tracing is disabled or the packages are missing, so nothing depends on OpenTelemetry at import time. Span attributes carry ids and outcomes only, never content or secrets.

## Integrations
- **MCP** tool servers are off by default. With `AURA_MCP_ENABLED=true`, the container builds the MCP manager, starts the servers in `<data_dir>/mcp_servers.json` at startup and registers their tools behind the same executor and policy as built-in tools. When it is false, no MCP code runs and no server process is started.
