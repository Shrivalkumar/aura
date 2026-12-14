"""Persistence for tasks, steps and checkpoints, with live event publishing."""

from __future__ import annotations

import builtins
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select

from app.agent.state.machine import transition
from app.core.errors import NotFoundError
from app.core.events import EventBus
from app.database.models import CheckpointRow, StepRow, TaskRow
from app.database.session import Database
from app.observability.logging import _redact
from app.schemas.agent import TERMINAL_STATUSES, TaskStatus


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def task_to_dict(t: TaskRow) -> dict[str, Any]:
    return {
        "id": t.id,
        "objective": t.objective,
        "status": t.status,
        "parent_id": t.parent_id,
        "agent_role": t.agent_role,
        "options": t.options or {},
        "plan": t.plan,
        "result": t.result,
        "error": t.error,
        "step_count": t.step_count,
        "replan_count": t.replan_count,
        "created_at": _iso(t.created_at),
        "updated_at": _iso(t.updated_at),
        "started_at": _iso(t.started_at),
        "finished_at": _iso(t.finished_at),
    }


def step_to_dict(s: StepRow) -> dict[str, Any]:
    return {
        "id": s.id,
        "task_id": s.task_id,
        "index": s.index,
        "subtask_id": s.subtask_id,
        "kind": s.kind,
        "tool": s.tool,
        "args": s.args,
        "rationale": s.rationale,
        "status": s.status,
        "permission_decision": s.permission_decision,
        "output": s.output,
        "error": s.error,
        "verification": s.verification,
        "attempt": s.attempt,
        "duration_ms": s.duration_ms,
        "screenshot_id": s.screenshot_id,
        "created_at": _iso(s.created_at),
    }


