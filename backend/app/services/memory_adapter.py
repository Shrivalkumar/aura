"""Adapts the memory engine (and skill matching) to the runtime's MemoryPort."""

from __future__ import annotations

from typing import Any

from app.core.events import EventBus
from app.memory.episodic.recorder import extract_preferences, record_task_outcome
from app.memory.store import MemoryStore
from app.memory.working.memory import WorkingMemory
from app.observability.logging import get_logger
from app.security.injection import wrap_untrusted

log = get_logger(__name__)


class WorkingMemoryAdapter:
    """Implements WorkingMemoryPort on top of memory.working.WorkingMemory."""

    def __init__(self, wm: WorkingMemory) -> None:
        self.wm = wm

    def set_plan(self, text: str) -> None:
        self.wm.plan_summary = text

    def set_subtask(self, text: str) -> None:
        self.wm.current_subtask = text

    def add_observation(self, text: str) -> None:
        self.wm.add_observation(text)

    def add_step(self, text: str) -> None:
        self.wm.add_step(text)

    def add_note(self, text: str) -> None:
        self.wm.add_note(text)

    def to_prompt(self, max_chars: int = 4000) -> str:
        return self.wm.to_prompt(max_chars)

    def snapshot(self) -> dict[str, Any]:
        return self.wm.snapshot()


class MemoryService:
    def __init__(self, store: MemoryStore, bus: EventBus, skills: Any = None) -> None:
        self.store = store
        self.bus = bus
        self.skills = skills  # app.services.skills.SkillService | None

    def new_working_memory(self, goal: str, snapshot: dict[str, Any] | None = None) -> WorkingMemoryAdapter:
        wm = WorkingMemory.restore(snapshot) if snapshot else WorkingMemory(goal=goal)
        return WorkingMemoryAdapter(wm)

    async def context_for(self, objective: str) -> str:
        parts: list[str] = []
        try:
            ctx = await self.store.retrieve_for_task(objective, k=8)
            if not ctx.is_empty():
                parts.append(ctx.to_prompt(3000))
        except Exception:
            log.warning("memory_retrieval_failed", exc_info=True)
        if self.skills is not None:
            try:
                hint = await self.skills.planning_hint(objective)
                if hint:
                    # Skill text can originate from demonstrations/proposals: present it as data.
                    parts.append(wrap_untrusted(hint, source="skills"))
            except Exception:
                log.warning("skill_matching_failed", exc_info=True)
        return "\n\n".join(parts)

    async def on_task_start(self, task_id: str, objective: str) -> list[str]:
        stored: list[str] = []
        for item in extract_preferences(objective, source_task_id=task_id):
            try:
                out = await self.store.add(item)
                stored.append(out.content)
                self.bus.publish("memory.updated", task_id, id=out.id, kind=out.kind.value, action="added")
            except Exception as e:
                log.warning("preference_store_failed", error=str(e)[:200])
        return stored

    async def on_task_end(
        self, task_id: str, objective: str, success: bool, summary: str, steps: list[dict[str, Any]], errors: list[str]
    ) -> None:
        out = await record_task_outcome(self.store, task_id, objective, success, summary, steps, errors)
        self.bus.publish("memory.updated", task_id, id=out.id, kind=out.kind.value, action="added")
