from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from app.agent.state.repository import step_to_dict, task_to_dict
from app.api.deps import get_container
from app.core.errors import ConflictError
from app.schemas.agent import TERMINAL_STATUSES, TaskOptions
from app.services.container import Container

router = APIRouter(prefix="/tasks", tags=["tasks"])


class CreateTask(BaseModel):
    objective: str = Field(min_length=3, max_length=8000)
    options: TaskOptions = Field(default_factory=TaskOptions)


class ResumeBody(BaseModel):
    message: str | None = Field(default=None, max_length=2000)


@router.post("", status_code=201)
async def create_task(body: CreateTask, c: Container = Depends(get_container)) -> dict[str, Any]:
    task_id = await c.manager.submit(body.objective, body.options)
    return task_to_dict(await c.repo.get(task_id))


@router.get("")
async def list_tasks(
    status: str | None = None, limit: int = 50, offset: int = 0, c: Container = Depends(get_container)
) -> dict[str, Any]:
    items, total = await c.repo.list(status=status, limit=limit, offset=offset, roots_only=True)
    return {"items": [task_to_dict(t) for t in items], "total": total}


@router.get("/{task_id}")
async def get_task(task_id: str, c: Container = Depends(get_container)) -> dict[str, Any]:
    t = await c.repo.get(task_id)
    steps = await c.repo.steps(task_id)
    cps = await c.repo.checkpoints(task_id)
    children, _ = await c.repo.list(parent_id=task_id, limit=100)
    return {
        **task_to_dict(t),
        "steps": [step_to_dict(s) for s in steps],
        "checkpoints": [
            {"id": cp.id, "task_id": cp.task_id, "step_index": cp.step_index, "created_at": cp.created_at.isoformat()}
            for cp in cps
        ],
        "children": [task_to_dict(ch) for ch in children],
    }


@router.post("/{task_id}/cancel")
async def cancel_task(task_id: str, c: Container = Depends(get_container)) -> dict[str, Any]:
    await c.manager.cancel(task_id)
    return task_to_dict(await c.repo.get(task_id))


@router.post("/{task_id}/pause")
async def pause_task(task_id: str, c: Container = Depends(get_container)) -> dict[str, Any]:
    await c.manager.pause(task_id)
    return task_to_dict(await c.repo.get(task_id))


@router.post("/{task_id}/resume")
async def resume_task(
    task_id: str, body: ResumeBody | None = None, c: Container = Depends(get_container)
) -> dict[str, Any]:
    await c.manager.resume(task_id, body.message if body else None)
    return task_to_dict(await c.repo.get(task_id))


@router.delete("/{task_id}", status_code=204)
async def delete_task(task_id: str, c: Container = Depends(get_container)) -> Response:
    t = await c.repo.get(task_id)
    if t.status not in {s.value for s in TERMINAL_STATUSES}:
        raise ConflictError("only finished tasks can be deleted")
    await c.repo.delete(task_id)
    return Response(status_code=204)
