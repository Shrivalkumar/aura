"""Structured representations used by the planner, runtime and API.

These are also the *output schemas* for LLM calls, so every field has a
description and constraints; model output is always validated against them.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class TaskStatus(StrEnum):
    PENDING = "pending"
    PLANNING = "planning"
    RUNNING = "running"
    PAUSED = "paused"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


TERMINAL_STATUSES = frozenset({TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED})
ACTIVE_STATUSES = frozenset({TaskStatus.PLANNING, TaskStatus.RUNNING, TaskStatus.WAITING_APPROVAL})


class AgentRole(StrEnum):
    MAIN = "main"
    RESEARCH = "research"
    CODING = "coding"
    BROWSER = "browser"
    DATA_ANALYSIS = "data_analysis"
    VERIFICATION = "verification"
    REPORTING = "reporting"


class TaskOptions(BaseModel):
    environment: Literal["browser", "desktop", "none"] = "browser"
    max_steps: int | None = Field(default=None, ge=1, le=500)
    start_url: str | None = None
    delegate: bool = False
    parallel: bool = False
    skill: str | None = None
    skill_inputs: dict[str, Any] = Field(default_factory=dict)
    # Tools available to this task (None = all for the role). Set by delegation.
    allowed_tools: list[str] | None = None
    # For child tasks created by delegation: the parent's subtask id this child works on.
    # Lets a resumed parent find (and resume, or reuse the result of) the existing child
    # instead of starting the work again.
    parent_subtask_id: str | None = None


class Subtask(BaseModel):
    id: str = Field(description="Short unique id like 's1', 's2'")
    title: str = Field(description="Imperative, concise title")
    description: str = Field(default="", description="What must be done and how success is recognized")
    depends_on: list[str] = Field(default_factory=list, description="ids of subtasks that must finish first")
    priority: int = Field(default=1, ge=1, le=5)
    preconditions: list[str] = Field(default_factory=list)
    postconditions: list[str] = Field(default_factory=list, description="Observable conditions proving completion")
    status: Literal["pending", "in_progress", "done", "failed", "skipped"] = "pending"
    assigned_agent: str | None = Field(default=None, description="optional specialist role for delegation")
    max_steps: int = Field(default=12, ge=1, le=100)


MAX_SUBTASKS = 20


class PlanDraft(BaseModel):
    """LLM output schema for strategic+tactical planning."""

    summary: str = Field(description="1-3 sentence strategy for achieving the objective")
    # Size bounds are enforced in the validator, not as JSON-schema minItems/maxItems: Gemini's
    # structured output rejects this schema with maxItems ("too many states for serving", HTTP 400).
    subtasks: list[Subtask] = Field(description="1-20 subtasks")
    assumptions: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(
        default_factory=list, description="Information needed from the user that cannot be safely assumed"
    )

    @field_validator("subtasks")
    @classmethod
    def _unique_ids(cls, v: list[Subtask]) -> list[Subtask]:
        if not 1 <= len(v) <= MAX_SUBTASKS:
            raise ValueError(f"a plan needs 1-{MAX_SUBTASKS} subtasks, got {len(v)}")
        ids = [s.id for s in v]
        if len(ids) != len(set(ids)):
            raise ValueError("subtask ids must be unique")
        known = set(ids)
        for s in v:
            unknown = [d for d in s.depends_on if d not in known]
            if unknown:
                raise ValueError(f"subtask {s.id} depends on unknown ids {unknown}")
            if s.id in s.depends_on:
                raise ValueError(f"subtask {s.id} depends on itself")
        return v


class Plan(PlanDraft):
    version: int = 1

    def subtask(self, sid: str | None) -> Subtask | None:
        return next((s for s in self.subtasks if s.id == sid), None)

    def next_ready(self) -> Subtask | None:
        done = {s.id for s in self.subtasks if s.status in ("done", "skipped")}
        for st in sorted(self.subtasks, key=lambda s: -s.priority):
            if st.status in ("pending", "in_progress") and all(d in done for d in st.depends_on):
                return st
        return None

    def ready_set(self) -> list[Subtask]:
        done = {s.id for s in self.subtasks if s.status in ("done", "skipped")}
        return [s for s in self.subtasks if s.status == "pending" and all(d in done for d in s.depends_on)]

    def all_done(self) -> bool:
        return all(s.status in ("done", "skipped") for s in self.subtasks)

    def has_cycle(self) -> bool:
        graph = {s.id: set(s.depends_on) for s in self.subtasks}
        visiting: set[str] = set()
        visited: set[str] = set()

        def dfs(n: str) -> bool:
            if n in visiting:
                return True
            if n in visited:
                return False
            visiting.add(n)
            if any(dfs(m) for m in graph.get(n, ())):
                return True
            visiting.discard(n)
            visited.add(n)
            return False

        return any(dfs(n) for n in graph)


class NextAction(BaseModel):
    """LLM output schema for the action planner (one decision per step)."""

    rationale: str = Field(
        description="Brief, auditable reason for this decision (1-2 sentences). No hidden reasoning."
    )
    decision: Literal["act", "subtask_done", "replan", "ask_user", "finish", "give_up"] = Field(
        description=(
            "act: execute one tool call. subtask_done: current subtask's postconditions are satisfied. "
            "replan: the plan is no longer valid. ask_user: required information is missing. "
            "finish: the whole objective is achieved. give_up: the objective cannot be achieved."
        )
    )
    tool: str | None = Field(default=None, description="Tool name when decision=act")
    args: dict[str, Any] = Field(default_factory=dict, description="Tool arguments matching the tool's input schema")
    expected_outcome: str = Field(default="", description="What should be observable after the action")
    message: str = Field(default="", description="Question for the user (ask_user) or reason (replan/give_up)")


class VerificationVerdict(BaseModel):
    """LLM output schema for subtask / task verification."""

    passed: bool
    reason: str = Field(description="Evidence-based justification referencing observed facts")
    missing: list[str] = Field(default_factory=list, description="Postconditions not yet satisfied")


class FinalReport(BaseModel):
    """LLM output schema for the reporting step."""

    summary: str
    completed: list[str] = Field(default_factory=list)
    incomplete: list[str] = Field(default_factory=list)


class TaskResult(BaseModel):
    success: bool
    summary: str
    completed: list[str] = Field(default_factory=list)
    incomplete: list[str] = Field(default_factory=list)
    verification: dict[str, Any] | None = None
