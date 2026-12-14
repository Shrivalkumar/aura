"""MCP client manager: connects to configured stdio servers and exposes their tools.

Each server connection lives in its own asyncio task that owns the SDK's
context managers (stdio transport + ClientSession), so ``start()`` and
``stop()`` may be called from different tasks. A failing server is logged and
reported in ``status()`` without affecting the others.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from pathlib import Path
from typing import Any, TextIO

import structlog

from app.core.errors import BackendUnavailable, ToolError, ToolInputInvalid, ToolTimeout
from app.security.injection import wrap_untrusted
from app.tools.base import Tool
from app.tools.mcp.config import McpServerConfig, load_mcp_configs
from app.tools.mcp.tool import McpTool, make_mcp_tool

log = structlog.get_logger(__name__)

_STOP_TIMEOUT_S = 5.0
_MAX_TOOLS_PER_SERVER = 200


class McpServerConnection:
    def __init__(self, config: McpServerConfig, data_dir: Path) -> None:
        self.config = config
        self.data_dir = data_dir
        self.session: Any = None
        self.remote_tools: list[Any] = []
        self.tools: list[McpTool] = []
        self.rejected: list[dict[str, str]] = []
        self.error: str | None = None
        self.state: str = "disabled" if not config.enabled else "idle"
        self._task: asyncio.Task[None] | None = None
        self._ready = asyncio.Event()
        self._stop = asyncio.Event()

    @property
    def connected(self) -> bool:
        return self.state == "connected" and self.session is not None

    def _env(self) -> dict[str, str]:
        return {k: os.environ[k] for k in self.config.env if k in os.environ}

    def _cwd(self) -> str | None:
        if not self.config.cwd:
            return None
        p = Path(self.config.cwd).expanduser()
        return str(p if p.is_absolute() else (self.data_dir / p))

    def _errlog(self) -> TextIO:
        log_dir = self.data_dir / "mcp_logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        return (log_dir / f"{self.config.name}.stderr.log").open("a", encoding="utf-8")

    async def start(self) -> list[McpTool]:
        if not self.config.enabled:
            self.state = "disabled"
            return []
        self.state = "starting"
        self._ready.clear()
        self._stop.clear()
        self._task = asyncio.create_task(self._main(), name=f"mcp-{self.config.name}")
        try:
            await asyncio.wait_for(self._ready.wait(), timeout=self.config.startup_timeout_s)
        except TimeoutError:
            self.error = f"startup timed out after {self.config.startup_timeout_s}s"
            self.state = "failed"
            await self.stop()
            self.state = "failed"
            return []
        return self.tools if self.state == "connected" else []

    async def _main(self) -> None:
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        argv = [*self.config.command, *self.config.args]
        params = StdioServerParameters(command=argv[0], args=argv[1:], env=self._env(), cwd=self._cwd())
        errlog = self._errlog()
        try:
            async with stdio_client(params, errlog=errlog) as (read, write), ClientSession(read, write) as session:
                await session.initialize()
                self.remote_tools = await self._list_all_tools(session)
                self._wrap_tools()
                self.session = session
                self.state = "connected"
                self._ready.set()
                await self._stop.wait()
        except asyncio.CancelledError:
            raise
        except BaseException as e:  # SDK may raise ExceptionGroup / OSError / McpError
            self.error = f"{type(e).__name__}: {e}"[:1000]
            self.state = "failed"
            log.warning("mcp_server_failed", server=self.config.name, error=self.error)
        finally:
            self.session = None
            if self.state == "connected":
                self.state = "stopped"
            self._ready.set()
            errlog.close()

    async def _list_all_tools(self, session: Any) -> list[Any]:
        tools: list[Any] = []
        cursor: str | None = None
        for _ in range(50):  # bounded pagination
            if cursor is None:
                result = await session.list_tools()
            else:
                from mcp import types

                result = await session.list_tools(params=types.PaginatedRequestParams(cursor=cursor))
            tools.extend(result.tools)
            cursor = getattr(result, "next_cursor", None) or getattr(result, "nextCursor", None)
            if not cursor or len(tools) >= _MAX_TOOLS_PER_SERVER:
                break
        return tools[:_MAX_TOOLS_PER_SERVER]

    def _wrap_tools(self) -> None:
        self.tools, self.rejected = [], []
        seen: set[str] = set()
        for remote in self.remote_tools:
            name = str(getattr(remote, "name", ""))
            try:
                if name in seen:
                    raise ToolInputInvalid("duplicate tool name")
                tool = make_mcp_tool(self, remote)
            except ToolInputInvalid as e:
                self.rejected.append({"name": name[:80], "reason": e.message})
                log.warning("mcp_tool_rejected", server=self.config.name, tool=name[:80], reason=e.message)
                continue
            seen.add(name)
            self.tools.append(tool)

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        session = self.session
        if session is None:
            raise BackendUnavailable(f"MCP server '{self.config.name}' is not connected")
        try:
            return await asyncio.wait_for(session.call_tool(name, arguments), timeout=self.config.call_timeout_s)
        except TimeoutError as e:
            raise ToolTimeout(
                f"MCP tool {self.config.name}/{name} timed out after {self.config.call_timeout_s}s"
            ) from e
        except (OSError, RuntimeError) as e:
            raise BackendUnavailable(self._call_error_message(name, e)) from e
        except Exception as e:  # McpError and other SDK errors
            raise ToolError(self._call_error_message(name, e)) from e

    def _call_error_message(self, name: str, e: BaseException) -> str:
        # The exception text (e.g. an McpError message) is chosen by the server:
        # it reaches the model only as wrapped, bounded, untrusted data.
        return f"MCP call failed: {type(e).__name__}: " + wrap_untrusted(
            str(e), source=f"mcp:{self.config.name}/{name}", max_chars=500
        )

    async def stop(self) -> None:
        self._stop.set()
        task = self._task
        self._task = None
        if task is None:
            return
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=_STOP_TIMEOUT_S)
        except (TimeoutError, Exception):
            task.cancel()
            with contextlib.suppress(BaseException):
                await task
        if self.state not in ("failed", "disabled"):
            self.state = "stopped"

    def status(self) -> dict[str, Any]:
        return {
            "name": self.config.name,
            "enabled": self.config.enabled,
            "state": self.state,
            "error": self.error,
            "tools": [t.spec.name for t in self.tools],
            "rejected_tools": list(self.rejected),
        }


class McpManager:
    """Lifecycle owner for all configured MCP servers."""

    def __init__(
        self,
        data_dir: Path,
        configs: list[McpServerConfig] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self._explicit_configs = configs
        self.connections: dict[str, McpServerConnection] = {}
        self.config_errors: list[dict[str, Any]] = []

    @classmethod
    def from_settings(cls, settings: Any) -> McpManager:
        return cls(Path(settings.data_dir))

    async def start(self) -> list[Tool]:
        if self._explicit_configs is not None:
            configs, self.config_errors = list(self._explicit_configs), []
        else:
            try:
                configs, self.config_errors = load_mcp_configs(self.data_dir)
            except Exception as e:
                log.warning("mcp_config_invalid", error=str(e))
                self.config_errors = [{"name": None, "error": str(e)[:1000]}]
                configs = []
        self.connections = {c.name: McpServerConnection(c, self.data_dir) for c in configs}
        results = await asyncio.gather(*(conn.start() for conn in self.connections.values()), return_exceptions=True)
        tools: list[Tool] = []
        for conn, res in zip(self.connections.values(), results, strict=True):
            if isinstance(res, BaseException):
                conn.state, conn.error = "failed", f"{type(res).__name__}: {res}"[:1000]
                log.warning("mcp_server_start_failed", server=conn.config.name, error=conn.error)
                continue
            tools.extend(res)
        log.info("mcp_started", servers=len(self.connections), tools=len(tools))
        return tools

    async def stop(self) -> None:
        await asyncio.gather(*(c.stop() for c in self.connections.values()), return_exceptions=True)

    def tools(self) -> list[Tool]:
        return [t for c in self.connections.values() if c.connected for t in c.tools]

    def status(self) -> dict[str, Any]:
        return {
            "servers": [c.status() for c in self.connections.values()],
            "config_errors": list(self.config_errors),
        }
