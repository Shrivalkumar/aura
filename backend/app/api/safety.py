from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import get_container
from app.security.approvals import approval_to_dict
from app.security.permissions import NEVER_AUTO_APPROVE, Permission
from app.services.container import Container

router = APIRouter(tags=["safety"])

_DESCRIPTIONS = {
    Permission.READ: "Read-only operations: list/read files, screenshots, page extraction.",
    Permission.WRITE: "Create or modify files inside the workspace.",
    Permission.EXECUTE: "Run allowlisted commands (no shell).",
    Permission.EXTERNAL: "Interact with external websites and services.",
    Permission.SENSITIVE: "Irreversible or outward-facing actions (submit, send, purchase, delete, publish). "
    "Always requires explicit approval.",
}


class Decide(BaseModel):
    approved: bool
    note: str | None = Field(default=None, max_length=1000)


class StopBody(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


@router.get("/approvals")
async def list_approvals(status: str | None = None, c: Container = Depends(get_container)) -> list[dict[str, Any]]:
    return [approval_to_dict(a) for a in await c.approvals.list(status=status)]


@router.post("/approvals/{approval_id}/decide")
async def decide(approval_id: str, body: Decide, c: Container = Depends(get_container)) -> dict[str, Any]:
    return approval_to_dict(await c.approvals.decide(approval_id, body.approved, body.note))


@router.get("/safety/status")
async def safety_status(c: Container = Depends(get_container)) -> dict[str, Any]:
    return {
        "killswitch": c.killswitch.status(),
        "permission_levels": [
            {
                "level": p.value,
                "description": _DESCRIPTIONS[p],
                "auto_approved": p in c.policy.auto_approve and p not in NEVER_AUTO_APPROVE,
            }
            for p in Permission
        ],
        "sandboxed": c.settings.sandboxed,
        "workspace_dirs": [str(p) for p in c.path_guard.roots],
        "command_allowlist": sorted(c.command_policy.rules),
        "browser_blocked_domains": c.settings.browser_blocked_domains,
    }


@router.post("/safety/emergency-stop")
async def emergency_stop(body: StopBody | None = None, c: Container = Depends(get_container)) -> dict[str, Any]:
    reason = (body.reason if body else None) or "manual emergency stop"
    c.killswitch.engage(reason)
    c.bus.publish("safety.killswitch", None, killswitch=c.killswitch.status())
    cancelled = await c.manager.emergency_stop()
    await c.audit.record("safety.emergency_stop", detail={"reason": reason, "cancelled_tasks": cancelled})
    return {"killswitch": c.killswitch.status(), "cancelled_tasks": cancelled}


@router.post("/safety/release")
async def release(c: Container = Depends(get_container)) -> dict[str, Any]:
    c.killswitch.release()
    c.bus.publish("safety.killswitch", None, killswitch=c.killswitch.status())
    await c.audit.record("safety.released")
    return {"killswitch": c.killswitch.status()}


@router.get("/audit")
async def audit(
    task_id: str | None = None, limit: int = 100, c: Container = Depends(get_container)
) -> list[dict[str, Any]]:
    rows = await c.audit.list(task_id=task_id, limit=limit)
    return [
        {
            "id": r.id,
            "ts": r.ts.isoformat(),
            "task_id": r.task_id,
            "event": r.event,
            "tool": r.tool,
            "decision": r.decision,
            "detail": r.detail,
        }
        for r in rows
    ]
