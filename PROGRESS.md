# AURA — Progress & Handoff

_Last updated: 2026-12-14 · Paused at the user's request._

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

## Changes since the last commit (61dcd52), not yet committed
- `backend/app/llm/catalog.yaml`:
  - Planning now routes to OpenRouter Nemotron-Ultra first.
  - Verification routes to `gemini-3.5-flash-lite`.
  - Gemini thinking models use `reasoning_effort: low`.
  - Reason: on 2026-12-14, Gemini thinking models took 40–110 s per structured call and often timed out.
- `backend/app/llm/providers/openai_compat.py`: new `extra_body` model quirk for catalog-set provider parameters.
- `backend/app/config/settings.py`: `llm_request_timeout_s` lowered from 90 to 60.
- `backend/app/agent/planner/prompts.py` and `backend/app/agent/runtime/loop.py`: the action prompt now lists the actions already taken in the current subtask and requires `subtask_done` once its postconditions are met. Before this, live models kept acting instead of advancing.
- `backend/app/security/injection.py`: no longer flags AURA's own `<untrusted_content>` wrapper as an injection. The bug made every write after a read require approval.
- `backend/app/security/sandbox.py`:
  - Blocks clustered short flags (`python -Bc`, `node -pe`) and `sort --compress-program`.
  - Compilers and `pip install` are marked `arbitrary_code`.
  - New public `is_forbidden_name()`.
- `pyproject.toml`: package-data for the YAML files.
- Tests updated or added for all of the above.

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
1. Commit the uncommitted changes listed above, after running `cd backend && .venv/bin/pytest -q` once.
2. Run live tasks in browser mode (for example, extract info from a site into a report) and tune prompts and routing.
3. Run an independent security review (`.claude/agents/security-reviewer.md`) on `security/`, `executor.py` and `tools/`.
4. Phase 7:
   - Benchmark harness with at least 20 tasks in `benchmarks/`, storing results in `benchmarks/results/`.
   - Write `README.md` and `docs/development.md` (both missing).
   - Build the Docker images and test `docker compose up`.
5. Run the frontend against the live backend (`cd frontend && npm run dev`) and fix any integration issues.

## How to resume
```bash
cd backend
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000   # API
cd ../frontend && npm run dev                                   # UI at http://localhost:5173
cd ../backend && .venv/bin/pytest -q                            # tests
```
Read `CLAUDE.md`, then this file, then `IMPLEMENTATION_PLAN.md`.
