"""Central tool registry."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from app.core.errors import ConflictError, ToolNotFound
from app.tools.base import Tool


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        name = tool.spec.name
        if name in self._tools:
            raise ConflictError(f"tool already registered: {name}")
        self._tools[name] = tool

    def register_many(self, tools: Iterable[Tool]) -> None:
        for t in tools:
            self.register(t)

    def unregister(self, name: str) -> None:
        self._tools.pop(name, None)

    def get(self, name: str) -> Tool:
        try:
            return self._tools[name]
        except KeyError:
            raise ToolNotFound(f"unknown tool: {name}", details={"available": sorted(self._tools)}) from None

    def has(self, name: str) -> bool:
        return name in self._tools

    def names(self) -> list[str]:
        return sorted(self._tools)

    def all(self) -> list[Tool]:
        return [self._tools[n] for n in self.names()]

    def describe_all(self) -> list[dict[str, Any]]:
        return [t.describe() for t in self.all()]

    def subset(self, names: Iterable[str] | None = None, categories: Iterable[str] | None = None) -> list[Tool]:
        tools = self.all()
        if names is not None:
            wanted = set(names)
            tools = [t for t in tools if t.spec.name in wanted]
        if categories is not None:
            cats = set(categories)
            tools = [t for t in tools if t.spec.category in cats]
        return tools

    def as_llm_tools(self, tools: list[Tool] | None = None) -> list[dict[str, Any]]:
        """OpenAI-style function definitions for tool-calling models."""
        out = []
        for t in tools if tools is not None else self.all():
            out.append(
                {
                    "type": "function",
                    "function": {
                        "name": t.spec.name,
                        "description": t.spec.description,
                        "parameters": t.Input.model_json_schema(),
                    },
                }
            )
        return out
