"""TaskRunner: the observe -> decide -> (approve) -> act -> verify loop for one task.

Guarantees:
- Every action goes through the ActionExecutor (permissions, approval, audit).
- Bounded: max steps, per-subtask budgets, max replans, identical-failure blocking.
- A task is only ``completed`` when the verifier confirms the objective from
  evidence; otherwise it ends ``failed`` with an honest report.
- A checkpoint is written after every step so interrupted tasks can resume.
- After an interruption, steps with unknown outcome are never blindly repeated:
  the planner is told to check the current state first.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any

from app.agent.planner.planner import Planner, plan_text, subtask_text
from app.agent.recovery.policy import FailureTracker, action_signature, advise
from app.agent.runtime.executor import ActionExecutor, ActionRequest, ActionResult
from app.agent.runtime.ports import MemoryPort, ObservationPort
from app.agent.state.repository import TaskRepository
from app.core.errors import AuraError, LLMError
from app.observability.logging import get_logger
from app.schemas.agent import NextAction, Plan, TaskOptions, TaskResult, TaskStatus
from app.security.injection import detect_injection
from app.security.permissions import Permission
from app.tools.base import Tool
from app.tools.registry import ToolRegistry

log = get_logger(__name__)


class PauseGate:
    def __init__(self) -> None:
        self._ev = asyncio.Event()
        self._ev.set()

    def pause(self) -> None:
        self._ev.clear()

    def resume(self) -> None:
        self._ev.set()

    @property
    def paused(self) -> bool:
        return not self._ev.is_set()

    async def wait(self) -> None:
        await self._ev.wait()


class TaskRunner:
    def __init__(
        self,
        *,
        task_id: str,
        repo: TaskRepository,
        planner: Planner,
        executor: ActionExecutor,
        registry: ToolRegistry,
        memory: MemoryPort,
        observer: ObservationPort,
        settings: Any,
        gate: PauseGate | None = None,
        child_runner: Callable[[str, Any, str], Awaitable[TaskResult]] | None = None,
    ) -> None:
        self.task_id = task_id
        self.repo = repo
        self.planner = planner
        self.executor = executor
        self.registry = registry
        self.memory = memory
        self.observer = observer
        self.settings = settings
        self.gate = gate or PauseGate()
        self.child_runner = child_runner
        self.failures = FailureTracker(max_identical=2, replan_after=3)
        self.evidence: deque[str] = deque(maxlen=12)
        self.user_messages: list[str] = []
        self.injection_risk_steps = 0
        self.subtask_steps: dict[str, int] = {}
        self.false_done_claims: dict[str, int] = {}
        self.planner_failures = 0
        self.subtask_log: dict[str, list[str]] = {}

    # ------------------------------------------------------------------ helpers
    def _tools(self, opts: TaskOptions) -> list[Tool]:
        tools = self.registry.all()
        if opts.allowed_tools is not None:
            allowed = set(opts.allowed_tools)
            tools = [t for t in tools if t.spec.name in allowed]
        if opts.environment != "browser":
            tools = [t for t in tools if t.spec.environment != "browser"]
        if opts.environment != "desktop":
            tools = [t for t in tools if t.spec.environment != "desktop"]
        return tools

    def _grants(self, opts: TaskOptions) -> frozenset[Permission]:
        # Choosing the browser environment is explicit user intent to use the web.
        return frozenset({Permission.EXTERNAL}) if opts.environment == "browser" else frozenset()

    async def _note(self, text: str, subtask_id: str | None = None, kind: str = "note") -> None:
        await self.repo.add_step(
            self.task_id, kind=kind, status="succeeded", rationale=text[:2000], subtask_id=subtask_id
        )

    async def _checkpoint(self, plan: Plan | None, wm: Any) -> None:
        steps = await self.repo.steps(self.task_id)
        await self.repo.save_checkpoint(
            self.task_id,
            len(steps),
            {
                "plan": plan.model_dump(mode="json") if plan else None,
                "working_memory": wm.snapshot(),
                "failures": self.failures.snapshot(),
                "evidence": list(self.evidence),
                "subtask_steps": self.subtask_steps,
                "false_done_claims": self.false_done_claims,
                "injection_risk_steps": self.injection_risk_steps,
            },
        )

    def _restore(self, state: dict[str, Any]) -> None:
        self.failures.restore(state.get("failures", {}))
        self.evidence.extend(state.get("evidence", []))
        self.subtask_steps = dict(state.get("subtask_steps", {}))
        self.false_done_claims = dict(state.get("false_done_claims", {}))
        self.injection_risk_steps = int(state.get("injection_risk_steps", 0))

    @staticmethod
    def _result_text(res: ActionResult) -> str:
        parts = [f"tool={res.tool} status={res.status}"]
        if res.output:
            summary = res.output.get("summary") or ""
            parts.append(f"summary: {summary[:1500]}")
            extra = {k: v for k, v in res.output.items() if k != "summary"}
            if extra:
                from app.agent.planner.prompts import to_json

                parts.append(f"output: {to_json(extra, 2500)}")
        if res.error:
            parts.append(f"error[{res.error.get('code')}]: {str(res.error.get('message'))[:800]}")
        if res.verification:
            parts.append(f"verification: {res.verification.status} — {res.verification.detail[:400]}")
        return "\n".join(parts)

    # ------------------------------------------------------------------ main
    async def run(self) -> TaskResult:
        task = await self.repo.get(self.task_id)
        opts = TaskOptions(**(task.options or {}))
        objective = task.objective
        tools = self._tools(opts)
        grants = self._grants(opts)
        allowed = frozenset(opts.allowed_tools) if opts.allowed_tools is not None else None
        max_steps = opts.max_steps or self.settings.max_steps_per_task

        checkpoint = await self.repo.latest_checkpoint(self.task_id)
        resuming = checkpoint is not None and task.plan is not None
        plan: Plan | None = Plan(**task.plan) if task.plan else None
        wm = self.memory.new_working_memory(
            objective, checkpoint.state.get("working_memory") if (resuming and checkpoint) else None
        )
        if resuming and checkpoint:
            self._restore(checkpoint.state)
            if checkpoint.state.get("plan"):
                plan = Plan(**checkpoint.state["plan"])
            wm.add_note(
                "Task resumed after interruption. Any step marked 'outcome unknown' may or may not have "
                "taken effect: check the current state before repeating it."
            )
            await self._note("Resumed from checkpoint", kind="note")
        else:
            prefs = await self.memory.on_task_start(self.task_id, objective)
            if prefs:
                await self._note("Stored user preference(s) from the objective: " + "; ".join(prefs))

        memory_ctx = await self.memory.context_for(objective)

        if plan is None:
            await self.repo.set_status(self.task_id, TaskStatus.PLANNING)
            try:
                plan = await self.planner.make_plan(
                    objective, opts.environment, tools, memory_ctx, task_id=self.task_id
                )
            except AuraError as e:
                return await self._finish_failed(
                    objective,
                    None,
                    f"planning failed: {e.message}",
                    {**e.to_dict(), "message": f"planning failed: {e.message}"},
                    wm,
                )
            await self.repo.update(self.task_id, plan=plan.model_dump(mode="json"))
            await self.repo.add_step(
                self.task_id,
                kind="plan",
                status="succeeded",
                rationale=plan.summary,
                output={
                    "subtasks": [s.title for s in plan.subtasks],
                    "assumptions": plan.assumptions,
                    "missing_information": plan.missing_information,
                },
            )
            if plan.missing_information:
                wm.add_note(
                    "Missing information (proceeding on stated assumptions): " + "; ".join(plan.missing_information)
                )
        wm.set_plan(plan_text(plan))
        await self.repo.set_status(self.task_id, TaskStatus.RUNNING)

        # Optional start URL — executed as a normal, audited action.
        if not resuming and opts.environment == "browser" and opts.start_url and self.registry.has("browser_navigate"):
            await self._act(
                NextAction(
                    rationale="Open the start URL given by the user",
                    decision="act",
                    tool="browser_navigate",
                    args={"url": opts.start_url},
                ),
                None,
                grants,
                allowed,
                wm,
            )

        if opts.delegate and self.child_runner is not None:
            delegated = await self._run_delegated(plan, opts, wm)
            if delegated is not None:
                return delegated

        last_result = "(none yet)"
        action_count = (await self.repo.get(self.task_id)).step_count

        while True:
            await self.gate.wait()
            if action_count >= max_steps:
                return await self._finish_failed(
                    objective,
                    plan,
                    f"step budget of {max_steps} actions exhausted",
                    {"code": "budget_exceeded", "message": "max steps reached", "details": {"max_steps": max_steps}},
                    wm,
                )
            subtask = plan.next_ready()
            if subtask is None:
                if plan.all_done():
                    return await self._finalize(objective, plan, wm, claim="All subtasks completed.")
                plan = await self._replan(objective, opts, tools, plan, "remaining subtasks are failed or blocked", wm)
                if plan is None:
                    return await self._finish_failed(
                        objective, self._last_plan, "subtasks blocked and replanning budget exhausted", None, wm
                    )
                continue
            if subtask.status == "pending":
                subtask.status = "in_progress"
                await self.repo.update(self.task_id, plan=plan.model_dump(mode="json"))
            wm.set_subtask(subtask_text(subtask))

            # Per-subtask budget
            used = self.subtask_steps.get(subtask.id, 0)
            if used >= subtask.max_steps * 2:
                subtask.status = "failed"
                await self._note(f"Subtask {subtask.id} exceeded its step budget", subtask.id)
                continue

            # OBSERVE
            obs_text, obs_meta = await self._observe(opts, wm)

            # DECIDE
            user_ctx = ("\nUSER MESSAGES:\n" + "\n".join(self.user_messages)) if self.user_messages else ""
            try:
                decision = await self.planner.next_action(
                    task_id=self.task_id,
                    tools=tools,
                    objective=objective,
                    plan_text=plan_text(plan),
                    subtask_text=subtask_text(subtask)
                    + (
                        "\nActions already taken for this subtask:\n"
                        + "\n".join(self.subtask_log.get(subtask.id, [])[-8:])
                        if self.subtask_log.get(subtask.id)
                        else "\nNo actions taken for this subtask yet."
                    ),
                    working_memory=wm.to_prompt(3500) + user_ctx,
                    observation=obs_text,
                    last_result=last_result,
                    memory_context=memory_ctx,
                    steps_left=max_steps - action_count,
                )
                self.planner_failures = 0
            except LLMError as e:
                self.planner_failures += 1
                await self._note(f"Action planner error: {e.message}", subtask.id)
                if self.planner_failures >= 3 or not e.retryable:
                    return await self._finish_failed(
                        objective, plan, f"model unavailable: {e.message}", e.to_dict(), wm
                    )
                await asyncio.sleep(min(2.0 * self.planner_failures, 6.0))
                continue

            # ACT / CONTROL
            if decision.decision == "act":
                res = await self._act(decision, subtask.id, grants, allowed, wm, obs_meta)
                action_count += 1
                self.subtask_steps[subtask.id] = used + 1
                last_result = self._result_text(res) if res else "(action was not executed — see notes)"
                outcome = "OK" if (res and res.ok) else "FAILED"
                self.subtask_log.setdefault(subtask.id, []).append(f"- {outcome} {decision.tool} {decision.args}"[:300])
                if self.failures.should_replan:
                    self.failures.reset_consecutive()
                    new_plan = await self._replan(
                        objective, opts, tools, plan, "repeated consecutive action failures", wm
                    )
                    if new_plan is None:
                        return await self._finish_failed(
                            objective, plan, "repeated failures and replanning budget exhausted", None, wm
                        )
                    plan = new_plan
            elif decision.decision == "subtask_done":
                verdict = await self._verify(
                    objective,
                    f"Subtask {subtask.id} '{subtask.title}' is complete. " + decision.rationale,
                    subtask.postconditions,
                    obs_text,
                    subtask.id,
                )
                if verdict is None or verdict.passed:
                    subtask.status = "done"
                    wm.add_step(f"[done] {subtask.id}: {subtask.title}")
                    last_result = f"Subtask {subtask.id} verified complete."
                else:
                    n = self.false_done_claims.get(subtask.id, 0) + 1
                    self.false_done_claims[subtask.id] = n
                    last_result = (
                        f"Verification REJECTED the claim that {subtask.id} is done: {verdict.reason}. "
                        f"Missing: {verdict.missing}"
                    )
                    if n >= 2:
                        new_plan = await self._replan(
                            objective, opts, tools, plan, f"subtask {subtask.id} repeatedly failed verification", wm
                        )
                        if new_plan is None:
                            return await self._finish_failed(
                                objective, plan, f"could not satisfy subtask {subtask.id}", None, wm
                            )
                        plan = new_plan
                await self.repo.update(self.task_id, plan=plan.model_dump(mode="json"))
            elif decision.decision == "finish":
                result = await self._finalize(objective, plan, wm, claim=decision.rationale, require_verified=True)
                if result is not None:
                    return result
                last_result = "Final verification rejected completion; continue working on unmet requirements."
            elif decision.decision == "replan":
                new_plan = await self._replan(objective, opts, tools, plan, decision.message or decision.rationale, wm)
                if new_plan is None:
                    return await self._finish_failed(objective, plan, "replanning budget exhausted", None, wm)
                plan = new_plan
            elif decision.decision == "ask_user":
                await self._note(f"Question for user: {decision.message or decision.rationale}", subtask.id)
                await self.repo.set_status(
                    self.task_id,
                    TaskStatus.PAUSED,
                    result={
                        "success": False,
                        "summary": "Waiting for user input",
                        "completed": [],
                        "incomplete": [],
                        "verification": None,
                        "question": decision.message or decision.rationale,
                    },
                )
                self.gate.pause()
                await self._checkpoint(plan, wm)
                await self.gate.wait()
                await self.repo.set_status(self.task_id, TaskStatus.RUNNING)
                last_result = "User responded: " + ("; ".join(self.user_messages[-3:]) or "(no message)")
            elif decision.decision == "give_up":
                return await self._finish_failed(objective, plan, decision.message or decision.rationale, None, wm)

            await self._checkpoint(plan, wm)

    # ------------------------------------------------------------------ pieces
    _last_plan: Plan | None = None

    async def _observe(self, opts: TaskOptions, wm: Any) -> tuple[str, dict[str, Any]]:
        try:
            text, meta = await self.observer.observe(self.task_id, opts.environment)
        except AuraError as e:
            return f"(observation failed: {e.message})", {}
        except Exception as e:
            log.warning("observe_failed", task_id=self.task_id, exc_info=True)
            return f"(observation failed: {type(e).__name__})", {}
        if meta.get("injection"):
            self.injection_risk_steps = 3
            await self._note("Possible prompt injection in observed content: " + "; ".join(meta["injection"])[:500])
        wm.add_observation(text[:600])
        return text, meta

    async def _act(
        self,
        decision: NextAction,
        subtask_id: str | None,
        grants: frozenset[Permission],
        allowed: frozenset[str] | None,
        wm: Any,
        obs_meta: dict[str, Any] | None = None,
    ) -> ActionResult | None:
        tool, args = decision.tool or "", decision.args or {}
        sig = action_signature(tool, args)
        if self.failures.blocked(sig):
            await self._note(
                f"Blocked repeating an identical failing action ({tool}); a different approach is required.", subtask_id
            )
            wm.add_note(f"Do NOT repeat {tool} with the same arguments: it failed {self.failures.max_identical}x.")
            self.failures.record(sig, ok=False)
            return None
        step = await self.repo.add_step(
            self.task_id,
            kind="action",
            status="proposed",
            tool=tool,
            args=args,
            rationale=decision.rationale,
            subtask_id=subtask_id,
            idempotency_key=sig,
            # the state the decision was based on (visible in the UI while awaiting approval/running)
            screenshot_id=(obs_meta or {}).get("screenshot_id"),
        )

        async def on_status(status: str, info: dict[str, Any]) -> None:
            if status == "awaiting_approval":
                await self.repo.update_step(step.id, status="awaiting_approval", permission_decision="needs_approval")
                await self.repo.set_status(self.task_id, TaskStatus.WAITING_APPROVAL)
            elif status == "running":
                await self.repo.update_step(step.id, status="running")
                task = await self.repo.get(self.task_id)
                if task.status == TaskStatus.WAITING_APPROVAL.value:
                    await self.repo.set_status(self.task_id, TaskStatus.RUNNING)

        injection_risk = self.injection_risk_steps > 0
        res = await self.executor.execute(
            ActionRequest(tool=tool, args=args, task_id=self.task_id, step_id=step.id, rationale=decision.rationale),
            grants=grants,
            allowed_tools=allowed,
            injection_risk=injection_risk,
            on_status=on_status,
        )
        if self.injection_risk_steps > 0:
            self.injection_risk_steps -= 1
        task = await self.repo.get(self.task_id)
        if task.status == TaskStatus.WAITING_APPROVAL.value:
            await self.repo.set_status(self.task_id, TaskStatus.RUNNING)

        status = (
            "succeeded"
            if res.status == "succeeded"
            else ("denied" if res.status in ("denied", "rejected") else "failed")
        )
        if res.status == "succeeded" and res.verification and res.verification.status == "failed":
            status = "failed"
        await self.repo.update_step(
            step.id,
            status=status,
            output=res.output,
            error=res.error,
            verification=res.verification.model_dump() if res.verification else None,
            permission_decision=res.permission_decision,
            duration_ms=res.duration_ms,
            screenshot_id=res.screenshot_id or (obs_meta or {}).get("screenshot_id"),
        )
        ok = res.ok
        self.failures.record(sig, ok)
        text = self._result_text(res)
        if res.output and detect_injection(str(res.output)[:20000]):
            self.injection_risk_steps = 3
        self.evidence.append(f"[{tool} {args}] -> {text[:900]}")
        if ok:
            wm.add_step(f"OK {tool}: {(res.output or {}).get('summary', '')[:200]}")
        else:
            adv = advise(res.error, verification_failed=bool(res.verification and res.verification.status == "failed"))
            detail = (res.error or {}).get("message", res.verification.detail if res.verification else "")
            wm.add_step(f"FAILED {tool}: {detail}"[:300])
            wm.add_note(f"Recovery hint ({adv.strategy}): {adv.hint}")
        return res

    async def _verify(
        self, objective: str, claim: str, postconditions: list[str], obs_text: str, subtask_id: str | None
    ) -> Any:
        evidence = "\n".join(self.evidence) + f"\n\nCURRENT OBSERVATION:\n{obs_text[:3000]}"
        try:
            verdict = await self.planner.verify(objective, claim, postconditions, evidence, task_id=self.task_id)
        except LLMError as e:
            await self.repo.add_step(
                self.task_id,
                kind="verify",
                status="failed",
                subtask_id=subtask_id,
                rationale=f"verifier unavailable: {e.message}",
                error=e.to_dict(),
            )
            # Fail closed: an unverifiable claim is not accepted.
            from app.schemas.agent import VerificationVerdict

            return VerificationVerdict(passed=False, reason=f"verifier unavailable: {e.message}")
        await self.repo.add_step(
            self.task_id,
            kind="verify",
            status="succeeded" if verdict.passed else "failed",
            subtask_id=subtask_id,
            rationale=verdict.reason,
            verification={
                "status": "passed" if verdict.passed else "failed",
                "detail": verdict.reason,
                "missing": verdict.missing,
            },
        )
        return verdict

    async def _replan(
        self, objective: str, opts: TaskOptions, tools: list[Tool], plan: Plan, reason: str, wm: Any
    ) -> Plan | None:
        task = await self.repo.get(self.task_id)
        self._last_plan = plan
        if task.replan_count >= self.settings.max_replans:
            await self._note(f"Replan needed ({reason}) but replanning budget is exhausted")
            return None
        try:
            new = await self.planner.replan(
                objective,
                opts.environment,
                tools,
                await self.memory.context_for(objective),
                plan,
                reason,
                "\n".join(self.evidence),
                task_id=self.task_id,
            )
        except AuraError as e:
            await self._note(f"Replanning failed: {e.message}")
            return None
        await self.repo.update(self.task_id, plan=new.model_dump(mode="json"), replan_count=task.replan_count + 1)
        await self.repo.add_step(
            self.task_id,
            kind="replan",
            status="succeeded",
            rationale=f"{reason} → {new.summary}",
            output={"subtasks": [f"[{s.status}] {s.title}" for s in new.subtasks]},
        )
        wm.set_plan(plan_text(new))
        self.failures.reset_consecutive()
        return new

    async def _run_delegated(self, plan: Plan, opts: TaskOptions, wm: Any) -> TaskResult | None:
        """Run subtasks assigned to specialist agents as child tasks. Returns None to continue normally."""
        assert self.child_runner is not None
        if not any(s.assigned_agent and s.assigned_agent != "main" for s in plan.subtasks):
            return None
        while True:
            ready = [s for s in plan.ready_set() if s.assigned_agent and s.assigned_agent != "main"]
            if not ready:
                break
            batch = ready if opts.parallel else ready[:1]
            for s in batch:
                s.status = "in_progress"
            await self.repo.update(self.task_id, plan=plan.model_dump(mode="json"))
            for s in batch:
                await self.repo.add_step(
                    self.task_id,
                    kind="delegate",
                    status="running",
                    subtask_id=s.id,
                    rationale=f"Delegating '{s.title}' to {s.assigned_agent} agent",
                )
            results = await asyncio.gather(
                *(self.child_runner(self.task_id, s, s.assigned_agent or "main") for s in batch),
                return_exceptions=True,
            )
            for s, r in zip(batch, results, strict=True):
                if isinstance(r, BaseException):
                    if isinstance(r, asyncio.CancelledError):
                        raise r
                    s.status = "failed"
                    self.evidence.append(f"[delegate {s.id}] error: {r}")
                    await self._note(f"Delegated subtask {s.id} errored: {r}", s.id)
                else:
                    s.status = "done" if r.success else "failed"
                    self.evidence.append(f"[delegate {s.id} → {s.assigned_agent}] success={r.success}: {r.summary}")
                    wm.add_step(f"{'OK' if r.success else 'FAILED'} delegated {s.id}: {r.summary[:200]}")
            await self.repo.update(self.task_id, plan=plan.model_dump(mode="json"))
            await self._checkpoint(plan, wm)
        return None

    async def _finalize(
        self, objective: str, plan: Plan, wm: Any, *, claim: str, require_verified: bool = False
    ) -> Any:
        verdict = await self._verify(
            objective,
            f"The objective is fully achieved. {claim}",
            [pc for s in plan.subtasks for pc in s.postconditions][:20],
            "(see evidence)",
            None,
        )
        if not verdict.passed:
            if require_verified:
                return None
            return await self._finish_failed(
                objective,
                plan,
                f"final verification failed: {verdict.reason}",
                {"code": "verification_failed", "message": verdict.reason, "details": {"missing": verdict.missing}},
                wm,
            )
        for s in plan.subtasks:
            if s.status in ("pending", "in_progress"):
                s.status = "done"
        await self.repo.update(self.task_id, plan=plan.model_dump(mode="json"))
        report = await self._report(objective, plan)
        result = TaskResult(
            success=True,
            summary=report[0],
            completed=report[1],
            incomplete=report[2],
            verification={"passed": True, "reason": verdict.reason},
        )
        await self.repo.add_step(self.task_id, kind="finish", status="succeeded", rationale=result.summary)
        await self.repo.set_status(self.task_id, TaskStatus.COMPLETED, result=result.model_dump())
        await self._remember(objective, result)
        return result

    async def _finish_failed(
        self, objective: str, plan: Plan | None, reason: str, error: dict[str, Any] | None, wm: Any
    ) -> TaskResult:
        summary, completed, incomplete = await self._report(objective, plan, failure=reason)
        result = TaskResult(
            success=False,
            summary=summary,
            completed=completed,
            incomplete=incomplete,
            verification={"passed": False, "reason": reason},
        )
        await self.repo.add_step(self.task_id, kind="finish", status="failed", rationale=reason[:2000])
        await self.repo.set_status(
            self.task_id,
            TaskStatus.FAILED,
            error=error or {"code": "task_failed", "message": reason, "details": {}},
            result=result.model_dump(),
        )
        await self._remember(objective, result)
        return result

    async def _report(
        self, objective: str, plan: Plan | None, failure: str | None = None
    ) -> tuple[str, list[str], list[str]]:
        done = [s.title for s in plan.subtasks if s.status == "done"] if plan else []
        not_done = [s.title for s in plan.subtasks if s.status != "done"] if plan else [objective]
        evidence = "\n".join(self.evidence) or "(no actions executed)"
        if failure:
            evidence += f"\nTASK ENDED UNSUCCESSFULLY: {failure}"
        try:
            rep = await self.planner.report(objective, plan, evidence, task_id=self.task_id)
            # The plan state is authoritative for completed/incomplete lists; the model only writes prose.
            summary = rep.summary
        except AuraError:
            summary = (
                f"Task {'failed: ' + failure if failure else 'completed'}. "
                f"Completed {len(done)} of {len(done) + len(not_done)} subtasks."
            )
        return summary, done, not_done

    async def _remember(self, objective: str, result: TaskResult) -> None:
        try:
            rows = [s for s in await self.repo.steps(self.task_id) if s.kind == "action"]
            steps = [
                {
                    "tool": s.tool,
                    "args": s.args,
                    "status": s.status,
                    "verification": (s.verification or {}).get("status"),
                }
                for s in rows
            ]
            errors = [str((s.error or {}).get("message", ""))[:300] for s in rows if s.error]
            await self.memory.on_task_end(self.task_id, objective, result.success, result.summary, steps, errors)
        except Exception:
            log.warning("episodic_memory_failed", task_id=self.task_id, exc_info=True)
