"""Optional OpenTelemetry tracing: no-op when disabled / not installed, real spans when enabled."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from app.config.settings import Settings
from app.observability import tracing


@pytest.fixture(autouse=True)
def _reset() -> Iterator[None]:
    tracing.shutdown_tracing()
    yield
    tracing.shutdown_tracing()


def _settings(settings: Settings, **kw: Any) -> Settings:
    return settings.model_copy(update=kw)


@pytest.fixture
def exporter() -> Any:
    mod = pytest.importorskip("opentelemetry.sdk.trace.export.in_memory_span_exporter")
    return mod.InMemorySpanExporter()


def test_disabled_is_noop(settings: Settings) -> None:
    assert tracing.configure_tracing(settings) is False
    assert not tracing.tracing_enabled()
    with tracing.span("x", {"a": 1}) as sp:
        sp.set("b", 2)  # accepted and ignored
    assert tracing.instrument_app(SimpleNamespace()) is False  # type: ignore[arg-type]


def test_enabled_but_not_installed_is_noop(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    for mod in ("opentelemetry", "opentelemetry.sdk.trace", "opentelemetry.sdk.resources"):
        monkeypatch.setitem(sys.modules, mod, None)  # import raises ImportError
    assert tracing.configure_tracing(_settings(settings, otel_enabled=True)) is False
    assert not tracing.tracing_enabled()
    with pytest.raises(ValueError), tracing.span("x"):
        raise ValueError("errors still propagate")


def test_enabled_records_spans_attributes_and_errors(settings: Settings, exporter: Any) -> None:
    assert tracing.configure_tracing(_settings(settings, otel_enabled=True), exporter=exporter, set_global=False)
    assert tracing.tracing_enabled()
    with tracing.span("outer", {"aura.task_id": "t1", "skip": None}) as sp:
        sp.set("aura.task.success", True)
        with pytest.raises(RuntimeError), tracing.span("inner"):
            raise RuntimeError("boom")
    spans = {s.name: s for s in exporter.get_finished_spans()}
    assert set(spans) == {"outer", "inner"}
    assert dict(spans["outer"].attributes) == {"aura.task_id": "t1", "aura.task.success": True}
    assert spans["inner"].parent.span_id == spans["outer"].context.span_id
    assert spans["inner"].status.status_code.name == "ERROR"
    assert any(e.name == "exception" for e in spans["inner"].events)
    assert spans["outer"].resource.attributes["service.name"] == "aura-backend"


def test_otlp_exporter_configured_from_settings(settings: Settings) -> None:
    pytest.importorskip("opentelemetry.exporter.otlp.proto.http.trace_exporter")
    s = _settings(settings, otel_enabled=True, otel_endpoint="http://127.0.0.1:9/v1/traces")
    assert tracing.configure_tracing(s, set_global=False) is True
    assert tracing.tracing_enabled()


async def test_task_run_span_from_task_manager(settings: Settings, exporter: Any) -> None:
    from app.agent.runtime.manager import TaskManager
    from app.schemas.agent import TaskResult

    tracing.configure_tracing(_settings(settings, otel_enabled=True), exporter=exporter, set_global=False)

    class Runner:
        async def run(self) -> TaskResult:
            with tracing.span("child.work"):
                return TaskResult(success=True, summary="ok")

    mgr = TaskManager(
        repo=None,  # type: ignore[arg-type]
        runner_factory=lambda **_: Runner(),  # type: ignore[arg-type,return-value]
        planner_factory=lambda _r: None,  # type: ignore[arg-type,return-value]
        killswitch=None,
        settings=settings,
        registry=None,
    )
    result = await mgr._traced_run(Runner(), "task-123", "main")  # type: ignore[arg-type]
    assert result.success
    spans = {s.name: s for s in exporter.get_finished_spans()}
    run = spans["aura.task.run"]
    assert dict(run.attributes) == {"aura.task_id": "task-123", "aura.agent_role": "main", "aura.task.success": True}
    assert spans["child.work"].parent.span_id == run.context.span_id


def test_fastapi_requests_are_traced(settings: Settings, exporter: Any) -> None:
    pytest.importorskip("opentelemetry.instrumentation.fastapi")
    from fastapi.testclient import TestClient

    from app.main import create_app

    s = _settings(settings, otel_enabled=True)
    tracing.configure_tracing(s, exporter=exporter, set_global=False)  # create_app reuses this provider
    app = create_app(s, migrate=False)
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
    names = [sp.name for sp in exporter.get_finished_spans()]
    assert any("/api/health" in n for n in names), names


def test_fastapi_not_instrumented_when_disabled(settings: Settings) -> None:
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app(settings, migrate=False)
    assert not tracing.tracing_enabled()
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
    assert not getattr(app, "_is_instrumented_by_opentelemetry", False)
