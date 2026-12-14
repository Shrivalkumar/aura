# AURA: Autonomous Universal Reasoning Agent

AURA is an open-source autonomous computer-use agent. You give it a goal in plain language. It plans subtasks, inspects the environment (browser, files, terminal), acts through a permission-checked executor, verifies each result from evidence, recovers from failures, and reports honestly what it did and did not complete.

> AURA is an autonomous agent, not AGI. It runs on **free-tier LLM APIs** (Gemini, OpenRouter, Cohere, Groq, Ollama).

## Highlights
- **Hierarchical planning:** a strategic plan, then dependency-ordered subtasks with postconditions, then one validated decision per step.
- **Observe → decide → act → verify loop.** It uses bounded retries and replanning, blocks identical failing actions, checkpoints after every step and resumes after a crash.
- **Fail-closed verification:** a task is `completed` only when an independent verifier confirms it from evidence.
- **Security boundary:** every action passes one executor that validates input, checks the kill switch, applies permission policy, asks for human approval, enforces a timeout, verifies and audits. `SENSITIVE` actions (submit, buy, send, delete) **always** need your approval. There is no shell: commands are allowlisted, paths are confined to the workspace, and external content is treated as untrusted data.
- **Perception:** Playwright DOM and accessibility element refs, screenshots, OCR, before/after diffs.
- **Memory:** working, episodic and semantic memory plus preferences, with provenance, conflict handling and hybrid (BM25 + vector) retrieval.
- **Skills:** reusable workflows that must pass validation before they're trusted, and can be proposed from successful tasks.
- **Provider-independent LLM routing:** routes by capability, with fallbacks across providers, cooldowns after rate limits and usage tracking. Cost is shown as unknown when it isn't known.
- **Dashboard:** live execution timeline, live computer view, approvals, memory explorer, tool registry, model status, safety center and emergency stop.

## Quick start (local)
Requirements: Python 3.12+, Node 22+.

```bash
cp .env.example .env            # add at least one key: GEMINI_API_KEY / OPENROUTER_API_KEY / ...

cd backend
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev,perception,mcp]"
.venv/bin/playwright install chromium
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000   # migrations run automatically

cd ../frontend
npm install
npm run dev                     # http://localhost:5173
```

Try a task from the Command Center. For example, with environment `none`: *"Create notes/testing.md with a heading and three bullet points, then read it back to confirm."* Or with environment `browser` and a start URL: *"Extract the product names and prices from this page into reports/prices.md."*

The agent's workspace defaults to `backend/data/workspace/`. Change it with `AURA_WORKSPACE_DIRS`. The agent cannot touch anything outside it.

## Docker (sandboxed)
```bash
docker compose up --build       # UI http://localhost:8080 ; API http://127.0.0.1:8000
```
The backend runs as an unprivileged user with all capabilities dropped, a read-only root filesystem, resource limits and a virtual X display. Only `./workspace` is mounted. See [docs/security.md](docs/security.md) for what a container does and does not protect against. Use a VM for untrusted workloads.

## Tests
```bash
cd backend && .venv/bin/pytest -q          # unit, integration, security, e2e (scripted LLM, real stack)
cd frontend && npm test && npm run typecheck && npm run build
```

## Documentation
| | |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Components, data flow, runtime loop |
| [docs/security.md](docs/security.md) | Threat model, permissions, sandboxing, residual risks |
| [docs/api.md](docs/api.md) | REST and WebSocket contract |
| [docs/model-providers.md](docs/model-providers.md) | Free LLM providers, limits and routing (with verification date) |
| [docs/development.md](docs/development.md) | Developer guide |
| [docs/decisions/](docs/decisions) | Architecture decision records |
| [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) and [PROGRESS.md](PROGRESS.md) | Roadmap and current status |

## Limitations (honest)
- Free-tier models are slow or rate-limited at times. Planning quality depends on which model is available.
- Desktop control (mouse and keyboard) works only on Linux X11, meaning inside the sandbox container. On macOS, AURA can take screenshots but cannot send input.
- Browser click sensitivity detection is heuristic. Use domain allowlists for untrusted sites.
- No benchmark results are published yet. None will be claimed without reproducible runs.

## License
MIT. See [LICENSE](LICENSE).
