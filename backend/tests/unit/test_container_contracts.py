"""Composition-root contracts: MCP gating, ComputerManager protocol, new settings."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.computer.base import ComputerManagerProtocol
from app.computer.manager import ComputerManager
from app.config.settings import Settings
from app.services.container import build_container
from tests.fakes import ScriptedLLM


def test_new_settings_defaults_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert (s.mcp_enabled, s.otel_enabled, s.otel_endpoint) == (False, False, None)
    monkeypatch.setenv("AURA_MCP_ENABLED", "true")
    monkeypatch.setenv("AURA_OTEL_ENABLED", "1")
    monkeypatch.setenv("AURA_OTEL_ENDPOINT", "http://collector:4318/v1/traces")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.mcp_enabled and s.otel_enabled and s.otel_endpoint == "http://collector:4318/v1/traces"


def _mcp_config(settings: Settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "mcp_servers.json").write_text(
        json.dumps({"servers": [{"name": "echo", "command": ["definitely-not-a-binary-xyz"]}]})
    )


async def test_mcp_disabled_by_default_skips_discovery(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.tools.mcp.manager import McpManager

    def boom(_settings: Any) -> Any:
        raise AssertionError("MCP discovery must not run when AURA_MCP_ENABLED is false")

    monkeypatch.setattr(McpManager, "from_settings", classmethod(lambda cls, s: boom(s)))
    _mcp_config(settings)
    c = build_container(settings, llm_override=ScriptedLLM())
    assert c.mcp is None and "mcp" not in c.init_errors
    await c.db.create_all()
    await c.startup()
    try:
        assert not any(n.startswith("mcp") for n in c.registry.names())
    finally:
        await c.shutdown()


async def test_mcp_enabled_runs_discovery(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.tools.mcp.manager import McpManager

    class StubMcp:
        started = False

        async def start(self) -> list[Any]:
            StubMcp.started = True
            return []

        async def stop(self) -> None:
            pass

    monkeypatch.setattr(McpManager, "from_settings", classmethod(lambda cls, s: StubMcp()))
    settings.mcp_enabled = True
    c = build_container(settings, llm_override=ScriptedLLM())
    assert isinstance(c.mcp, StubMcp)
    await c.db.create_all()
    await c.startup()
    try:
        assert StubMcp.started
    finally:
        await c.shutdown()


def test_computer_manager_satisfies_protocol(settings: Settings) -> None:
    cm = ComputerManager(settings)
    assert isinstance(cm, ComputerManagerProtocol)
    c = build_container(settings, llm_override=ScriptedLLM())
    assert isinstance(c.computer, ComputerManagerProtocol)
    assert c.manager.computer is c.computer


class FakeComputer:
    """A lightweight test double: the runtime accepts anything matching the protocol."""

    def __init__(self) -> None:
        self.released: list[str | None] = []

    async def browser(self, task_id: str | None) -> Any:
        raise NotImplementedError

    def get_browser(self, task_id: str | None) -> Any:
        return None

    def desktop(self) -> Any:
        return None

    def latest_screenshot(self, task_id: str | None) -> Any:
        return None

    async def release(self, task_id: str | None) -> None:
        self.released.append(task_id)

    async def probe_browser(self, *, force: bool = False) -> tuple[bool, str]:
        return False, "fake"

    def status(self) -> dict[str, dict[str, Any]]:
        return {"browser": {"available": False, "detail": "fake"}, "desktop": {"available": False, "detail": "fake"}}

    async def shutdown(self) -> None:
        pass


def test_fake_computer_matches_protocol_and_incomplete_does_not() -> None:
    assert isinstance(FakeComputer(), ComputerManagerProtocol)

    class Incomplete:
        async def release(self, task_id: str | None) -> None: ...

    assert not isinstance(Incomplete(), ComputerManagerProtocol)
