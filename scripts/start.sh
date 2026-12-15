#!/usr/bin/env bash
# Start AURA locally (backend API + dashboard) with one command, then open the dashboard.
#
#   ./scripts/start.sh                       # work folder: ~/AURA-Workspace
#   ./scripts/start.sh --workspace ~/Projects/demo
#   ./scripts/start.sh --workspace ~/AURA-Workspace --workspace ~/Desktop   # several folders (first = default)
#   ./scripts/start.sh --port 8010           # backend port (default 8010, avoids anything on 8000)
#   ./scripts/start.sh --no-open             # don't open the browser
#
# Press Ctrl+C to stop both. Running tasks become "interrupted" and can be resumed later.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT=8010
WORKSPACES=()
OPEN=1

while [[ $# -gt 0 ]]; do
  case "$1" in
    --workspace) WORKSPACES+=("$2"); shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --no-open) OPEN=0; shift ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

[[ ${#WORKSPACES[@]} -eq 0 ]] && WORKSPACES=("${HOME}/AURA-Workspace")

# --- safety: never let the agent loose on the home folder or the system root
RESOLVED=()
for w in "${WORKSPACES[@]}"; do
  w="${w/#\~/$HOME}"
  w="$(mkdir -p "$w" && cd "$w" && pwd)"
  if [[ "$w" == "$HOME" || "$w" == "/" ]]; then
    echo "Refusing to use $w as a workspace. Pick a dedicated folder." >&2
    exit 1
  fi
  case "$ROOT/" in "$w"/*)
    echo "note: $w contains AURA itself ($ROOT). That folder stays protected: the agent can't edit AURA's own files." ;;
  esac
  RESOLVED+=("$w")
done
WS_JSON="$(printf '"%s",' "${RESOLVED[@]}")"; WS_JSON="[${WS_JSON%,}]"

# --- prerequisites
[[ -x "$ROOT/backend/.venv/bin/uvicorn" ]] || {
  echo "Backend not installed. Run: cd backend && python3.12 -m venv .venv && .venv/bin/pip install -e '.[dev,perception,mcp]' && .venv/bin/playwright install chromium" >&2
  exit 1
}
[[ -d "$ROOT/frontend/node_modules" ]] || { echo "Installing frontend dependencies..."; (cd "$ROOT/frontend" && npm install); }
[[ -f "$ROOT/.env" ]] || echo "warning: no .env file. Copy .env.example to .env and add an API key, or tasks will fail." >&2

if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "Port $PORT is already in use. Try: $0 --port 8020" >&2
  exit 1
fi

LOGDIR="$ROOT/backend/data/logs"; mkdir -p "$LOGDIR"
PIDS=()
cleanup() {
  echo; echo "Stopping AURA..."
  for p in "${PIDS[@]:-}"; do [[ -n "$p" ]] && kill "$p" 2>/dev/null || true; done
  wait 2>/dev/null || true
  echo "Stopped."
}
trap cleanup EXIT INT TERM

echo "Folders AURA can touch: ${RESOLVED[*]}  (new files go to ${RESOLVED[0]} unless you name another folder)"

# --- backend (reads keys from .env; workspace set for this run only)
(
  cd "$ROOT/backend"
  AURA_WORKSPACE_DIRS="$WS_JSON" \
  AURA_CORS_ORIGINS='["http://localhost:5173","http://127.0.0.1:5173"]' \
    exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
) >"$LOGDIR/backend.log" 2>&1 &
PIDS+=($!)

printf "Starting backend on http://127.0.0.1:%s " "$PORT"
for _ in $(seq 1 60); do
  curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1 && break
  kill -0 "${PIDS[0]}" 2>/dev/null || { echo; echo "Backend failed to start. Log:" >&2; tail -30 "$LOGDIR/backend.log" >&2; exit 1; }
  printf "."; sleep 1
done
curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null || { echo; echo "Backend did not become healthy; see $LOGDIR/backend.log" >&2; exit 1; }
echo " ok"

# --- dashboard
(
  cd "$ROOT/frontend"
  AURA_BACKEND_URL="http://127.0.0.1:$PORT" exec npm run dev -- --port 5173 --strictPort
) >"$LOGDIR/frontend.log" 2>&1 &
PIDS+=($!)

printf "Starting dashboard "
for _ in $(seq 1 60); do
  curl -sf "http://localhost:5173/" >/dev/null 2>&1 && break
  kill -0 "${PIDS[1]}" 2>/dev/null || { echo; echo "Dashboard failed to start (is port 5173 busy?). Log:" >&2; tail -30 "$LOGDIR/frontend.log" >&2; exit 1; }
  printf "."; sleep 1
done
echo " ok"

echo
echo "  AURA is running →  http://localhost:5173"
echo "  Logs: $LOGDIR/{backend,frontend}.log"
echo "  Press Ctrl+C to stop."
[[ $OPEN -eq 1 ]] && open "http://localhost:5173" 2>/dev/null || true

wait
