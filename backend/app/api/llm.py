from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select

from app.api.deps import get_container
from app.core.errors import NotFoundError, ProviderNotConfigured
from app.database.models import LLMCallRow
from app.llm.base import Message, Purpose
from app.services.container import Container

router = APIRouter(prefix="/llm", tags=["llm"])


class TestPrompt(BaseModel):
    purpose: Purpose = Purpose.GENERAL
    prompt: str = Field(min_length=1, max_length=4000)


@router.get("/providers")
async def providers(c: Container = Depends(get_container)) -> list[dict[str, Any]]:
    return c.providers.status() if c.providers else []


@router.post("/providers/{name}/health")
async def provider_health(name: str, c: Container = Depends(get_container)) -> dict[str, Any]:
    if c.providers is None:
        raise ProviderNotConfigured("LLM subsystem unavailable")
    if name not in {p["name"] for p in c.providers.status()}:
        raise NotFoundError(f"unknown provider: {name}")
    await c.providers.health(name)
    return next(p for p in c.providers.status() if p["name"] == name)


@router.get("/routing")
async def routing(c: Container = Depends(get_container)) -> list[dict[str, Any]]:
    return c.router.routes() if c.router else []


@router.post("/test")
async def test_prompt(body: TestPrompt, c: Container = Depends(get_container)) -> dict[str, Any]:
    if c.router is None:
        raise ProviderNotConfigured("LLM subsystem unavailable")
    resp = await c.router.generate(body.purpose, [Message(role="user", content=body.prompt)])
    return {"text": resp.text, "provider": resp.provider, "model": resp.model, "duration_ms": resp.duration_ms}


@router.get("/usage")
async def usage(limit: int = 50, c: Container = Depends(get_container)) -> dict[str, Any]:
    async with c.db.session() as s:
        tot = (
            await s.execute(
                select(
                    func.count(),
                    func.coalesce(func.sum(LLMCallRow.input_tokens), 0),
                    func.coalesce(func.sum(LLMCallRow.output_tokens), 0),
                )
            )
        ).one()
        failures = (await s.execute(select(func.count()).where(LLMCallRow.success.is_(False)))).scalar_one()
        rate_limited = (
            await s.execute(select(func.count()).where(LLMCallRow.error_code == "llm_rate_limited"))
        ).scalar_one()
        groups = (
            await s.execute(
                select(
                    LLMCallRow.provider,
                    LLMCallRow.model,
                    func.count(),
                    func.sum(case((LLMCallRow.success.is_(False), 1), else_=0)),
                    func.coalesce(func.sum(LLMCallRow.input_tokens), 0),
                    func.coalesce(func.sum(LLMCallRow.output_tokens), 0),
                    func.avg(LLMCallRow.duration_ms),
                    func.count(LLMCallRow.estimated_cost_usd),
                    func.sum(LLMCallRow.estimated_cost_usd),
                ).group_by(LLMCallRow.provider, LLMCallRow.model)
            )
        ).all()
        recent = list(
            (await s.execute(select(LLMCallRow).order_by(LLMCallRow.ts.desc()).limit(min(limit, 500)))).scalars()
        )
    by_provider = []
    for prov, model, calls, fails, it, ot, avg, n_cost, cost in groups:
        by_provider.append(
            {
                "provider": prov,
                "model": model,
                "calls": calls,
                "failures": int(fails or 0),
                "input_tokens": int(it),
                "output_tokens": int(ot),
                "avg_duration_ms": float(avg or 0),
                # Cost only when every call in the group had a known cost; otherwise unknown (null).
                "estimated_cost_usd": float(cost) if n_cost and n_cost == calls and cost is not None else None,
            }
        )
    return {
        "totals": {
            "calls": int(tot[0]),
            "failures": int(failures),
            "input_tokens": int(tot[1]),
            "output_tokens": int(tot[2]),
            "rate_limited": int(rate_limited),
        },
        "by_provider": by_provider,
        "recent": [
            {
                "id": r.id,
                "ts": r.ts.isoformat(),
                "task_id": r.task_id,
                "provider": r.provider,
                "model": r.model,
                "purpose": r.purpose,
                "operation": r.operation,
                "input_tokens": r.input_tokens,
                "output_tokens": r.output_tokens,
                "duration_ms": r.duration_ms,
                "retries": r.retries,
                "success": r.success,
                "error_code": r.error_code,
                "estimated_cost_usd": r.estimated_cost_usd,
                "routing_reason": r.routing_reason,
            }
            for r in recent
        ],
    }
