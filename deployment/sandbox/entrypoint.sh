#!/bin/sh
set -eu
# Virtual display for desktop automation (never the host display)
Xvfb :99 -screen 0 1280x800x24 -nolisten tcp &
sleep 1
fluxbox >/dev/null 2>&1 &
exec uvicorn app.main:app --host "${AURA_API_HOST:-0.0.0.0}" --port "${AURA_API_PORT:-8000}"
