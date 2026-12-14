"""Policy engine: decides allow / deny / needs_approval for a proposed action."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.security.killswitch import KillSwitch
from app.security.permissions import NEVER_AUTO_APPROVE, Permission
from app.tools.base import Tool, ToolContext

Decision = Literal["allow", "deny", "needs_approval"]


class PolicyDecision(BaseModel):
    decision: Decision
    permissions: list[str]
    reasons: list[str] = Field(default_factory=list)


class PolicyEngine:
    def __init__(self, auto_approve: frozenset[Permission], killswitch: KillSwitch) -> None:
        # Defense in depth: strip NEVER_AUTO_APPROVE even if misconfigured.
        self.auto_approve = frozenset(p for p in auto_approve if p not in NEVER_AUTO_APPROVE)
        self.killswitch = killswitch

    def effective_permissions(self, tool: Tool, args: Any, ctx: ToolContext) -> frozenset[Permission]:
        # Union with the static spec guarantees tools can only escalate.
        return frozenset(tool.permissions_for(args, ctx)) | tool.spec.permissions

    def evaluate(
        self,
        tool: Tool,
        args: Any,
        ctx: ToolContext,
        *,
        grants: frozenset[Permission] = frozenset(),
        denied_tools: frozenset[str] = frozenset(),
        allowed_tools: frozenset[str] | None = None,
        injection_risk: bool = False,
    ) -> PolicyDecision:
        perms = self.effective_permissions(tool, args, ctx)
        names = sorted(p.value for p in perms)
        if self.killswitch.engaged:
            return PolicyDecision(decision="deny", permissions=names, reasons=["emergency stop is active"])
        if tool.spec.name in denied_tools:
            return PolicyDecision(decision="deny", permissions=names, reasons=["tool is denied for this task"])
        if allowed_tools is not None and tool.spec.name not in allowed_tools:
            return PolicyDecision(
                decision="deny", permissions=names, reasons=["tool is not in this task's allowed tool set"]
            )

        reasons: list[str] = []
        granted = (self.auto_approve | grants) - NEVER_AUTO_APPROVE
        if Permission.SENSITIVE in perms:
            reasons.append("SENSITIVE operations always require explicit human approval")
        if tool.spec.requires_approval:
            reasons.append("tool is configured to always require approval")
        missing = sorted(p.value for p in perms - granted - {Permission.SENSITIVE})
        if missing:
            reasons.append(f"permission(s) not auto-approved: {', '.join(missing)}")
        if injection_risk and perms - {Permission.READ}:
            reasons.append(
                "possible prompt injection detected in recently read external content; "
                "non-read actions require approval"
            )
        if reasons:
            return PolicyDecision(decision="needs_approval", permissions=names, reasons=reasons)
        return PolicyDecision(decision="allow", permissions=names, reasons=["all permissions auto-approved"])
