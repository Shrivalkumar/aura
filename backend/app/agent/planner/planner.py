"""Hierarchical planner.

Strategic + tactical planning: one structured call produces a ``Plan`` (strategy
summary + dependency-ordered subtasks with pre/postconditions).
Action planning: one structured call per step produces a ``NextAction``.

Structured output (validated by Pydantic) is used instead of native tool
calling because it is the most portable mechanism across free-tier models;
the executor validates tool arguments against each tool's schema anyway.
"""

from __future__ import annotations

from typing import Any, Protocol

from app.agent.planner import prompts
from app.core.errors import InvalidModelOutput
from app.llm.base import Message, Purpose
from app.schemas.agent import FinalReport, NextAction, Plan, PlanDraft, Subtask, VerificationVerdict
from app.tools.base import Tool


class StructuredLLM(Protocol):
    """The subset of LLMRouter the planner needs (eases testing)."""

    async def generate_structured(
        self, purpose: Purpose, messages: list[Message], output_model: type[Any], *, task_id: str | None = None
    ) -> tuple[Any, Any]: ...


class Planner:
    def __init__(self, llm: StructuredLLM, role: str = "main") -> None:
        self.llm = llm
        self.role = role

    def _messages(self, user: str) -> list[Message]:
        return [Message(role="system", content=prompts.system_prompt(self.role)), Message(role="user", content=user)]

    async def make_plan(
        self,
        objective: str,
        environment: str,
        tools: list[Tool],
        memory_context: str,
        *,
        task_id: str | None,
        extra: str = "",
        delegate: bool = False,
        parallel: bool = False,
    ) -> Plan:
        if delegate:
            extra = f"{extra}\n{prompts.delegation_instructions(environment, parallel)}"
        draft, _ = await self.llm.generate_structured(
            Purpose.PLANNING,
            self._messages(prompts.planning_prompt(objective, environment, tools, memory_context, extra)),
            PlanDraft,
            task_id=task_id,
        )
        plan = Plan(**draft.model_dump())
        if plan.has_cycle():
            raise InvalidModelOutput("plan has cyclic dependencies")
        allowed_roles = set(prompts.DELEGATION_ROLES) if delegate else set()
        if environment != "browser":
            allowed_roles -= {"research", "browser"}
        for s in plan.subtasks:
            # Unknown / unavailable roles (or delegation off) fall back to the coordinating agent.
            role = (s.assigned_agent or "").strip().lower() or None
            s.assigned_agent = role if role in allowed_roles else None
        return plan

    async def replan(
        self,
        objective: str,
        environment: str,
        tools: list[Tool],
        memory_context: str,
        old: Plan,
        reason: str,
        progress: str,
        *,
        task_id: str | None,
        delegate: bool = False,
        parallel: bool = False,
    ) -> Plan:
        extra = (
            f"A previous plan (v{old.version}) must be revised.\nREASON: {reason}\n"
            f"PROGRESS SO FAR (keep completed work; do not redo it):\n{progress}\n"
            f"PREVIOUS PLAN:\n{plan_text(old)}"
        )
        new = await self.make_plan(
            objective,
            environment,
            tools,
            memory_context,
            task_id=task_id,
            extra=extra,
            delegate=delegate,
            parallel=parallel,
        )
        new.version = old.version + 1
        # Carry over completion state for subtasks with identical titles.
        done_titles = {s.title.strip().lower() for s in old.subtasks if s.status == "done"}
        for s in new.subtasks:
            if s.title.strip().lower() in done_titles:
                s.status = "done"
        return new

    async def next_action(self, *, task_id: str | None, tools: list[Tool], **kw: Any) -> NextAction:
        action, _ = await self.llm.generate_structured(
            Purpose.ACTION, self._messages(prompts.action_prompt(tools=tools, **kw)), NextAction, task_id=task_id
        )
        if action.decision == "act" and not action.tool:
            raise InvalidModelOutput("decision 'act' requires a tool name")
        return action  # type: ignore[no-any-return]

    async def verify(
        self, objective: str, claim: str, postconditions: list[str], evidence: str, *, task_id: str | None
    ) -> VerificationVerdict:
        verdict, _ = await self.llm.generate_structured(
            Purpose.VERIFICATION,
            [
                Message(role="system", content=prompts.system_prompt("verification")),
                Message(role="user", content=prompts.verification_prompt(objective, claim, postconditions, evidence)),
            ],
            VerificationVerdict,
            task_id=task_id,
        )
        return verdict  # type: ignore[no-any-return]

    async def report(self, objective: str, plan: Plan | None, evidence: str, *, task_id: str | None) -> FinalReport:
        rep, _ = await self.llm.generate_structured(
            Purpose.SUMMARIZATION,
            [
                Message(role="system", content=prompts.system_prompt("reporting")),
                Message(
                    role="user",
                    content=prompts.report_prompt(objective, plan_text(plan) if plan else "(no plan)", evidence),
                ),
            ],
            FinalReport,
            task_id=task_id,
        )
        return rep  # type: ignore[no-any-return]


def subtask_text(st: Subtask | None) -> str:
    if st is None:
        return "(none — all subtasks are complete or blocked)"
    lines = [f"{st.id}: {st.title}", st.description]
    if st.preconditions:
        lines.append("Preconditions: " + "; ".join(st.preconditions))
    if st.postconditions:
        lines.append("Postconditions: " + "; ".join(st.postconditions))
    return "\n".join(x for x in lines if x)


def plan_text(plan: Plan) -> str:
    out = [f"(v{plan.version}) {plan.summary}"]
    for s in plan.subtasks:
        dep = f" after {','.join(s.depends_on)}" if s.depends_on else ""
        who = f" (delegated to {s.assigned_agent})" if s.assigned_agent and s.assigned_agent != "main" else ""
        out.append(f"[{s.status}] {s.id}: {s.title}{dep}{who}")
    return "\n".join(out)
