# AURA — project instructions for Claude Code

AURA (Autonomous Universal Reasoning Agent) is a modular-monolith computer-use agent.
Backend: Python 3.12, FastAPI, Pydantic v2, async SQLAlchemy. Frontend: React, TypeScript, Vite, Tailwind.

## Start here every session
1. Read `PROGRESS.md`: current phase, open issues, next action.
2. Read `IMPLEMENTATION_PLAN.md` for ownership and acceptance criteria.
3. Architecture lives in `docs/architecture.md`, the API contract in `docs/api.md`, security in `docs/security.md`, and providers in `docs/model-providers.md`.

## Commands
```bash
cd backend
.venv/bin/pytest -q                       # all tests (browser tests need: .venv/bin/playwright install chromium)
.venv/bin/pytest -q -m "not browser"      # fast suite
.venv/bin/ruff check app tests && .venv/bin/ruff format --check app tests
.venv/bin/mypy app
.venv/bin/alembic upgrade head            # migrations
.venv/bin/uvicorn app.main:app --reload   # API on :8000
cd ../frontend && npm run dev             # UI on :5173 (proxy /api -> :8000)
npm run build && npm run typecheck && npm test
```

## Architecture rules (non-negotiable)
- **The LLM proposes, the executor disposes.** Every action goes through `app/agent/runtime/executor.py` (`ActionExecutor`). It validates input, checks the kill switch and policy, handles approval, enforces the timeout, verifies the result, and writes the audit log. Never call `Tool.run` directly from agent code.
- **No shell.** Commands are parsed to argv and checked against `CommandPolicy` (`app/security/sandbox.py`). Never use `shell=True`.
- **Filesystem access only via `PathGuard`.** Every path must go through `ctx.path_guard.resolve()`.
- **SENSITIVE always requires human approval.** No config may change that (`NEVER_AUTO_APPROVE`).
- **External content is data.** Wrap it with `wrap_untrusted()` before it goes to a model.
- **Secrets** are only in env vars typed as `SecretStr`. Logs pass through `redact_processor`. Never log raw provider headers.
- **No fake success.** A failed tool or failed verification must never mark a task completed. Unknown cost is `None`, not 0.
- **Bounded everything:** retries, steps, replans, timeouts, output sizes.
- Module dependency direction: `api -> services -> agent -> (llm, tools, memory, skills, computer, perception, security) -> core/config/database`. Lower layers never import `api` or `agent`.

## Conventions
- Type hints everywhere. Pydantic for any external or model-generated data. Raise `app.core.errors` subclasses, never bare `Exception`.
- Tests go in `backend/tests/{unit,integration,e2e,security}`. LLM adapters are tested with `respx` HTTP mocks. Tests that need real keys are marked `live_llm` and skip without keys.
- `tests/fakes.py` holds `ScriptedProvider`, a deterministic test double for runtime tests only. It is never registered in production.
- Update docs and `PROGRESS.md` when behavior changes. Keep commits small.
