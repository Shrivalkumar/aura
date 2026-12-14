"""Optional OpenTelemetry tracing (OTLP/HTTP export).

Tracing is enabled only when ``AURA_OTEL_ENABLED=true`` AND the optional ``otel`` extra is
installed (``pip install -e ".[otel]"``). In every other case each function here is a cheap
no-op, and nothing imports ``opentelemetry`` at module import time, so the rest of the app
never depends on it.

Usage from runtime code::

    from app.observability.tracing import span

    with span("aura.task.run", {"aura.task_id": task_id}) as sp:
        result = await runner.run()
        sp.set("aura.task.success", result.success)

Exceptions escaping the block are recorded on the span (status ERROR) and re-raised.
Span attributes must never contain secrets or untrusted page content: ids, names, counts only.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from app.observability.logging import get_logger

if TYPE_CHECKING:
    from fastapi import FastAPI

    from app.config.settings import Settings

log = get_logger(__name__)

AttrValue = str | bool | int | float

_provider: Any = None  # opentelemetry.sdk.trace.TracerProvider when enabled
_tracer: Any = None


def tracing_enabled() -> bool:
    return _tracer is not None


def configure_tracing(settings: Settings, *, exporter: Any = None, set_global: bool = True) -> bool:
    """Set up a tracer provider exporting over OTLP/HTTP. Returns True when tracing is active.

    ``exporter`` replaces the OTLP exporter (tests pass an in-memory exporter; spans are then
    exported synchronously). ``set_global`` also installs the provider as the process-wide
    OpenTelemetry provider so third-party instrumentations pick it up.
    """
    global _provider, _tracer
    if not settings.otel_enabled:
        return False
    if _provider is not None:
        return True
    try:
        from opentelemetry import trace
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    except ImportError:
        log.warning("otel_unavailable", hint='AURA_OTEL_ENABLED is set but the "otel" extra is not installed')
        return False
    from app import __version__

    provider = TracerProvider(
        resource=Resource.create({"service.name": settings.otel_service_name, "service.version": __version__})
    )
    if exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    else:
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        except ImportError:
            log.warning("otel_unavailable", hint="opentelemetry-exporter-otlp-proto-http is not installed")
            return False
        # endpoint=None lets the exporter read OTEL_EXPORTER_OTLP_(TRACES_)ENDPOINT or use its default.
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otel_endpoint)))
    if set_global:
        trace.set_tracer_provider(provider)
    _provider = provider
    _tracer = provider.get_tracer("aura", __version__)
    log.info("otel_enabled", endpoint=settings.otel_endpoint or "exporter default")
    return True


def instrument_app(app: FastAPI) -> bool:
    """Add OpenTelemetry server spans to a FastAPI app. No-op unless tracing is configured."""
    if _provider is None:
        return False
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    except ImportError:
        log.warning("otel_fastapi_unavailable", hint="opentelemetry-instrumentation-fastapi is not installed")
        return False
    # The WebSocket is a long-lived connection: a server span per connection is noise.
    FastAPIInstrumentor.instrument_app(app, tracer_provider=_provider, excluded_urls="/api/ws")
    return True


def shutdown_tracing() -> None:
    """Flush and drop the provider (end of app lifespan / tests)."""
    global _provider, _tracer
    provider, _provider, _tracer = _provider, None, None
    if provider is not None:
        try:
            provider.shutdown()
        except Exception:
            log.warning("otel_shutdown_failed", exc_info=True)


class SpanHandle:
    """Minimal span facade so callers never touch OpenTelemetry types."""

    __slots__ = ("_span",)

    def __init__(self, span: Any = None) -> None:
        self._span = span

    def set(self, key: str, value: AttrValue | None) -> None:
        if self._span is not None and value is not None:
            self._span.set_attribute(key, value)


_NOOP = SpanHandle()


@contextmanager
def span(name: str, attributes: Mapping[str, AttrValue | None] | None = None) -> Iterator[SpanHandle]:
    """A span around the block when tracing is active; otherwise a no-op."""
    tracer = _tracer
    if tracer is None:
        yield _NOOP
        return
    attrs = {k: v for k, v in (attributes or {}).items() if v is not None}
    from opentelemetry.trace import Status, StatusCode

    with tracer.start_as_current_span(name, attributes=attrs, record_exception=False) as sp:
        try:
            yield SpanHandle(sp)
        except BaseException as exc:
            sp.record_exception(exc)
            sp.set_status(Status(StatusCode.ERROR, type(exc).__name__))
            raise
