from __future__ import annotations

import asyncio
import json
from collections import Counter
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from app import __version__
from app.agent.state.repository import step_to_dict
from app.api.deps import get_container, ws_authorized
from app.core.errors import NotFoundError
from app.database.models import ScreenshotRow
from app.services.container import Container

router = APIRouter(tags=["system"])
ws_router = APIRouter()


@router.get("/health")
async def health(c: Container = Depends(get_container)) -> dict[str, Any]:
    checks: dict[str, dict[str, Any]] = {}
    try:
        await asyncio.wait_for(c.db.ping(), 5)
        checks["database"] = {"ok": True, "detail": "connected"}
    except Exception as e:
        checks["database"] = {"ok": False, "detail": f"{type(e).__name__}"}
    providers = c.providers.configured() if c.providers else []
    checks["llm"] = {
        "ok": bool(providers),
        "detail": f"{len(providers)} provider(s) configured"
        if providers
        else "no LLM provider configured (set GEMINI_API_KEY, GROQ_API_KEY, OPENROUTER_API_KEY, ...)",
    }
    checks["killswitch"] = {"ok": not c.killswitch.engaged, "detail": "engaged" if c.killswitch.engaged else "released"}
    ok = checks["database"]["ok"]
    degraded = not all(v["ok"] for v in checks.values())
    return {
        "status": "ok" if ok and not degraded else ("degraded" if ok else "error"),
        "checks": checks,
        "version": __version__,
    }


@router.get("/system/status")
async def system_status(c: Container = Depends(get_container)) -> dict[str, Any]:
    cats = Counter(t.spec.category for t in c.registry.all())
    computer = (
        c.computer.status()
        if c.computer
        else {
            "browser": {"available": False, "detail": "computer manager not initialized"},
            "desktop": {"available": False, "detail": "computer manager not initialized"},
        }
    )
    return {
        "version": __version__,
        "killswitch": c.killswitch.status(),
        "providers": c.providers.status() if c.providers else [],
        "tools": {"count": len(c.registry.names()), "categories": dict(cats)},
        "computer": computer,
        "memory": c.memory_store.status()
        if c.memory_store
        else {"backend": "lexical", "embeddings": False, "detail": "memory unavailable"},
        "sandboxed": c.settings.sandboxed,
        "workspace_dirs": [str(p) for p in c.path_guard.roots],
        "running_tasks": c.manager.running_count,
    }


@router.get("/tools")
async def tools(c: Container = Depends(get_container)) -> list[dict[str, Any]]:
    out = []
    for t in c.registry.all():
        try:
            ok, detail = await asyncio.wait_for(t.health(), 3)
        except Exception as e:
            ok, detail = False, f"health check failed: {type(e).__name__}"
        out.append({**t.describe(), "healthy": ok, "health_detail": detail})
    return out


@router.get("/tools/executions")
async def tool_executions(
    limit: int = 50, tool: str | None = None, c: Container = Depends(get_container)
) -> list[dict[str, Any]]:
    return [step_to_dict(s) for s in await c.repo.recent_action_steps(limit=min(limit, 500), tool=tool)]


def _resolve_shot(raw: str, data_dir: Path) -> tuple[Path, Path, bool]:
    path = Path(raw).resolve()
    return path, (Path(data_dir) / "screenshots").resolve(), path.exists()


@router.get("/screenshots/{sid}")
async def screenshot(sid: str, c: Container = Depends(get_container)) -> FileResponse:
    async with c.db.session() as s:
        row = await s.get(ScreenshotRow, sid)
    if row is None:
        raise NotFoundError("screenshot not found")
    path, base, exists = await asyncio.to_thread(_resolve_shot, row.path, c.settings.data_dir)
    if not path.is_relative_to(base) or not exists:
        raise NotFoundError("screenshot file missing")
    return FileResponse(path, media_type="image/png")


@ws_router.websocket("/api/ws")
async def events_ws(ws: WebSocket) -> None:
    if not ws_authorized(ws):
        await ws.close(code=4401)
        return
    await ws.accept()
    c: Container = ws.app.state.container
    await ws.send_json({"seq": 0, "type": "hello", "task_id": None, "ts": None, "data": {"version": __version__}})

    async with c.bus.subscribe() as q:

        async def pump() -> None:
            while True:
                ev = await q.get()
                await ws.send_text(ev.model_dump_json())

        async def recv() -> None:
            while True:
                msg = await ws.receive_text()
                try:
                    data = json.loads(msg)
                except ValueError:
                    continue
                if isinstance(data, dict) and data.get("type") == "ping":
                    await ws.send_json({"type": "pong"})

        tasks = [asyncio.create_task(pump()), asyncio.create_task(recv())]
        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                exc = t.exception()
                if exc and not isinstance(exc, WebSocketDisconnect):
                    raise exc
        except WebSocketDisconnect:
            pass
        finally:
            for t in tasks:
                t.cancel()
