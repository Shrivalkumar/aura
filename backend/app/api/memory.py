from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from app.api.deps import get_container
from app.core.errors import NotFoundError, ProviderNotConfigured
from app.memory.base import MemoryIn, MemoryKind
from app.schemas.agent import TaskOptions
from app.services.container import Container

router = APIRouter(tags=["memory", "skills"])


def _mem(c: Container) -> Any:
    if c.memory_store is None:
        raise ProviderNotConfigured("memory subsystem unavailable: " + c.init_errors.get("memory", "unknown error"))
    return c.memory_store


def _skills(c: Container) -> Any:
    if c.skills is None:
        raise ProviderNotConfigured("skills subsystem unavailable")
    return c.skills


@router.get("/memory")
async def list_memory(
    kind: MemoryKind | None = None,
    limit: int = 100,
    include_superseded: bool = False,
    c: Container = Depends(get_container),
) -> list[dict[str, Any]]:
    items = await _mem(c).list(kind=kind, include_superseded=include_superseded, limit=min(limit, 1000))
    return [m.model_dump(mode="json") for m in items]


@router.get("/memory/search")
async def search_memory(
    q: str, kind: MemoryKind | None = None, limit: int = 10, c: Container = Depends(get_container)
) -> list[dict[str, Any]]:
    res = await _mem(c).search(q, kind=kind, limit=min(limit, 50))
    return [r.model_dump(mode="json") for r in res]


@router.post("/memory", status_code=201)
async def add_memory(body: MemoryIn, c: Container = Depends(get_container)) -> dict[str, Any]:
    out = await _mem(c).add(body)
    c.bus.publish("memory.updated", None, id=out.id, kind=out.kind.value, action="added")
    return out.model_dump(mode="json")  # type: ignore[no-any-return]


@router.delete("/memory/{memory_id}", status_code=204)
async def delete_memory(memory_id: str, c: Container = Depends(get_container)) -> Response:
    await _mem(c).delete(memory_id)
    c.bus.publish("memory.updated", None, id=memory_id, kind=None, action="deleted")
    return Response(status_code=204)


# ------------------------------------------------------------------ skills
class ProposeBody(BaseModel):
    task_id: str
    name: str | None = Field(default=None, max_length=80)


class ValidateBody(BaseModel):
    inputs: dict[str, Any] | None = None


class RunBody(BaseModel):
    inputs: dict[str, Any] = Field(default_factory=dict)
    environment: str = "none"


@router.get("/skills")
async def list_skills(c: Container = Depends(get_container)) -> list[dict[str, Any]]:
    return [s.model_dump(mode="json") for s in await _skills(c).store.list()]


@router.post("/skills/propose")
async def propose_skill(body: ProposeBody, c: Container = Depends(get_container)) -> dict[str, Any]:
    return (await _skills(c).propose_from_task(body.task_id, body.name)).model_dump(mode="json")  # type: ignore[no-any-return]


@router.post("/skills/{skill_id}/validate")
async def validate_skill(
    skill_id: str, body: ValidateBody | None = None, c: Container = Depends(get_container)
) -> dict[str, Any]:
    rec = await _skills(c).validate(skill_id, body.inputs if body else None)
    return rec.model_dump(mode="json")  # type: ignore[no-any-return]


@router.post("/skills/{skill_id}/run", status_code=201)
async def run_skill(skill_id: str, body: RunBody, c: Container = Depends(get_container)) -> dict[str, Any]:
    from app.agent.state.repository import task_to_dict

    rec = await _skills(c).get(skill_id)
    if rec.status != "validated":
        from app.core.errors import ValidationFailure

        raise ValidationFailure(f"skill is {rec.status}; validate it before running")
    env = body.environment if body.environment in ("browser", "desktop", "none") else "none"
    tid = await c.manager.submit(
        f"Run skill {rec.name} v{rec.version}", TaskOptions(environment=env, skill=rec.id, skill_inputs=body.inputs)
    )  # type: ignore[arg-type]
    return task_to_dict(await c.repo.get(tid))


@router.delete("/skills/{skill_id}", status_code=204)
async def delete_skill(skill_id: str, c: Container = Depends(get_container)) -> Response:
    try:
        await _skills(c).store.delete(skill_id)
    except NotFoundError:
        raise
    return Response(status_code=204)
