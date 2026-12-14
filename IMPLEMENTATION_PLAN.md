# AURA Implementation Plan

Status is tracked in `PROGRESS.md`. This file holds the plan: phases, tasks, ownership, dependencies and acceptance criteria.

## Delegation approach
Claude Code subagents (the Agent tool) run in parallel, one per workstream, each with **exclusive directory ownership** so no two workers edit the same files. Contracts (`tools/base.py`, `llm/base.py`, `computer/base.py`, `memory/base.py`, `database/models.py`, `docs/api.md`) were written by the architect first and are frozen for workers. Workers send contract-change requests back to the architect. Reusable role definitions are in `.claude/agents/`. Experimental agent teams were not assumed.

| Role | Owns |
|---|---|
| Principal Architect (lead session) | contracts, `security/*`, `agent/*`, `api/*`, `services/*`, `database/*`, alembic, docs, integration, CI, deployment |
| AI/LLM Engineer | `llm/providers/*`, `llm/registry.py`, `llm/router.py`, `llm/catalog.yaml` |
| CV & Interaction Engineer | `computer/browser|desktop/*`, `computer/manager.py`, `perception/**`, `tools/browser/*` |
| Tools Engineer | `tools/filesystem|terminal|development|mcp/*` |
| Memory & Learning Engineer | `memory/**` (except base), `skills/**` |
| Frontend Engineer | `frontend/**` |
| Security Engineer / QA | independent review of security-sensitive code; `tests/security`, `tests/e2e`, `benchmarks/` |

## Task dependency graph

```mermaid
flowchart TD
  C[Contracts & config] --> L[LLM providers + router]
  C --> B[Browser/perception + browser tools]
  C --> T[FS/terminal/dev/MCP tools]
  C --> M[Memory + skills]
  C --> S[Security: policy, approvals, audit, executor]
  C --> API[API contract docs/api.md] --> FE[Frontend]
  S --> RT[Runtime loop, planner, recovery, checkpoints]
  L --> RT
  RT --> INT[Container + API integration]
  B --> INT
  T --> INT
  M --> INT
  INT --> E2E[E2E scenarios + benchmarks]
  FE --> E2E
  INT --> DEP[Docker, CI, sandbox image]
  E2E --> REV[Independent security review]
```

## Phases

### Phase 0 — Research & architecture ✅
Deliverables: `docs/architecture.md`, `docs/security.md`, `docs/model-providers.md` (verified 2026-12-14), `docs/development.md`, `docs/decisions/0001-0006`, this plan, `CLAUDE.md`, `.claude/agents/`.

### Phase 1 — Functional foundation
Tasks: FastAPI app and lifespan, settings, structured logging with redaction, DB and Alembic, health checks, provider abstraction with ≥1 free provider, task create/status APIs, React shell.
Acceptance: backend starts; frontend starts; migrations run; one configured model responds (**requires a user-supplied key**); invalid credentials give an understandable error; keys never appear in logs (tested).

### Phase 2 — Computer interaction
Tasks: Playwright session, DOM/a11y element refs, screenshots, OCR, desktop adapter (honest capabilities), action executor, action verification.
Acceptance: open browser → navigate → screenshot → identify elements → act → verify the resulting state (browser tests against a local fixture site).

### Phase 3 — Autonomous loop
Tasks: hierarchical planning, action selection, observe/act/verify, replanning, bounded retries, cancellation.
Acceptance: complete a multi-step browser workflow without scripted actions (e2e with a scripted LLM against the local site; live run with a real provider when a key is present).

### Phase 4 — Memory & skills
Acceptance: a preference stated in one task persists across restarts and is applied in a later task. Builtin skills validated; proposed skills require validation.

### Phase 5 — Advanced autonomy
Tasks: delegation to specialist agents, parallel independent subtasks, checkpoint recovery, improved diagnosis.
Acceptance: multi-tool task completes; an interrupted task resumes from its checkpoint without repeating completed work.

### Phase 6 — Security & reliability
Acceptance: unsafe actions are blocked or require the correct approval, even when malicious instructions are embedded in external content. Failure injection (429, timeouts, invalid output, browser crash, missing elements, DB failure) never produces a false success.

### Phase 7 — Evaluation & polish
Tasks: internal benchmark (≥20 tasks), replay from the persisted trace, dashboard polish, Docker deployment, CI, demo scenarios.
Rule: no performance claims without reproducible runs stored in `benchmarks/results/`.
