"""Tool contract.

A Tool is a typed, permission-annotated capability. Tools never decide whether
they are *allowed* to run — that is the ActionExecutor's job (security layer).
Tools only validate their own domain constraints (e.g. sandboxed paths) and
perform the operation.

The LLM proposes ``(tool_name, args)``; the executor validates ``args`` against
``Tool.Input``, checks policy, runs ``Tool.run`` with a timeout and then calls
``Tool.verify`` to check the postcondition.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.security.permissions import Permission

if TYPE_CHECKING:
    from app.security.sandbox import PathGuard


class ToolSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    description: str
    permissions: frozenset[Permission]
    environment: Literal["sandbox", "browser", "desktop", "mcp", "internal"] = "sandbox"
    timeout_s: float = 30.0
    reversible: bool = True
    idempotent: bool = False
    # Force approval even if all permissions are auto-approved.
    requires_approval: bool = False
    category: str = "general"


class Verification(BaseModel):
    """Result of checking an action's postcondition."""

    status: Literal["passed", "failed", "skipped"]
    detail: str = ""
    evidence: dict[str, Any] = Field(default_factory=dict)


class ToolOutput(BaseModel):
    """Base for tool outputs. ``summary`` is a short, model-facing description."""

    summary: str = ""


@dataclass
class ToolContext:
    task_id: str | None
    path_guard: PathGuard
    # app.computer.manager.ComputerManager (typed Any to keep tools free of import cycles).
    # Provides lazily-started sessions: ``await ctx.computer.browser(task_id)``.
    computer: Any = None
    settings: Any = None  # app.config.settings.Settings
    extra: dict[str, Any] = field(default_factory=dict)


class Tool(ABC):
    spec: ClassVar[ToolSpec]
    Input: ClassVar[type[BaseModel]]
    Output: ClassVar[type[ToolOutput]] = ToolOutput

    @abstractmethod
    async def run(self, args: Any, ctx: ToolContext) -> ToolOutput:
        """Perform the operation. Raise an AuraError subclass on failure."""

    def permissions_for(self, args: Any, ctx: ToolContext) -> frozenset[Permission]:
        """Effective permissions for this specific call.

        Override to escalate based on arguments (e.g. clicking a "Buy" button or
        running a command that executes arbitrary code adds SENSITIVE). Must be a
        superset of ``spec.permissions`` — tools may only escalate, never reduce.
        """
        return self.spec.permissions

    async def verify(self, args: Any, output: ToolOutput, ctx: ToolContext) -> Verification:
        """Check the postcondition. Override for state-changing tools."""
        return Verification(status="skipped", detail="no postcondition defined")

    async def health(self) -> tuple[bool, str]:
        return True, "ok"

    @classmethod
    def describe(cls) -> dict[str, Any]:
        """JSON-serializable description including input/output JSON Schemas."""
        return {
            **cls.spec.model_dump(mode="json"),
            "permissions": sorted(p.value for p in cls.spec.permissions),
            "input_schema": cls.Input.model_json_schema(),
            "output_schema": cls.Output.model_json_schema(),
        }
