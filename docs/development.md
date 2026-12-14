# Development guide

## Layout
```
backend/app/
  api/            FastAPI routers (one per area) + deps (auth)
  services/       composition root (container.py), memory/skill adapters
  agent/          planner/, runtime/ (loop, executor, manager, observer, skill_task), state/, recovery/, delegation/
  llm/            base contract, providers/, registry, router, catalog.yaml
  computer/       browser/ (Playwright), desktop/, manager.py
  perception/     screenshots, ocr, grounding, accessibility, diff, engine
  tools/          base + registry; filesystem/, terminal/, development/, browser/, mcp/
  memory/         store, retrieval/, working/, episodic/
  skills/         models, store, runner, proposer, matching, builtin/*.yaml
  security/       permissions, policy, approvals, audit, sandbox, killswitch, injection
  database/       models + session ; alembic/ holds migrations
frontend/src/     components, features, hooks, pages, services, types
```

## Everyday commands
```bash
cd backend
.venv/bin/pytest -q                      # everything
.venv/bin/pytest -q -m "not browser"     # skip Playwright tests
.venv/bin/pytest -q tests/e2e            # e2e scenarios
.venv/bin/ruff check app tests && .venv/bin/ruff format app tests
.venv/bin/mypy app
.venv/bin/alembic revision --autogenerate -m "describe change"   # after editing database/models.py
.venv/bin/alembic upgrade head
```

## Adding a tool
1. Subclass `app.tools.base.Tool`. Define:
   - `spec`: a `ToolSpec` with name, description written for the LLM, permissions, category, timeout, reversible and idempotent flags
   - `Input`: a Pydantic model with `Field(description=...)` on every field
   - `Output`: a subclass of `ToolOutput`, including a short `summary`
2. Implement `run()`. Resolve every path through `ctx.path_guard.resolve()`. Run every command through `tools.terminal.runner.run_command()`. Wrap external text with `wrap_untrusted()`.
3. Implement `verify()` for anything that changes state, as a deterministic postcondition check.
4. If some arguments make the call more dangerous, override `permissions_for()`. It may only add permissions.
5. Add the tool to the group's `build_*_tools()`, then write unit tests and security tests.

## Adding an LLM provider or model
Most providers are OpenAI-compatible. Add a subclass in `llm/providers/` and an entry in `catalog.yaml` (models, capabilities, quirks, routing). Users can override the catalog without code changes via `AURA_LLM_CONFIG_FILE`. Test with `respx` mocks. A real-key test goes under `@pytest.mark.live_llm`.

## Testing the agent loop without a model
`tests/fakes.py::ScriptedLLM` returns scripted structured outputs. They can be computed from the prompt, for example by reading element refs from the observation. `tests/runtime_harness.py` wires the real runtime around it. `tests/e2e/conftest.py` does the same with the full container: real tools, a real browser and a real database.

## Conventions
See `CLAUDE.md`. In short: the executor is the only path to running an action, nothing runs in a shell, SENSITIVE always needs approval, there is no fake success, everything is bounded, and errors come from `app.core.errors`.
