"""MCP server configuration (``<data_dir>/mcp_servers.json``).

Example::

    {
      "servers": [
        {
          "name": "echo",
          "command": ["python3", "/opt/mcp/echo_server.py"],
          "args": [],
          "env": ["SOME_API_TOKEN"],
          "cwd": null,
          "enabled": true,
          "trusted_tools": ["echo"]
        }
      ]
    }

``env`` is an allowlist of variable *names* copied from AURA's environment into
the server process; secrets therefore never need to be written into the file.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.errors import ConfigurationError

CONFIG_FILE_NAME = "mcp_servers.json"


class McpServerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,32}$", description="Short identifier used in tool names.")
    command: list[str] = Field(min_length=1, description="argv of the server executable (no shell).")
    args: list[str] = Field(default_factory=list, description="Extra arguments appended to command.")
    env: list[str] = Field(default_factory=list, description="Names of env vars passed through to the server.")
    cwd: str | None = Field(None, description="Working directory for the server (relative to data_dir).")
    enabled: bool = True
    trusted_tools: list[str] = Field(
        default_factory=list, description="Tool names that do not force human approval (still EXTERNAL)."
    )
    startup_timeout_s: float = Field(30.0, gt=0, le=300)
    call_timeout_s: float = Field(60.0, gt=0, le=3600)


def load_mcp_configs(data_dir: Path) -> tuple[list[McpServerConfig], list[dict[str, Any]]]:
    """Load server configs. Returns ``(configs, errors)``; a missing file means no servers.

    An unparsable file raises ConfigurationError; an invalid *entry* is skipped and
    reported in ``errors`` so one bad server cannot disable the others.
    """
    path = Path(data_dir) / CONFIG_FILE_NAME
    if not path.is_file():
        return [], []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConfigurationError(f"could not read {CONFIG_FILE_NAME}: {e}") from e
    entries = raw.get("servers", []) if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        raise ConfigurationError(f"{CONFIG_FILE_NAME}: 'servers' must be a list")
    configs: list[McpServerConfig] = []
    errors: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, entry in enumerate(entries):
        try:
            cfg = McpServerConfig.model_validate(entry)
        except ValidationError as e:
            name = entry.get("name") if isinstance(entry, dict) else None
            errors.append({"index": i, "name": name, "error": str(e.errors(include_url=False))[:1000]})
            continue
        if cfg.name in seen:
            errors.append({"index": i, "name": cfg.name, "error": "duplicate server name"})
            continue
        seen.add(cfg.name)
        configs.append(cfg)
    return configs, errors
