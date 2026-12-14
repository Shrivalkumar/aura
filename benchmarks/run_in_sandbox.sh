#!/usr/bin/env bash
# Run the benchmark INSIDE the hardened sandbox image (AURA_SANDBOXED=true), where running code is
# EXECUTE (the container is the boundary) instead of SENSITIVE. No approvals are auto-granted here:
# SENSITIVE actions (deletes, submits, ...) are still denied by the harness.
#
#   ./benchmarks/run_in_sandbox.sh                       # all tasks
#   ./benchmarks/run_in_sandbox.sh --category development
#   ./benchmarks/run_in_sandbox.sh --only dev-10-python-script
#
# Requires: docker, the aura-backend image (docker compose build backend), keys in .env.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE="${AURA_SANDBOX_IMAGE:-aura-backend}"
docker image inspect "$IMAGE" >/dev/null 2>&1 || { echo "image $IMAGE missing: run 'docker compose build backend'" >&2; exit 1; }
mkdir -p "$ROOT/benchmarks/results"

# The image's installed `app` package is used (no host code mounted), so results reflect the image build.
exec docker run --rm \
  --env-file "$ROOT/.env" \
  -e AURA_SANDBOXED=true \
  --user 10001:10001 --cap-drop ALL --security-opt no-new-privileges \
  --memory 3g --cpus 2 --tmpfs /tmp:size=512m \
  -v "$ROOT/benchmarks:/bench/benchmarks" \
  -v "$ROOT/backend/tests/e2e/site:/bench/backend/tests/e2e/site:ro" \
  --entrypoint /usr/bin/tini \
  "$IMAGE" -- sh -c 'Xvfb :99 -screen 0 1280x800x24 >/dev/null 2>&1 & exec python /bench/benchmarks/run.py "$@"' sh "$@"
