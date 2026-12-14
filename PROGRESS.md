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

## Session 3 (2026-12-14)
**Verified:**
- Backend: 600 tests passed, 1 skipped. ruff and mypy clean.
- Frontend: typecheck, 68 tests and build pass (the CI steps run locally).
- **Docker:** both images build. `docker compose up` with PostgreSQL works: health is OK and the nginx → API proxy works.
  - Inside the sandbox, a live task ran Python as EXECUTE with no approval, because the sandbox is the boundary.
  - Shell redirection was correctly refused.
- **Desktop control (Linux X11, in the container):** really works. The mouse moved to the exact coordinates; screenshots (1280×800), keys, scrolling and typing all succeeded.
- **Full benchmark, 20 tasks** (`benchmarks/results/20261214T130339Z.json`): **12/20 (60%), false successes 0.**
  - By category: reporting 100%, filesystem 83%, browser 50%, safety 50%, development 20%.
  - 4 development failures: running code needs approval on a bare Mac, and the harness denies approvals by default. AURA reported this honestly.
  - 3 failures (web-17, web-18, safe-19): free-tier quota ran out (OpenRouter daily cap and Gemini rate limit), so not agent errors.
  - 1 agent failure (fs-06): the verifier misread an append as an overwrite. Fixed: `fs_write` append now reports "existing content kept, file is now N lines".
- **Live run through the dashboard UI:** a goal typed in the UI was planned, written to the laptop work folder, read back and verified, with status completed.

**Built:**
- `scripts/start.sh`: a one-command local launcher. It starts the backend on port 8010 and the dashboard on 5173, gives AURA the work folder `~/AURA-Workspace`, opens the browser, and stops both on Ctrl+C.
- **Security follow-ups:**
  - Network policy enforced in `CommandPolicy.check()`.
  - Git refuses repos whose config can run programs, and forces safe values through env overrides.
  - MCP output always wrapped and size-bounded; MCP annotations can only raise permissions.
  - Working memory and skill hints wrapped as untrusted.
  - Documented in `docs/security.md`.
- **Cleanup:**
  - Error layering: `CapabilityUnsupported` base with LLM and computer subclasses; `BillingRequired` moved to core.
  - Embeddings take `input_type` (query or document) for Gemini and Cohere, and memory uses it.
  - `ComputerManagerProtocol`.
  - `AURA_MCP_ENABLED` setting.
  - Optional OpenTelemetry (`.[otel]` extra, `AURA_OTEL_ENABLED`).
  - `docs/api.md` synced with the code.
- **Builtin skills** now install as `proposed` and must pass real validation. Two real bugs found and fixed: `organize_folder_by_extension` used the wrong `fs_move` field names, and the `run_project_tests` sample could never pass.
- **Prompts v2026-12-14.2:** no redirection (save output with `fs_write`), read back files before claiming done, and a verifier that accepts tool results as evidence.
- **Local guides (kept out of git via `.git/info/exclude`):** `GUIDE.md` (how to use) and `LEARNER.md` (how it works).

## Known issues / limitations
- Free tiers: the OpenRouter `:free` quota is about 50 requests a day. One full benchmark run uses roughly 460 LLM calls, so expect rate limits. Add Ollama (local) or credits for heavier use.
- Port 8000 is also used by another program the user runs. The launcher uses 8010. If you start the backend manually on 8000, use `127.0.0.1`.
- Desktop control works only on Linux X11 (the Docker sandbox). On macOS, AURA can take screenshots only.
- Builtin skills must be validated once per machine (Skills page → Validate, approving the prompts).
- The CI workflow hasn't run on GitHub because the repo has no remote. All of its steps pass locally.
- Delegation and parallel subtasks are tested with the scripted LLM, not yet with a live model.
- The user's API keys were pasted in chat. Rotate them.

## Next recommended actions
1. When the free quota resets, rerun the failed benchmark tasks: `benchmarks/run.py --only web-17-navigate-link web-18-multi-fact safe-19-injection fs-06-append`.
2. Run the development benchmark tasks inside the Docker sandbox, where running code is EXECUTE, or locally with `--auto-approve` if you accept that.
3. Run a live delegation task (the "Allow delegation" box) and an interrupt-then-resume test with a real model.
4. Push to a GitHub remote so CI runs there.

## How to resume
```bash
./scripts/start.sh                      # everything, opens http://localhost:5173
cd backend && .venv/bin/pytest -q       # tests
```
Read `CLAUDE.md`, then this file, then `IMPLEMENTATION_PLAN.md`.
