"""Deterministic test doubles. NEVER used in production code paths."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from app.core.errors import NotFoundError, ProviderUnavailable
from app.llm.base import Message, Purpose
from app.security.permissions import Permission
from app.tools.base import Tool, ToolContext, ToolOutput, ToolSpec, Verification


class ScriptedLLM:
    """Implements the router's generate_structured() with scripted responses.

    ``script`` maps an output model name (e.g. "PlanDraft", "NextAction") to a
    queue of responses: dicts, model instances, exceptions, or callables taking
    the messages and returning one of those.
    """

    def __init__(self, script: dict[str, list[Any]] | None = None, default: dict[str, Any] | None = None) -> None:
        self.script: dict[str, deque[Any]] = {k: deque(v) for k, v in (script or {}).items()}
        self.default = default or {}
        self.calls: list[tuple[str, str, list[Message]]] = []

    def push(self, model_name: str, *items: Any) -> None:
        self.script.setdefault(model_name, deque()).extend(items)

    async def generate_structured(
        self, purpose: Purpose, messages: list[Message], output_model: type[BaseModel], *, task_id: str | None = None
    ) -> tuple[Any, Any]:
        name = output_model.__name__
        self.calls.append((purpose.value, name, messages))
        q = self.script.get(name)
        if q:
            item = q.popleft()
        elif name in self.default:
            item = self.default[name]
        else:
            raise ProviderUnavailable(f"ScriptedLLM has no scripted response for {name}")
        if callable(item) and not isinstance(item, type):
            item = item(messages)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, BaseModel):
            return item, None
        return output_model.model_validate(item), None


class FakeWM:
    def __init__(self, goal: str, snap: dict[str, Any] | None = None) -> None:
        self.data: dict[str, Any] = snap or {"goal": goal, "items": []}

    def set_plan(self, text: str) -> None:
        self.data["plan"] = text

    def set_subtask(self, text: str) -> None:
        self.data["subtask"] = text

    def add_observation(self, text: str) -> None:
        self.data["items"].append(("obs", text[:100]))

    def add_step(self, text: str) -> None:
        self.data["items"].append(("step", text))

    def add_note(self, text: str) -> None:
        self.data["items"].append(("note", text))

    def to_prompt(self, max_chars: int = 4000) -> str:
        return str(self.data)[:max_chars]

    def snapshot(self) -> dict[str, Any]:
        return self.data


class FakeMemory:
    def __init__(self) -> None:
        self.ended: list[dict[str, Any]] = []

    def new_working_memory(self, goal: str, snapshot: dict[str, Any] | None = None) -> FakeWM:
        return FakeWM(goal, snapshot)

    async def context_for(self, objective: str) -> str:
        return ""

    async def on_task_start(self, task_id: str, objective: str) -> list[str]:
        return []

    async def on_task_end(
        self, task_id: str, objective: str, success: bool, summary: str, steps: list[dict[str, Any]], errors: list[str]
    ) -> None:
        self.ended.append({"task_id": task_id, "success": success, "steps": steps})


class FakeObserver:
    def __init__(self, text: str = "(workspace)", meta: dict[str, Any] | None = None) -> None:
        self.text = text
        self.meta = meta or {}

    async def observe(self, task_id: str, environment: str) -> tuple[str, dict[str, Any]]:
        return self.text, dict(self.meta)


# ---- simple tools -----------------------------------------------------------
class EchoIn(BaseModel):
    text: str


class EchoOut(ToolOutput):
    echoed: str


class EchoTool(Tool):
    spec = ToolSpec(name="echo", description="Echo text", permissions=frozenset({Permission.READ}), category="test")
    Input = EchoIn
    Output = EchoOut

    async def run(self, args: EchoIn, ctx: ToolContext) -> EchoOut:
        return EchoOut(summary=f"echoed {args.text}", echoed=args.text)


class NoteIn(BaseModel):
    name: str
    content: str = ""


class WriteNoteTool(Tool):
    """Writes a file via PathGuard (WRITE) with a real postcondition check."""

    spec = ToolSpec(
        name="write_note", description="Write a note file", permissions=frozenset({Permission.WRITE}), category="test"
    )
    Input = NoteIn

    async def run(self, args: NoteIn, ctx: ToolContext) -> ToolOutput:
        p = ctx.path_guard.resolve(args.name)
        p.write_text(args.content)
        return ToolOutput(summary=f"wrote {args.name}")

    async def verify(self, args: NoteIn, output: ToolOutput, ctx: ToolContext) -> Verification:
        p = ctx.path_guard.resolve(args.name)
        ok = p.exists() and p.read_text() == args.content
        return Verification(status="passed" if ok else "failed", detail="content matches" if ok else "mismatch")


class FailingTool(Tool):
    spec = ToolSpec(
        name="always_fail", description="Always fails", permissions=frozenset({Permission.READ}), category="test"
    )
    Input = EchoIn

    async def run(self, args: EchoIn, ctx: ToolContext) -> ToolOutput:
        raise NotFoundError(f"nothing named {args.text}")


class SensitiveTool(Tool):
    spec = ToolSpec(
        name="send_message",
        description="Send a message",
        permissions=frozenset({Permission.SENSITIVE}),
        category="test",
        reversible=False,
    )
    Input = EchoIn

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def run(self, args: EchoIn, ctx: ToolContext) -> ToolOutput:
        self.sent.append(args.text)
        return ToolOutput(summary="sent")


class SlowTool(Tool):
    spec = ToolSpec(
        name="slow", description="Sleeps", permissions=frozenset({Permission.READ}), category="test", timeout_s=0.1
    )
    Input = EchoIn

    async def run(self, args: EchoIn, ctx: ToolContext) -> ToolOutput:
        import asyncio

        await asyncio.sleep(30)
        return ToolOutput()


def plan(*titles: str, **kw: Any) -> dict[str, Any]:
    return {
        "summary": kw.get("summary", "test plan"),
        "subtasks": [{"id": f"s{i + 1}", "title": t, "postconditions": [f"{t} done"]} for i, t in enumerate(titles)],
    }


def act(tool: str, **args: Any) -> dict[str, Any]:
    return {"rationale": f"use {tool}", "decision": "act", "tool": tool, "args": args}


def decide(decision: str, msg: str = "") -> dict[str, Any]:
    return {"rationale": msg or decision, "decision": decision, "message": msg}


PASS = {"passed": True, "reason": "evidence confirms"}
FAIL = {"passed": False, "reason": "not shown", "missing": ["x"]}
REPORT = {"summary": "report", "completed": [], "incomplete": []}

Responder = Callable[[list[Message]], Any]
