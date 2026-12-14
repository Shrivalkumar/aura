# AURA console (frontend)

Operator dashboard for AURA: you submit tasks, watch the agent's screen and its execution
timeline live, approve or deny risky actions, and manage memory, skills, tools, models and safety.

Stack: Vite, React 19, TypeScript (strict), Tailwind CSS v4, react-router, TanStack Query, lucide-react.
Tests: Vitest and Testing Library (jsdom).

## Development

```bash
npm install
npm run dev          # http://localhost:5173 (proxies /api, including the /api/ws WebSocket, to :8000)
```

Start the backend first (`cd ../backend && .venv/bin/uvicorn app.main:app --reload`). The UI still
loads without it: each section shows its own "backend unreachable" state, and the event stream keeps
reconnecting with exponential backoff.

## Scripts

| Script | What it does |
|---|---|
| `npm run dev` | Vite dev server on port 5173 with the API proxy |
| `npm run build` | Type-checks, then writes a production build to `dist/` |
| `npm run preview` | Serves `dist/` on port 4173 |
| `npm run typecheck` | `tsc --noEmit` |
| `npm test` | Runs the Vitest suite once |
| `npm run test:watch` | Runs Vitest in watch mode |

## Configuration

| Variable | Where | Default | Purpose |
|---|---|---|---|
| `AURA_BACKEND_URL` | dev server env | `http://127.0.0.1:8000` | Target for the `/api` proxy (HTTP and WebSocket) |
| `VITE_API_BASE` | build-time env | empty (same origin) | Absolute API origin, e.g. `https://aura.internal`, when the UI is not served behind the same origin as the API |

**API token.** If the backend sets `AURA_API_TOKEN`, enter the token on the **Settings** page. It is kept
in `localStorage` (`aura.settings`), sent as `Authorization: Bearer <token>` on HTTP requests, and as
`?token=` on the WebSocket. Screenshots are fetched with `fetch` so the header can be attached.

**Theme.** Dark is the default. The toggle in the top bar switches to light, and the choice is saved
in the same settings key.

## Layout

```
src/
  types/api.ts            TypeScript types that mirror docs/api.md
  services/api.ts         Typed API client: ApiError, timeouts, bearer token, wsUrl()
  services/settings.ts    localStorage settings (token, theme)
  hooks/useApi.ts         TanStack Query hooks and mutations, one per endpoint
  hooks/useEventStream.ts WebSocket hook: reconnect with backoff and jitter, ping, stale detection
  hooks/useScreenshot.ts  Screenshot blob loader with a small object-URL cache
  lib/eventMerge.ts       Pure merge logic for WebSocket events (steps by id, status, approvals)
  features/events/        EventProvider: one socket per app, routes events into the query cache
  features/approvals/     Approval card, global toast stack, drawer
  features/tasks/         Composer, task table, execution timeline, plan, result, controls
  features/live/          Live computer view (latest/before/after screenshot, current action)
  features/system/        System summary, live event feed
  components/             Shared UI pieces: Button, Card, Badge/StatusPill, JsonView, Table, Tabs, Modal, states
  layout/                 App shell, sidebar, top bar, global kill switch
  pages/                  One file per route
  test/                   Test utilities (fetch mock, fake WebSocket) and fixtures
```

## Routes

| Path | Section |
|---|---|
| `/` | Command Center |
| `/live/:taskId?` | Live computer view (with no ID, it follows the newest active task) |
| `/tasks/:id` | Task inspector and execution timeline |
| `/memory` | Memory explorer |
| `/skills` | Skills |
| `/tools` | Tool registry |
| `/models` | Model configuration and usage |
| `/safety` | Safety center |
| `/settings` | API token and connection info |

## Behaviour notes

- **Live updates.** One WebSocket per app. `task.step` events are merged into the open task by step
  ID, and status, plan and result events patch the cached task and task lists. On `hello`, which is
  sent after every reconnect, all queries are refetched to cover events missed while disconnected.
  While the socket is down, an active task's detail is polled every 3 seconds.
- **Emergency stop.** The top-bar button engages it in one click, with no confirmation. Releasing it
  asks for confirmation first. The button stays visible and clickable when the backend is unreachable.
- **No invented data.** A missing cost shows as "unknown". Task results list completed and incomplete
  items exactly as the backend reports them. Rationale text is shown as the agent's stated reason,
  never as hidden reasoning.
