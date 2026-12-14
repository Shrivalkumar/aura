"""TaskManager: owns running tasks (asyncio), lifecycle controls and crash recovery."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from app.agent.delegation.roles import ROLES, tools_for_role
from app.agent.planner.planner import Planner
from app.agent.runtime.loop import PauseGate, TaskRunner
from app.agent.state.repository import TaskRepository
from app.core.errors import ConflictError, EmergencyStopActive
from app.observability.logging import get_logger
from app.observability.tracing import span
from app.schemas.agent import TERMINAL_STATUSES, Subtask, TaskOptions, TaskResult, TaskStatus

if TYPE_CHECKING:
    from app.computer.base import ComputerManagerProtocol

log = get_logger(__name__)


class TaskManager:
    def __init__(
        self,
        *,
        repo: TaskRepository,
        runner_factory: Callable[..., TaskRunner],
        planner_factory: Callable[[str], Planner],
        killswitch: Any,
        settings: Any,
        registry: Any,
        computer: ComputerManagerProtocol | None = None,
        max_concurrent: int = 4,
    ) -> None:
        self.repo = repo
        self._registry = registry
        self._shutting_down = False
        self.runner_factory = runner_factory
        self.planner_factory = planner_factory
        self.killswitch = killswitch
        self.settings = settings
        self.computer = computer
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._gates: dict[str, PauseGate] = {}
        self._runners: dict[str, TaskRunner] = {}
        self._sem = asyncio.Semaphore(max_concurrent)

    @property
    def running_count(self) -> int:
        return sum(1 for t in self._tasks.values() if not t.done())

    def is_running(self, task_id: str) -> bool:
        t = self._tasks.get(task_id)
        return t is not None and not t.done()

    async def submit(self, objective: str, options: TaskOptions) -> str:
        if self.killswitch.engaged:
            raise EmergencyStopActive("emergency stop is active; release it before starting tasks")
        row = await self.repo.create(objective, options.model_dump(mode="json"))
        self._start(row.id)
        return row.id

    def _start(self, task_id: str, role: str = "main", is_child: bool = False) -> None:
        gate = PauseGate()
        self._gates[task_id] = gate
        self._tasks[task_id] = asyncio.create_task(self._run(task_id, gate, role, is_child), name=f"task:{task_id}")

    async def _run(
        self, task_id: str, gate: PauseGate, role: str = "main", is_child: bool = False
    ) -> TaskResult | None:
        async with self._sem:
            # A child resumed on its own keeps its specialist role and never delegates further.
            runner = self.runner_factory(
                task_id=task_id, gate=gate, role=role, child_runner=None if is_child else self.run_child
            )
            self._runners[task_id] = runner
            try:
                return await self._traced_run(runner, task_id, role)
            except TimeoutError:
                await self._safe_fail(task_id, "task_timeout", f"task exceeded {self.settings.task_timeout_s:.0f}s")
            except asyncio.CancelledError:
                await self._safe_terminal(
                    task_id, TaskStatus.INTERRUPTED if self._shutting_down else TaskStatus.CANCELLED
                )
                raise
            except Exception as e:
                log.error("task_crashed", task_id=task_id, exc_info=True)
                await self._safe_fail(task_id, "internal_error", f"{type(e).__name__}: {e}"[:500])
            finally:
                self._runners.pop(task_id, None)
                if self.computer is not None:
                    try:
                        await self.computer.release(task_id)
                    except Exception:
                        log.warning("release_session_failed", task_id=task_id, exc_info=True)
        return None

    async def _traced_run(self, runner: TaskRunner, task_id: str, role: str) -> TaskResult:
        """Run a task under the wall-clock timeout, inside an ``aura.task.run`` span (no-op without OTel)."""
        with span("aura.task.run", {"aura.task_id": task_id, "aura.agent_role": role}) as sp:
            result = await asyncio.wait_for(runner.run(), timeout=self.settings.task_timeout_s)
            sp.set("aura.task.success", bool(getattr(result, "success", False)))
            return result

    async def run_child(self, parent_id: str, subtask: Subtask, role: str) -> TaskResult:
        """Run ``subtask`` of ``parent_id`` as a specialist child task and return its result.

        Idempotent per (parent, subtask): when the parent is resumed after a restart, an existing child is
        resumed from its own checkpoint (interrupted/paused), or its recorded result is reused (finished),
        so work a child already did is never started again from scratch.
        """
        existing = await self.repo.find_child(parent_id, subtask.id)
        if existing is not None:
            reused = await self._reuse_child(existing)
            if reused is not None:
                return reused
        parent = await self.repo.get(parent_id)
        popts = TaskOptions(**(parent.options or {}))
        spec = ROLES.get(role)
        env = spec.environment if spec else popts.environment
        if env == "browser" and popts.environment != "browser":
            env = "none"
        opts = TaskOptions(
            environment=env,
            max_steps=min(subtask.max_steps * 2, popts.max_steps or 60),  # type: ignore[arg-type]
            allowed_tools=tools_for_role(self._registry_for_roles(), role),
            parent_subtask_id=subtask.id,
        )
        objective = (
            f"{subtask.title}. {subtask.description}\n"
            f"Done when: {'; '.join(subtask.postconditions) or 'the subtask is achieved'}\n"
            f"(Part of the larger objective: {parent.objective})"
        )
        child = await self.repo.create(objective, opts.model_dump(mode="json"), parent_id=parent_id, agent_role=role)
        return await self._run_child_task(child.id, parent_id, role)

    async def _reuse_child(self, child: Any) -> TaskResult | None:
        """Result for an existing child, resuming it if needed; ``None`` means start a fresh child."""
        status = child.status
        if self.is_running(child.id):
            res = await self._tasks[child.id]
            return res if res is not None else self._stored_result(await self.repo.get(child.id))
        if status in (TaskStatus.INTERRUPTED.value, TaskStatus.PAUSED.value):
            await self.repo.set_status(child.id, TaskStatus.RUNNING)
            log.info("child_task_resumed", task_id=child.id, parent_id=child.parent_id)
            return await self._run_child_task(child.id, child.parent_id, child.agent_role or "main")
        if status in {s.value for s in TERMINAL_STATUSES}:
            if status == TaskStatus.FAILED.value and (child.error or {}).get("code") == "interrupted_before_start":
                return None  # it never did anything; start a new child
            return self._stored_result(child)
        return None

    @staticmethod
    def _stored_result(row: Any) -> TaskResult:
        if row.result:
            return TaskResult(**{k: v for k, v in row.result.items() if k in TaskResult.model_fields})
        return TaskResult(success=False, summary=f"child task ended {row.status} without a result")

    async def _run_child_task(self, child_id: str, parent_id: str, role: str) -> TaskResult:
        gate = PauseGate()
        parent_gate = self._gates.get(parent_id)
        if parent_gate is not None and parent_gate.paused:
            gate.pause()
        self._gates[child_id] = gate
        t = asyncio.create_task(self._run_unbounded(child_id, gate, role), name=f"task:{child_id}")
        self._tasks[child_id] = t
        res = await t
        if res is None:
            return self._stored_result(await self.repo.get(child_id))
        return res  # type: ignore[no-any-return]

    async def _run_unbounded(self, task_id: str, gate: PauseGate, role: str) -> TaskResult | None:
        """Children don't take a concurrency slot (the parent holds one) to avoid deadlock."""
        runner = self.runner_factory(task_id=task_id, gate=gate, role=role, child_runner=None)
        self._runners[task_id] = runner
        try:
            return await self._traced_run(runner, task_id, role)
        except TimeoutError:
            await self._safe_fail(task_id, "task_timeout", "child task timed out")
        except asyncio.CancelledError:
            await self._safe_terminal(task_id, TaskStatus.INTERRUPTED if self._shutting_down else TaskStatus.CANCELLED)
            raise
        except Exception as e:
            log.error("child_task_crashed", task_id=task_id, exc_info=True)
            await self._safe_fail(task_id, "internal_error", f"{type(e).__name__}: {e}"[:500])
        finally:
            self._runners.pop(task_id, None)
            if self.computer is not None:
                try:
                    await self.computer.release(task_id)
                except Exception:
                    log.warning("release_session_failed", task_id=task_id, exc_info=True)
        return None

    def _registry_for_roles(self) -> Any:
        return self._registry

    async def _safe_terminal(self, task_id: str, status: TaskStatus) -> None:
        try:
            row = await self.repo.get(task_id)
            if row.status not in {s.value for s in TERMINAL_STATUSES}:
                await self.repo.set_status(task_id, status)
        except Exception:
            log.error("set_terminal_status_failed", task_id=task_id, exc_info=True)

    async def _safe_fail(self, task_id: str, code: str, message: str) -> None:
        try:
            row = await self.repo.get(task_id)
            if row.status not in {s.value for s in TERMINAL_STATUSES}:
                await self.repo.set_status(
                    task_id,
                    TaskStatus.FAILED,
                    error={"code": code, "message": message, "details": {}},
                    result={
                        "success": False,
                        "summary": message,
                        "completed": [],
                        "incomplete": [row.objective],
                        "verification": None,
                    },
                )
        except Exception:
            log.error("set_failed_status_failed", task_id=task_id, exc_info=True)

    async def cancel(self, task_id: str) -> None:
        row = await self.repo.get(task_id)
        if row.status in {s.value for s in TERMINAL_STATUSES}:
            raise ConflictError(f"task already {row.status}")
        # Cancel children first
        children, _ = await self.repo.list(parent_id=task_id, limit=100)
        for c in children:
            if self.is_running(c.id):
                self._tasks[c.id].cancel()
        t = self._tasks.get(task_id)
        if t and not t.done():
            gate = self._gates.get(task_id)
            if gate:
                gate.resume()  # let it reach a cancellation point
            t.cancel()
            with contextlib.suppress(asyncio.CancelledError, TimeoutError, Exception):
                await asyncio.wait_for(asyncio.shield(t), timeout=10)
        await self._safe_terminal(task_id, TaskStatus.INTERRUPTED if self._shutting_down else TaskStatus.CANCELLED)

    async def pause(self, task_id: str) -> None:
        if not self.is_running(task_id):
            raise ConflictError("task is not running")
        await self._pause_one(task_id)
        # A coordinator waiting on delegated children is paused together with them.
        for cid in await self._running_children(task_id):
            await self._pause_one(cid)

    async def _pause_one(self, task_id: str) -> None:
        self._gates[task_id].pause()
        row = await self.repo.get(task_id)
        if row.status in (TaskStatus.RUNNING.value, TaskStatus.PLANNING.value, TaskStatus.WAITING_APPROVAL.value):
            await self.repo.set_status(task_id, TaskStatus.PAUSED)

    async def _running_children(self, task_id: str) -> list[str]:
        children, _ = await self.repo.list(parent_id=task_id, limit=100)
        return [c.id for c in children if self.is_running(c.id) and c.id in self._gates]

    async def resume(self, task_id: str, message: str | None = None) -> None:
        if self.killswitch.engaged:
            raise EmergencyStopActive("emergency stop is active")
        row = await self.repo.get(task_id)
        runner = self._runners.get(task_id)
        if message and runner is not None:
            runner.user_messages.append(message[:2000])
        if self.is_running(task_id):
            for tid in [task_id, *await self._running_children(task_id)]:
                if (await self.repo.get(tid)).status == TaskStatus.PAUSED.value:
                    await self.repo.set_status(tid, await self._active_status(tid))
                self._gates[tid].resume()
            return
        if row.status in (TaskStatus.INTERRUPTED.value, TaskStatus.PAUSED.value):
            await self.repo.set_status(task_id, TaskStatus.RUNNING)
            self._start(task_id, role=row.agent_role or "main", is_child=row.parent_id is not None)
            if message:
                # runner is created inside the task; queue message once it exists
                await asyncio.sleep(0)
                r = self._runners.get(task_id)
                if r is not None:
                    r.user_messages.append(message[:2000])
            return
        raise ConflictError(f"cannot resume a task in status {row.status}")

    async def _active_status(self, task_id: str) -> TaskStatus:
        """Status for a live task leaving PAUSED: still WAITING_APPROVAL if its in-flight action awaits a human."""
        steps = await self.repo.steps(task_id)
        last_action = next((s for s in reversed(steps) if s.kind == "action"), None)
        if last_action is not None and last_action.status == "awaiting_approval":
            return TaskStatus.WAITING_APPROVAL
        return TaskStatus.RUNNING

    async def emergency_stop(self) -> list[str]:
        cancelled = [tid for tid in list(self._tasks) if self.is_running(tid)]
        for tid in cancelled:
            self._tasks[tid].cancel()
        await asyncio.gather(*(self._tasks[t] for t in cancelled), return_exceptions=True)
        return cancelled

    async def recover_on_startup(self) -> list[str]:
        ids = await self.repo.mark_orphans_interrupted()
        if ids:
            log.warning("tasks_interrupted_by_restart", task_ids=ids)
        return ids

    async def shutdown(self) -> None:
        self._shutting_down = True
        running = [t for t in self._tasks.values() if not t.done()]
        for t in running:
            t.cancel()
        await asyncio.gather(*running, return_exceptions=True)
