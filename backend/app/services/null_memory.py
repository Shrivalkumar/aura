"""Fallback MemoryPort used only if the memory engine failed to initialize (reported in system status)."""

from __future__ import annotations

from typing import Any

from app.memory.working.memory import WorkingMemory
from app.services.memory_adapter import WorkingMemoryAdapter


class NullMemory:
    def new_working_memory(self, goal: str, snapshot: dict[str, Any] | None = None) -> WorkingMemoryAdapter:
        return WorkingMemoryAdapter(WorkingMemory.restore(snapshot) if snapshot else WorkingMemory(goal=goal))

    async def context_for(self, objective: str) -> str:
        return ""

    async def on_task_start(self, task_id: str, objective: str) -> list[str]:
        return []

    async def on_task_end(self, *args: Any, **kwargs: Any) -> None:
        return None
