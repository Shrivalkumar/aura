"""ActionExecutor — the security boundary between model proposals and the computer.

Pipeline for every action:
  1. audit "action.requested"
  2. kill-switch check
  3. resolve tool; validate args against the tool's input schema
  4. policy evaluation (allow / deny / needs_approval) -> audit
  5. human approval if needed (persisted, awaited, audited)
  6. run with a hard timeout
  7. persist screenshots that tools return (``screenshot_b64`` field is stripped)
  8. postcondition verification
  9. audit "action.result"

Errors never escape as successes: any exception becomes a ``failed`` result
with a structured error, and unexpected exceptions are logged with traceback.
"""

from __future__ import annotations

import asyncio
import base64
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from app.core.errors import AuraError, EmergencyStopActive, ToolTimeout
from app.database.models import ScreenshotRow, new_id
from app.database.session import Database
from app.observability.logging import get_logger
from app.security.approvals import ApprovalService
from app.security.audit import AuditLog
from app.security.killswitch import KillSwitch
from app.security.permissions import Permission
from app.security.policy import PolicyEngine
from app.security.sandbox import PathGuard
from app.tools.base import ToolContext, Verification
from app.tools.registry import ToolRegistry

log = get_logger(__name__)


class ActionRequest(BaseModel):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    task_id: str | None = None
    step_id: str | None = None
    rationale: str | None = None


class ActionResult(BaseModel):
    status: Literal["succeeded", "failed", "denied", "rejected"]
    tool: str
    output: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    verification: Verification | None = None
    permission_decision: str | None = None
    permissions: list[str] = Field(default_factory=list)
    duration_ms: float = 0.0
    screenshot_id: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == "succeeded" and (self.verification is None or self.verification.status != "failed")


StatusCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


