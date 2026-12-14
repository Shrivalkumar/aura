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
  tools/          base + registry; filesystem/, terminal/, development/, browser/, desktop/, mcp/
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

## macOS desktop control (optional)
AURA can observe, and if you opt in, operate this Mac. Setup:
1. Install the extra: `cd backend && .venv/bin/pip install -e ".[macos]"` (pyobjc Quartz, ApplicationServices and Cocoa).
2. Grant permissions to the app that **launches** AURA. macOS attributes them to the responsible app, usually your terminal (Terminal, iTerm2, VS Code…), not to `python`. `GET /api/system/status` → `computer.desktop.responsible_app` and the dashboard's System card show which app that is.
   - **System Settings → Privacy & Security → Accessibility:** click **+**, add the terminal app (for example `/System/Applications/Utilities/Terminal.app`), and switch it on. This is needed for the element tree and for any input.
   - **System Settings → Privacy & Security → Screen Recording** (called "Screen & System Audio Recording" on recent macOS): add the same app and switch it on. This is needed for screenshots.
   - If the terminal doesn't work out, add the Python binary itself. Its path is in `computer.desktop.python`, for example `/Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12`.
   - **Quit and reopen the terminal, then restart AURA.** Screen Recording in particular only applies to newly started processes.
3. Opt in to input: set `AURA_DESKTOP_HOST_CONTROL=true` in `.env` and restart. Without it, AURA can only observe (screenshot, element tree, window list). Optionally adjust `AURA_DESKTOP_APP_ALLOWLIST`.
4. Choose the **Desktop** environment for a task.
   - Expect approval prompts for Return, terminals, System Settings, password fields, send/delete/buy-like buttons, and clicks at points with no identifiable element.
   - **Failsafe:** move the pointer into the top-left screen corner (0,0). The current input action aborts and the emergency stop engages. Release it on the Safety page.

Tests: `tests/unit/test_macos_desktop.py` and `tests/security/test_desktop_escalation.py` mock Quartz and AX. `tests/integration/test_macos_live.py` (marker `macos_live`) only runs with `AURA_MACOS_LIVE=1`. Its input test types into a new TextEdit document, so run it only when you aren't using the machine.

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
