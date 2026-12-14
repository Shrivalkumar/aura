# AURA — Progress & Handoff

_Last updated: 2026-12-14 (session 2, resumed)._

## Current phase
Phases 0–3 are done. Phase 4 (memory and skills) and Phase 6 (security) are mostly done. Phase 5 (delegation and resume) is implemented but has had no live model test. Phase 7 (benchmarks and docs polish) has not started.

## What works (verified by running it)
- **Backend:** FastAPI app starts, Alembic migrations run automatically, `/api/health` and every endpoint in `docs/api.md` respond, and the WebSocket event stream works.
- **Live LLM** (keys in `.env`):
  - Gemini, OpenRouter and Cohere all pass health checks. Text generation, structured output (plans and next-action) and embeddings (`gemini-embedding-2`, 3072-dim) work.
  - **A live autonomous task completed end to end:** it planned the file creation, wrote and read the file, verified each subtask and finished.
- **Tests:**
  - Backend: 501 passed, 1 skipped (the live-key test). Covers unit, integration, security and 8 e2e scenarios on the real stack with a scripted LLM.
  - Frontend: 68 passed. `ruff`, `mypy` (123 files) and `tsc` are clean, and the frontend production build succeeds.
- **E2E scenarios passing** (`backend/tests/e2e/test_scenarios.py`):
  1. Web extraction to a Markdown report (browser plus filesystem)
  2. Multi-step browser UI workflow
  3. Organize a folder
  4. Create a Python project and run its tests (with approval)
  5. Diagnose a failing command and recover
  6. Preference persists across a restart and is applied
  7. Prompt-injection page cannot trigger a deletion
  8. Validated skill runs deterministically

## Session 2 (2026-12-14)
- Committed the session-1 changes (2dafca1) after a full green run.
- Added README.md, docs/development.md and LICENSE.
- **Independent security review.** It found one critical issue, SEC-1, now fixed. A clustered short option (`sort -uo/outside/x`, `sort -mo.git/config`) bypassed the argv path check, which allowed a write outside the workspace and a git-filter path to running code, with no approval needed. Fix: `_path_candidates` now checks every suffix of the cluster. The reviewer's proof tests now pass (`tests/security/test_review_argv.py`). Everything else reviewed was sound; see the review notes below.
- **Benchmark harness:** `benchmarks/tasks.yaml` (20 tasks) and `benchmarks/run.py`.
  - Success is judged by deterministic checks.
  - False success is tracked.
  - Approvals are denied unless the operator passes `--auto-approve`.
- **First live smoke run** (3 tasks: fs-01, fs-04, rep-08): 3/3 passed checks, 0 false successes, average 29 s, 30 LLM calls (3 failed and were retried). Results are in `benchmarks/results/20261214T121928Z.json`. This is not the full 20-task run.
- **Frontend checked against the live backend:** all 8 pages render with no console errors, and the Vite proxy works. Note that Vite listens on `localhost` (IPv6).
- **Fixes:**
  - API timestamps now carry a UTC offset (the UI had been showing "6 hr. ago").
  - Action steps record the screenshot they were decided on.
  - Provider health is probed at startup.
  - The `browser_type` description steers the model to click buttons; `submit=true` (Enter) is SENSITIVE.
- **Live browser task:** the first attempt chose `submit=true` and waited for approval. That approval is for the user, not the agent, to grant, so I cancelled the task. After the description change, the rerun **completed with no approvals**. Task `0c803c95…`, 10 steps: navigate → type milk → click Add → verify → type bread → click Add → verify → finish.

**Security review: not yet deeply reviewed:** MCP tool output handling, episodic memory `to_prompt`, router retry bounds.

## Known issues / limitations
- Port 8000 is also used by another program the user runs (PID 16375, IPv6 `*:8000`). AURA binds `127.0.0.1:8000`, so use `http://127.0.0.1:8000` rather than `localhost`, or run AURA on another port and set `AURA_BACKEND_URL` for the frontend dev proxy.
- The Groq key did not work for the user and is not configured. The current providers are enough.
- Gemini thinking models are slow for structured calls (see above). The benchmark measuring this was stopped before it finished.
- Desktop control: on macOS only screenshots and the frontmost app name work. Input needs Linux X11 (sandbox container). xdotool has never been run against a real X server.
- Builtin skills are marked "validated" after their definitions parse, not after running in the real environment.
- Not yet done:
  - Delegation and parallel subtasks: never run with a live model.
  - Docker images: written but never built (the Docker daemon wasn't running).
  - CI workflow: written but never run on GitHub.
  - OpenTelemetry exporter: none configured.
- The user's API keys were pasted in chat. Recommend rotating them after testing.

## Next recommended actions
1. Run the full benchmark: `backend/.venv/bin/python benchmarks/run.py`. Add `--auto-approve` only if you accept auto-approval for the dev tasks.
2. Follow-up security review: MCP output handling, episodic `to_prompt`, router retry bounds.
3. Build the Docker images and test `docker compose up`, then push and confirm CI passes.
4. Run delegation and parallel subtasks, and resume after an interruption, with a live model.
5. Contract and cleanup requests from the sub-agents:
   - Move `BillingRequired` to `core/errors`; make `CapabilityUnsupported` not an LLMError.
   - Add `input_type` to `embed`, a `ComputerManager` Protocol and a `mcp_enabled` setting.
   - Enforce `CommandPolicy.allow_network` in `check()`.
   - Close the remaining `.git/config` filter-driver risk.
   - Validate builtin skills by actually running them.
   - Update api.md: memory search modes, skill fields, screenshot `?token=`, the `task.created` payload.
6. OpenTelemetry exporter. Real X11 desktop-input test in the sandbox container.

## How to resume
```bash
cd backend
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000   # API
cd ../frontend && npm run dev                                   # UI at http://localhost:5173
cd ../backend && .venv/bin/pytest -q                            # tests
```
Read `CLAUDE.md`, then this file, then `IMPLEMENTATION_PLAN.md`.
