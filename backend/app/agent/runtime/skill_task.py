"""Runs a task by executing a validated skill (deterministic; no LLM planning).

Every step still passes through the ActionExecutor (permissions, approvals, audit).
Only skills with status ``validated`` may run automatically.
"""

from __future__ import annotations

from typing import Any

from app.agent.state.repository import TaskRepository
from app.core.errors import AuraError
from app.schemas.agent import Plan, TaskOptions, TaskResult, TaskStatus
from app.security.permissions import Permission


class SkillTaskRunner:
    def __init__(
        self, *, task_id: str, repo: TaskRepository, skills: Any, gate: Any = None, memory: Any = None
    ) -> None:
        self.task_id = task_id
        self.repo = repo
        self.skills = skills
        self.gate = gate
        self.memory = memory
        self.user_messages: list[str] = []

    async def run(self) -> TaskResult:
        task = await self.repo.get(self.task_id)
        opts = TaskOptions(**(task.options or {}))
        await self.repo.set_status(self.task_id, TaskStatus.RUNNING)
        try:
            record = await self.skills.find(opts.skill or "")
        except AuraError as e:
            return await self._fail(f"skill lookup failed: {e.message}", e.to_dict())
        if record.status != "validated":
            return await self._fail(
                f"skill {record.name} is {record.status}; only validated skills run automatically", None
            )
        d = record.definition
        plan = Plan(
            summary=f"Run validated skill {d.name} v{d.version}: {d.description}",
            subtasks=[
                {
                    "id": f"s{i + 1}",
                    "title": st.description or st.tool,  # type: ignore[misc]
                    "postconditions": [],
                }
                for i, st in enumerate(d.steps)
            ]
            or [{"id": "s1", "title": d.name}],
        )  # type: ignore[list-item]
        await self.repo.update(self.task_id, plan=plan.model_dump(mode="json"))
        await self.repo.add_step(self.task_id, kind="plan", status="succeeded", rationale=plan.summary)
        grants = frozenset({Permission.EXTERNAL}) if opts.environment == "browser" else frozenset()
        report = await self.skills.runner(self.task_id, grants).run(d, opts.skill_inputs)
        await self.skills.store.record_result(record.id, report.success, report=report.model_dump(mode="json"))
        n_ok = sum(1 for s in report.steps if s.success)
        for i, st in enumerate(plan.subtasks):
            st.status = "done" if i < n_ok else "failed"
        await self.repo.update(self.task_id, plan=plan.model_dump(mode="json"))
        checks = [c.model_dump(mode="json") for c in report.checks]
        if report.success:
            result = TaskResult(
                success=True,
                summary=f"Skill {d.name} completed and all validation checks passed.",
                completed=[s.title for s in plan.subtasks],
                incomplete=[],
                verification={"passed": True, "checks": checks},
            )
            await self.repo.add_step(self.task_id, kind="finish", status="succeeded", rationale=result.summary)
            await self.repo.set_status(self.task_id, TaskStatus.COMPLETED, result=result.model_dump())
            return result
        return await self._fail(
            f"skill {d.name} failed: {report.error or 'validation checks failed'}", None, plan=plan, checks=checks
        )

    async def _fail(
        self, reason: str, error: dict[str, Any] | None, plan: Plan | None = None, checks: list[Any] | None = None
    ) -> TaskResult:
        result = TaskResult(
            success=False,
            summary=reason,
            completed=[s.title for s in plan.subtasks if s.status == "done"] if plan else [],
            incomplete=[s.title for s in plan.subtasks if s.status != "done"] if plan else [],
            verification={"passed": False, "checks": checks or []},
        )
        await self.repo.add_step(self.task_id, kind="finish", status="failed", rationale=reason)
        await self.repo.set_status(
            self.task_id,
            TaskStatus.FAILED,
            error=error or {"code": "skill_failed", "message": reason, "details": {}},
            result=result.model_dump(),
        )
        return result