class TaskRepository:
    def __init__(self, db: Database, bus: EventBus) -> None:
        self.db = db
        self.bus = bus

    async def create(
        self, objective: str, options: dict[str, Any], *, parent_id: str | None = None, agent_role: str = "main"
    ) -> TaskRow:
        async with self.db.session() as s:
            row = TaskRow(
                objective=objective,
                status=TaskStatus.PENDING.value,
                options=options,
                parent_id=parent_id,
                agent_role=agent_role,
            )
            s.add(row)
        self.bus.publish("task.created", row.id, task=task_to_dict(row))
        return row

    async def get(self, task_id: str) -> TaskRow:
        async with self.db.session() as s:
            row = await s.get(TaskRow, task_id)
            if row is None:
                raise NotFoundError(f"task not found: {task_id}")
            return row

    async def list(
        self,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
        parent_id: str | None = None,
        roots_only: bool = False,
    ) -> tuple[builtins.list[TaskRow], int]:
        async with self.db.session() as s:
            q = select(TaskRow)
            cq = select(func.count()).select_from(TaskRow)
            if status:
                q, cq = q.where(TaskRow.status == status), cq.where(TaskRow.status == status)
            if parent_id:
                q, cq = q.where(TaskRow.parent_id == parent_id), cq.where(TaskRow.parent_id == parent_id)
            elif roots_only:
                q, cq = q.where(TaskRow.parent_id.is_(None)), cq.where(TaskRow.parent_id.is_(None))
            q = q.order_by(TaskRow.created_at.desc()).limit(min(limit, 500)).offset(offset)
            items = list((await s.execute(q)).scalars())
            total = (await s.execute(cq)).scalar_one()
            return items, int(total)

    async def set_status(
        self,
        task_id: str,
        status: TaskStatus,
        *,
        error: dict[str, Any] | None = None,
        result: dict[str, Any] | None = None,
    ) -> TaskRow:
        async with self.db.session() as s:
            row = await s.get(TaskRow, task_id)
            if row is None:
                raise NotFoundError(f"task not found: {task_id}")
            row.status = transition(row.status, status).value
            now = datetime.now(UTC)
            if status in (TaskStatus.PLANNING, TaskStatus.RUNNING) and row.started_at is None:
                row.started_at = now
            if status in TERMINAL_STATUSES:
                row.finished_at = now
            if error is not None:
                row.error = error
            if result is not None:
                row.result = result
        self.bus.publish("task.status", task_id, status=status.value, error=error)
        if result is not None:
            self.bus.publish("task.result", task_id, result=result)
        return row

    async def find_child(self, parent_id: str, subtask_id: str) -> TaskRow | None:
        """Most recent child task created by delegation for ``subtask_id`` of ``parent_id``."""
        async with self.db.session() as s:
            q = select(TaskRow).where(TaskRow.parent_id == parent_id).order_by(TaskRow.created_at.desc())
            for row in (await s.execute(q)).scalars():
                if (row.options or {}).get("parent_subtask_id") == subtask_id:
                    return row
        return None

    async def update(self, task_id: str, **fields: Any) -> None:
        async with self.db.session() as s:
            row = await s.get(TaskRow, task_id)
            if row is None:
                raise NotFoundError(f"task not found: {task_id}")
            for k, v in fields.items():
                setattr(row, k, v)
        if "plan" in fields:
            self.bus.publish("task.plan", task_id, plan=fields["plan"])

    async def add_step(self, task_id: str, *, kind: str, status: str, **fields: Any) -> StepRow:
        async with self.db.session() as s:
            task = await s.get(TaskRow, task_id)
            if task is None:
                raise NotFoundError(f"task not found: {task_id}")
            idx = (await s.execute(select(func.count()).where(StepRow.task_id == task_id))).scalar_one()
            if "args" in fields and fields["args"] is not None:
                fields["args"] = _redact(fields["args"])
            row = StepRow(task_id=task_id, index=int(idx), kind=kind, status=status, **fields)
            s.add(row)
            if kind == "action":
                task.step_count = (task.step_count or 0) + 1
        self.bus.publish("task.step", task_id, step=step_to_dict(row))
        return row

    async def update_step(self, step_id: str, **fields: Any) -> StepRow:
        async with self.db.session() as s:
            row = await s.get(StepRow, step_id)
            if row is None:
                raise NotFoundError(f"step not found: {step_id}")
            for k, v in fields.items():
                setattr(row, k, v)
        self.bus.publish("task.step", row.task_id, step=step_to_dict(row))
        return row

    async def steps(self, task_id: str) -> builtins.list[StepRow]:
        async with self.db.session() as s:
            q = select(StepRow).where(StepRow.task_id == task_id).order_by(StepRow.index)
            return list((await s.execute(q)).scalars())

    async def recent_action_steps(self, limit: int = 50, tool: str | None = None) -> builtins.list[StepRow]:
        async with self.db.session() as s:
            q = select(StepRow).where(StepRow.kind == "action").order_by(StepRow.created_at.desc()).limit(limit)
            if tool:
                q = q.where(StepRow.tool == tool)
            return list((await s.execute(q)).scalars())

    async def save_checkpoint(self, task_id: str, step_index: int, state: dict[str, Any]) -> None:
        async with self.db.session() as s:
            s.add(CheckpointRow(task_id=task_id, step_index=step_index, state=state))

    async def latest_checkpoint(self, task_id: str) -> CheckpointRow | None:
        async with self.db.session() as s:
            q = (
                select(CheckpointRow)
                .where(CheckpointRow.task_id == task_id)
                .order_by(CheckpointRow.step_index.desc(), CheckpointRow.created_at.desc())
                .limit(1)
            )
            return (await s.execute(q)).scalars().first()

    async def checkpoints(self, task_id: str) -> builtins.list[CheckpointRow]:
        async with self.db.session() as s:
            q = select(CheckpointRow).where(CheckpointRow.task_id == task_id).order_by(CheckpointRow.step_index)
            return list((await s.execute(q)).scalars())

    async def mark_orphans_interrupted(self) -> builtins.list[str]:
        """Tasks left active by a crashed/stopped process become ``interrupted``."""
        active = [
            TaskStatus.PLANNING.value,
            TaskStatus.RUNNING.value,
            TaskStatus.WAITING_APPROVAL.value,
            TaskStatus.PENDING.value,
        ]
        ids: builtins.list[str] = []
        async with self.db.session() as s:
            rows = (await s.execute(select(TaskRow).where(TaskRow.status.in_(active)))).scalars()
            for r in rows:
                if r.status == TaskStatus.PENDING.value:
                    r.status = TaskStatus.FAILED.value
                    r.error = {
                        "code": "interrupted_before_start",
                        "message": "server stopped before task started",
                        "details": {},
                    }
                else:
                    r.status = TaskStatus.INTERRUPTED.value
                ids.append(r.id)
            # Steps whose outcome is unknown. Tasks already marked interrupted by a graceful shutdown are
            # included: cancellation stops the runner before it can record the in-flight step's outcome.
            already = (
                await s.execute(select(TaskRow.id).where(TaskRow.status == TaskStatus.INTERRUPTED.value))
            ).scalars()
            affected = [*ids, *already]
            q = select(StepRow).where(
                StepRow.task_id.in_(affected),
                StepRow.status.in_(["proposed", "running", "awaiting_approval"]),
            )
            for st in (await s.execute(q)).scalars():
                st.status = "failed"
                st.error = {
                    "code": "interrupted",
                    "message": "process stopped during this step; outcome unknown",
                    "details": {},
                }
        return ids

    async def delete(self, task_id: str) -> None:
        async with self.db.session() as s:
            row = await s.get(TaskRow, task_id)
            if row is None:
                raise NotFoundError(f"task not found: {task_id}")
            await s.delete(row)