class ActionExecutor:
    def __init__(
        self,
        *,
        registry: ToolRegistry,
        policy: PolicyEngine,
        approvals: ApprovalService,
        audit: AuditLog,
        killswitch: KillSwitch,
        path_guard: PathGuard,
        db: Database,
        settings: Any,
        computer: Any = None,
    ) -> None:
        self.registry = registry
        self.policy = policy
        self.approvals = approvals
        self.audit = audit
        self.killswitch = killswitch
        self.path_guard = path_guard
        self.db = db
        self.settings = settings
        self.computer = computer
        self.screenshot_dir = Path(settings.data_dir) / "screenshots"

    def context(self, task_id: str | None) -> ToolContext:
        return ToolContext(task_id=task_id, path_guard=self.path_guard, computer=self.computer, settings=self.settings)

    async def execute(
        self,
        req: ActionRequest,
        *,
        grants: frozenset[Permission] = frozenset(),
        allowed_tools: frozenset[str] | None = None,
        injection_risk: bool = False,
        on_status: StatusCallback | None = None,
        pre_approved: bool = False,
    ) -> ActionResult:
        t0 = time.perf_counter()
        await self.audit.record(
            "action.requested",
            task_id=req.task_id,
            tool=req.tool,
            detail={"args": req.args, "rationale": req.rationale, "step_id": req.step_id},
        )

        def done(status: str, **kw: Any) -> ActionResult:
            return ActionResult(status=status, tool=req.tool, duration_ms=(time.perf_counter() - t0) * 1000, **kw)  # type: ignore[arg-type]

        try:
            self.killswitch.check()
            tool = self.registry.get(req.tool)
        except AuraError as e:
            await self.audit.record(
                "action.denied", task_id=req.task_id, tool=req.tool, decision="deny", detail={"error": e.to_dict()}
            )
            return done("denied", error=e.to_dict(), permission_decision="deny")

        try:
            args = tool.Input.model_validate(req.args)
        except ValidationError as e:
            err = {
                "code": "tool_input_invalid",
                "message": "arguments do not match the tool's input schema",
                "details": {"errors": e.errors(include_url=False, include_context=False)[:10]},
            }
            await self.audit.record("action.invalid_input", task_id=req.task_id, tool=req.tool, detail=err)
            return done("failed", error=err)

        ctx = self.context(req.task_id)
        try:
            decision = self.policy.evaluate(
                tool, args, ctx, grants=grants, allowed_tools=allowed_tools, injection_risk=injection_risk
            )
        except AuraError as e:
            # e.g. permissions_for inspecting a stale element
            await self.audit.record("policy.error", task_id=req.task_id, tool=req.tool, detail={"error": e.to_dict()})
            return done("failed", error=e.to_dict())
        await self.audit.record(
            "policy.decision",
            task_id=req.task_id,
            tool=req.tool,
            decision=decision.decision,
            detail={"permissions": decision.permissions, "reasons": decision.reasons},
        )
        perm_decision: str = decision.decision
        if decision.decision == "deny":
            return done(
                "denied",
                permission_decision="deny",
                permissions=decision.permissions,
                error={"code": "permission_denied", "message": "; ".join(decision.reasons), "details": {}},
            )
        if decision.decision == "needs_approval" and not pre_approved:
            if on_status:
                await on_status("awaiting_approval", {"permissions": decision.permissions, "reasons": decision.reasons})
            approval = await self.approvals.request(
                task_id=req.task_id,
                step_id=req.step_id,
                tool=req.tool,
                args=req.args,
                permissions=decision.permissions,
                reason="; ".join(decision.reasons),
            )
            if approval.status != "approved":
                return done(
                    "rejected",
                    permission_decision="rejected",
                    permissions=decision.permissions,
                    error={
                        "code": f"approval_{approval.status}",
                        "message": f"human approval {approval.status}"
                        + (f": {approval.decision_note}" if approval.decision_note else ""),
                        "details": {"approval_id": approval.id},
                    },
                )
            perm_decision = "approved"
            # Re-check: the kill switch may have been engaged while waiting.
            try:
                self.killswitch.check()
            except EmergencyStopActive as e:
                return done("denied", permission_decision="deny", error=e.to_dict())

        if on_status:
            await on_status("running", {})
        timeout = float(tool.spec.timeout_s)
        try:
            output = await asyncio.wait_for(tool.run(args, ctx), timeout=timeout + 5)
        except TimeoutError:
            err = ToolTimeout(f"{req.tool} exceeded timeout of {timeout:.0f}s").to_dict()
            await self.audit.record("action.result", task_id=req.task_id, tool=req.tool, decision="failed", detail=err)
            return done("failed", error=err, permission_decision=perm_decision, permissions=decision.permissions)
        except AuraError as e:
            await self.audit.record(
                "action.result", task_id=req.task_id, tool=req.tool, decision="failed", detail=e.to_dict()
            )
            return done(
                "failed", error=e.to_dict(), permission_decision=perm_decision, permissions=decision.permissions
            )
        except asyncio.CancelledError:
            await self.audit.record("action.cancelled", task_id=req.task_id, tool=req.tool)
            raise
        except Exception as e:
            log.error("tool_unexpected_error", tool=req.tool, task_id=req.task_id, exc_info=True)
            err = {"code": "internal_error", "message": f"{type(e).__name__}: {e}"[:500], "details": {}}
            await self.audit.record("action.result", task_id=req.task_id, tool=req.tool, decision="failed", detail=err)
            return done("failed", error=err, permission_decision=perm_decision, permissions=decision.permissions)

        out = output.model_dump(mode="json")
        screenshot_id = await self._store_screenshot(
            out, req.task_id, source="desktop" if tool.spec.category == "desktop" else "browser"
        )

        try:
            verification = await asyncio.wait_for(tool.verify(args, output, ctx), timeout=30)
        except TimeoutError:
            verification = Verification(status="failed", detail="verification timed out")
        except AuraError as e:
            verification = Verification(status="failed", detail=f"verification error: {e.message}")
        except Exception as e:
            log.error("verify_unexpected_error", tool=req.tool, exc_info=True)
            verification = Verification(status="failed", detail=f"verification crashed: {type(e).__name__}: {e}")

        await self.audit.record(
            "action.result",
            task_id=req.task_id,
            tool=req.tool,
            decision="succeeded",
            detail={"summary": out.get("summary", "")[:500], "verification": verification.model_dump()},
        )
        return done(
            "succeeded",
            output=out,
            verification=verification,
            permission_decision=perm_decision,
            permissions=decision.permissions,
            screenshot_id=screenshot_id,
        )

    async def _store_screenshot(
        self, out: dict[str, Any], task_id: str | None, source: Literal["browser", "desktop"] = "browser"
    ) -> str | None:
        b64 = out.pop("screenshot_b64", None)
        if not b64:
            return None
        try:
            raw = base64.b64decode(b64)
            return await self.save_png(raw, task_id, source=source)
        except Exception:
            log.warning("screenshot_store_failed", task_id=task_id, exc_info=True)
            return None

    async def save_png(
        self, raw: bytes, task_id: str | None, source: str = "browser", meta: dict[str, Any] | None = None
    ) -> str:
        from io import BytesIO

        from PIL import Image

        with Image.open(BytesIO(raw)) as im:
            w, h = im.size
        sid = new_id()
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        path = self.screenshot_dir / f"{sid}.png"
        await asyncio.to_thread(path.write_bytes, raw)
        async with self.db.session() as s:
            s.add(
                ScreenshotRow(
                    id=sid, task_id=task_id, path=str(path), width=w, height=h, source=source, meta=meta or {}
                )
            )
        return sid
