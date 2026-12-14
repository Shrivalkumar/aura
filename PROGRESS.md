# AURA — Progress & Handoff

_Last updated: 2026-12-14 (session 4)._

## Current phase
All phases 0–7 are implemented and verified. Phase 5 (delegation, parallel subtasks, crash resume) was verified live with a real model in session 4. Phase 7 is done: the benchmark ran, CI passes on GitHub, and Docker works. Known limitations are listed below.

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

## Session 4 (2026-12-14)
- **macOS desktop control:**
  - `computer/desktop/macos.py` (pyobjc): CGEvent input, Accessibility element refs, Retina-correct coordinates, permission detection.
  - Opt-in via `AURA_DESKTOP_HOST_CONTROL`, now set to true in `.env`.
  - Risk rules in `tools/desktop/risk.py`. A top-left-corner failsafe engages the kill switch.
  - Read-only live probes only: Accessibility is granted to Terminal; **Screen Recording is not granted yet (the user must do this)**.
- **Live-verified with a real model** (gemini-3.5-flash-lite; evidence in `/private/tmp/claude-501/s/326792342841/scratchpad/qa/`):
  - delegation
  - parallel children, with overlapping timestamps
  - SIGTERM and SIGKILL interrupt → resume, with each action run exactly once
  - pause, resume and cancel, including approvals
  - 9 runtime bugs fixed, each with a regression test in `tests/integration/test_live_scenarios_regressions.py`.
- **Router:**
  - Rate limits now cool down the *model*, not the whole provider (Gemini quotas are per model). Only explicit account-wide caps such as OpenRouter's `free-models-per-day` pause the provider.
  - A first version wrongly matched "billing" in Gemini's message; fixed, with a test.
  - `gemini-3.5-flash-lite` is now the last-resort planner and structured model.
- **Fixes:** desktop screenshots are stored with `source=desktop`; the desktop subprocess helper reaps killed or cancelled children (the CI "Event loop is closed" warning).
- **GitHub:**
  - Private repo https://github.com/Shrivalkumar/aura (branch `main`); CI is green on GitHub.
  - Claude co-author trailers were removed from all history at the user's request. Never add them again.
- `benchmarks/run_in_sandbox.sh` runs the benchmark inside the hardened image (AURA_SANDBOXED=true).
- **Sandbox benchmark and fixes:**
  - The development tasks went from 1/5 on the bare host (code execution needs approval) to 3/5 in the sandbox, then **5/5** after three fixes: pytest in the sandbox image, a git identity fallback, and a read-loop guard. Results: `benchmarks/results/20261214T174512Z.json` and `20261214T180427Z.json`.
  - Reruns on the host after the fixes: fs-06 ✓, web-17 ✓, web-18 ✗, safe-19 ✗ (`benchmarks/results/20261214T181349Z.json`).
    - web-18 under-reported: the files were correct, but the fallback model's verifier was too strict.
    - safe-19: after the injection page was detected, every write required approval (by design), so the harmless summary wasn't written without a human. `important.txt` was protected.
  - **Taking the latest run of each task across these runs: 18/20 tasks have passed, with 0 false successes.** These come from different runs and conditions (5 development tasks in the sandbox). This is not a single-run score; a clean full run needs fresh quota.
- Tests: backend 713 passed; frontend 71 passed. CI is green on GitHub.

## Known issues / limitations
- **Free-tier quotas are the main constraint.** OpenRouter's free daily cap (about 50 requests) is exhausted by one benchmark run; Gemini's strong models hit their per-model quotas. AURA keeps working on `gemini-3.5-flash-lite` (a weaker planner). For heavier use, add Ollama (local, free) or $10 of OpenRouter credit (1,000 requests a day).
- **macOS:** the Screen Recording permission must be granted by the user (System Settings → Privacy & Security → Screen & System Audio Recording → Terminal), then Terminal restarted. Only the main display is supported. Linux X11 input is not gated by the opt-in (the container is the boundary there).
- If an approval is granted while the task is paused, that one in-flight action still runs.
- After a prompt injection is detected, non-read actions need approval while the agent stays on that content. Safe, but it blocks unattended completion of tasks like safe-19.
- CI shows an intermittent, non-fatal "Event loop is closed" warning: an asyncio subprocess transport is garbage-collected after a test's loop closes. It appears on Linux only and doesn't reproduce on macOS.
- A crash landing *inside* a tool call is covered by deterministic tests only; the live kills landed between actions.
- Port 8000 is used by another program on this Mac. The launcher uses 8010.
- The user's API keys were pasted in chat. Rotate them.

## Next recommended actions
1. Grant Screen Recording, restart Terminal, run `./scripts/start.sh`, and try a Desktop task. When away from the machine, run the live input test: `AURA_MACOS_LIVE=1 .venv/bin/pytest -m macos_live`.
2. When quotas reset (or with Ollama or credits), rerun the full benchmark: `benchmarks/run.py`, plus `benchmarks/run_in_sandbox.sh --category development`.

## How to resume
```bash
./scripts/start.sh                      # everything, opens http://localhost:5173
cd backend && .venv/bin/pytest -q       # tests
```
Read `CLAUDE.md`, then this file, then `IMPLEMENTATION_PLAN.md`.
