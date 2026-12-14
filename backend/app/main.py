"""FastAPI application entrypoint: ``uvicorn app.main:app``."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.api import llm, memory, safety, system, tasks
from app.api.deps import require_auth
from app.config.settings import BACKEND_ROOT, Settings, get_settings
from app.core.errors import AuraError
from app.observability.logging import configure_logging, get_logger
from app.observability.tracing import configure_tracing, instrument_app, shutdown_tracing
from app.services.container import build_container

log = get_logger(__name__)


def run_migrations(database_url: str) -> None:
    """Apply Alembic migrations (runs in a worker thread: Alembic's async env uses its own loop)."""
    from alembic.config import Config

    from alembic import command

    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(cfg, "head")


def create_app(settings: Settings | None = None, *, migrate: bool = True) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)
    tracing = configure_tracing(settings)  # no-op unless AURA_OTEL_ENABLED and the "otel" extra is installed

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = build_container(settings)
        if migrate:
            if settings.is_sqlite:
                settings.data_dir.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(run_migrations, settings.database_url)
        else:
            await container.db.create_all()
        app.state.container = container
        await container.startup()
        log.info(
            "aura_started",
            version=__version__,
            env=settings.env,
            tools=len(container.registry.names()),
            providers=container.providers.configured() if container.providers else [],
            init_errors=container.init_errors,
        )
        try:
            yield
        finally:
            await container.shutdown()
            if tracing:
                shutdown_tracing()
            log.info("aura_stopped")

    app = FastAPI(
        title="AURA", version=__version__, lifespan=lifespan, description="Autonomous Universal Reasoning Agent API"
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(AuraError)
    async def aura_error(_: Request, exc: AuraError) -> JSONResponse:
        if exc.http_status >= 500:
            log.error("request_failed", code=exc.code, message=exc.message)
        return JSONResponse(status_code=exc.http_status, content={"error": exc.to_dict()})

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_failed",
                    "message": "request validation failed",
                    "details": {"errors": exc.errors()[:20]},
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": "http_error", "message": str(exc.detail), "details": {}}},
        )

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled_exception", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "internal_error", "message": "internal server error", "details": {}}},
        )

    deps = [Depends(require_auth)]
    for r in (system.router, tasks.router, safety.router, llm.router, memory.router):
        app.include_router(r, prefix="/api", dependencies=deps)
    app.include_router(system.ws_router)
    if tracing:
        instrument_app(app)
    return app


app = create_app()
