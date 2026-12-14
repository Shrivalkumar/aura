# AURA backend + sandboxed computer-use environment.
# Runs as an unprivileged user with a virtual X display (Xvfb) so desktop
# automation never touches the host display. See docs/security.md.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright \
    DISPLAY=:99 AURA_SANDBOXED=true AURA_API_HOST=0.0.0.0 \
    AURA_DATA_DIR=/data AURA_WORKSPACE_DIRS='["/workspace"]'

RUN apt-get update && apt-get install -y --no-install-recommends \
      xvfb xdotool fluxbox git cmake make g++ nodejs npm tree curl ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY backend/pyproject.toml ./
COPY backend/app ./app
RUN pip install --no-cache-dir ".[perception,mcp]" pytest \
    && python -m playwright install --with-deps chromium \
    && chmod -R a+rX /opt/ms-playwright
COPY backend/alembic.ini ./
COPY backend/alembic ./alembic
COPY deployment/sandbox/entrypoint.sh /entrypoint.sh

RUN useradd --create-home --uid 10001 aura && mkdir -p /data /workspace && chown aura:aura /data /workspace \
    && chmod +x /entrypoint.sh
USER aura
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1
ENTRYPOINT ["/usr/bin/tini", "--", "/entrypoint.sh"]
