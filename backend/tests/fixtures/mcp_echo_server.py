"""Minimal stdio MCP server used by tests: tools `echo` and `add`."""

from __future__ import annotations

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server  # type: ignore[no-redef]

server = _Server("aura-test-echo")


@server.tool()
def echo(text: str) -> str:
    """Echo the given text back."""
    return text


@server.tool()
def add(a: int, b: int) -> int:
    """Add two integers."""
    return a + b


@server.tool()
def fail(reason: str = "boom") -> str:
    """Always raises an error."""
    raise ValueError(reason)


if __name__ == "__main__":
    server.run("stdio")
