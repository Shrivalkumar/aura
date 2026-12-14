"""Wires a real runtime (repo, executor, policy, approvals, manager) with scripted LLM for tests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.agent.planner.planner import Planner
from app.agent.runtime.executor import ActionExecutor
from app.agent.runtime.loop import TaskRunner
from app.agent.runtime.manager import TaskManager
from app.agent.state.repository import TaskRepository
from app.core.events import EventBus
from app.database.session import Database
from app.security.approvals import ApprovalService
from app.security.audit import AuditLog
from app.security.killswitch import KillSwitch
from app.security.permissions import parse_levels
from app.security.policy import PolicyEngine
from app.security.sandbox import PathGuard
from app.tools.base import Tool
from app.tools.registry import ToolRegistry
from tests.fakes import FakeMemory, FakeObserver, ScriptedLLM


@dataclass
class Harness:
    db: Database
    bus: EventBus
    repo: TaskRepository
    registry: ToolRegistry
    executor: ActionExecutor
    approvals: ApprovalService
    audit: AuditLog
    killswitch: KillSwitch
    llm: ScriptedLLM
    memory: FakeMemory
    manager: TaskManager
    settings: Any


def build_harness(
    db: Database,
    settings: Any,
    tools: list[Tool],
    llm: ScriptedLLM,
    observer: FakeObserver | None = None,
    approval_timeout: float = 5.0,
) -> Harness:
    bus = EventBus()
    repo = TaskRepository(db, bus)
    registry = ToolRegistry()
    registry.register_many(tools)
    ks = KillSwitch()
    audit = AuditLog(db)
    approvals = ApprovalService(db, bus, audit, timeout_s=approval_timeout)
    policy = PolicyEngine(parse_levels(settings.auto_approve_levels), ks)
    guard = PathGuard(settings.workspace_dirs)
    executor = ActionExecutor(
        registry=registry,
        policy=policy,
        approvals=approvals,
        audit=audit,
        killswitch=ks,
        path_guard=guard,
        db=db,
        settings=settings,
    )
    memory = FakeMemory()
    obs = observer or FakeObserver()

    def runner_factory(*, task_id: str, gate: Any, role: str, child_runner: Any) -> TaskRunner:
        return TaskRunner(
            task_id=task_id,
            repo=repo,
            planner=Planner(llm, role),
            executor=executor,
            registry=registry,
            memory=memory,
            observer=obs,
            settings=settings,
            gate=gate,
            child_runner=child_runner,
        )

    manager = TaskManager(
        repo=repo,
        runner_factory=runner_factory,
        planner_factory=lambda r: Planner(llm, r),
        killswitch=ks,
        settings=settings,
        registry=registry,
    )
    return Harness(db, bus, repo, registry, executor, approvals, audit, ks, llm, memory, manager, settings)
