"""Regressions for bugs found by running delegation / parallel / interrupt-resume with a real LLM.

Each test drives the real runtime (repository, executor, policy, manager) with the deterministic
ScriptedLLM and fails on the code as it was before the corresponding fix.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

import pytest
from pydantic import BaseModel

from app.core.errors import NoProviderAvailable
from app.llm.base import Message
from app.schemas.agent import PlanDraft, TaskOptions, TaskStatus
from app.security.permissions import Permission
from app.tools.base import Tool, ToolContext, ToolOutput, ToolSpec
from tests.fakes import PASS, REPORT, ScriptedLLM, act, decide, plan
from tests.runtime_harness import build_harness

NONE = TaskOptions(environment="none")
DELEGATE = TaskOptions(environment="none", delegate=True, max_steps=20)
PARALLEL = TaskOptions(environment="none", delegate=True, parallel=True, max_steps=20)


# ---- filesystem-category tools (specialist roles only get real categories) ---------------------
class FileIn(BaseModel):
    path: str
    content: str = ""


class FsWrite(Tool):
    """Overwrite a file. Sleeps briefly and records its run interval to prove concurrency."""

    spec = ToolSpec(
        name="fs_write",
        description="Write a file",
        permissions=frozenset({Permission.WRITE}),
        category="filesystem",
        idempotent=True,
    )
    Input = FileIn

    def __init__(self, delay: float = 0.0) -> None:
        self.delay = delay
        self.intervals: dict[str, tuple[float, float]] = {}

    async def run(self, args: FileIn, ctx: ToolContext) -> ToolOutput:
        start = time.monotonic()
        if self.delay:
            await asyncio.sleep(self.delay)
        ctx.path_guard.resolve(args.path).write_text(args.content)
        self.intervals[args.path] = (start, time.monotonic())
        return ToolOutput(summary=f"wrote {args.path}: {args.content!r}")


class FsAppend(Tool):
    """Non-idempotent: running it twice duplicates content."""

    spec = ToolSpec(
        name="fs_append",
        description="Append to a file",
        permissions=frozenset({Permission.WRITE}),
        category="filesystem",
    )
    Input = FileIn

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def run(self, args: FileIn, ctx: ToolContext) -> ToolOutput:
        self.calls.append(args.path)
        p = ctx.path_guard.resolve(args.path)
        p.write_text((p.read_text() if p.exists() else "") + args.content)
        return ToolOutput(summary=f"appended to {args.path}")


class FsRead(Tool):
    spec = ToolSpec(
        name="fs_read",
        description="Read a file",
        permissions=frozenset({Permission.READ}),
        category="filesystem",
        idempotent=True,
    )
    Input = FileIn

    async def run(self, args: FileIn, ctx: ToolContext) -> ToolOutput:
        p = ctx.path_guard.resolve(args.path)
        return ToolOutput(summary=f"{args.path}: {p.read_text()!r}" if p.exists() else f"{args.path} missing")


# ---- helpers ----------------------------------------------------------------------------------
async def wait_for(pred, timeout: float = 10.0) -> None:
    async def _w() -> None:
        while not await pred():
            await asyncio.sleep(0.02)

    await asyncio.wait_for(_w(), timeout)


async def wait_terminal(h, task_id: str, timeout: float = 10.0):
    async def done() -> bool:
        return (await h.repo.get(task_id)).status in ("completed", "failed", "cancelled")

    await wait_for(done, timeout)
    return await h.repo.get(task_id)


def user_text(msgs: list[Message]) -> str:
    return next(m.content for m in msgs if m.role == "user")


def objective_line(msgs: list[Message]) -> str:
    """First line of the OBJECTIVE in an action/planning prompt (a child's line is its subtask title)."""
    text = user_text(msgs)
    m = re.search(r"OBJECTIVE:\s*\n?(.+)", text)
    return m.group(1).strip() if m else ""


def delegated_plan(*subtasks: dict[str, Any]) -> dict[str, Any]:
    return {"summary": "delegated plan", "subtasks": list(subtasks)}


def child_plan(msgs: list[Message]) -> dict[str, Any]:
    return plan(objective_line(msgs).split(".")[0])


def file_from(text: str) -> str:
    m = re.search(r"\b([a-z]+\.txt)\b", text)
    assert m, text
    return m.group(1)


def child_actor(msgs: list[Message]) -> dict[str, Any]:
    """Child action policy: write the file named in its subtask title once, then declare it done."""
    text = user_text(msgs)
    if "No actions taken for this subtask yet." in text:
        name = file_from(objective_line(msgs))
        return act("fs_write", path=name, content=f"content of {name}")
    return decide("subtask_done")


# ---- 1. delegation never reached the model's plan ---------------------------------------------
async def test_planning_prompt_asks_for_roles_when_delegating(db, settings):
    llm = ScriptedLLM({"PlanDraft": [plan("only")]}, default={"FinalReport": REPORT})
    h = build_harness(db, settings, [FsWrite()], llm)
    tid = await h.manager.submit("make two files", DELEGATE)
    await wait_for(lambda: _has_call(llm, "PlanDraft"))
    await h.manager.cancel(tid)
    prompt = user_text(next(c[2] for c in llm.calls if c[1] == "PlanDraft"))
    assert "DELEGATION IS ENABLED" in prompt
    assert "assigned_agent" in prompt
    for role in ("coding", "data_analysis", "reporting", "verification"):
        assert f"- {role}:" in prompt
    # browser-only roles are not offered when there is no browser
    assert "- research:" not in prompt and "- browser:" not in prompt


async def _has_call(llm: ScriptedLLM, name: str) -> bool:
    return any(c[1] == name for c in llm.calls)


async def test_planning_prompt_has_no_delegation_text_without_delegate(db, settings):
    llm = ScriptedLLM({"PlanDraft": [plan("only")]}, default={"FinalReport": REPORT})
    h = build_harness(db, settings, [FsWrite()], llm)
    tid = await h.manager.submit("make a file", NONE)
    await wait_for(lambda: _has_call(llm, "PlanDraft"))
    await h.manager.cancel(tid)
    assert "DELEGATION" not in user_text(next(c[2] for c in llm.calls if c[1] == "PlanDraft"))


async def test_unknown_role_falls_back_to_coordinator(db, settings, workspace):
    """A role name the model invents must not create a child task with every tool (tools_for_role fallback)."""
    llm = ScriptedLLM(
        {
            "PlanDraft": [delegated_plan({"id": "s1", "title": "write a.txt", "assigned_agent": "wizard"})],
            "NextAction": [act("fs_write", path="a.txt", content="x"), decide("subtask_done")],
            "VerificationVerdict": [PASS, PASS],
            "FinalReport": [REPORT],
        }
    )
    h = build_harness(db, settings, [FsWrite()], llm)
    tid = await h.manager.submit("write a.txt", DELEGATE)
    t = await wait_terminal(h, tid)
    assert t.status == "completed", t.error
    assert t.plan["subtasks"][0]["assigned_agent"] is None
    children, _ = await h.repo.list(parent_id=tid)
    assert children == []


# ---- 2. Gemini rejected the plan schema (maxItems) --------------------------------------------
def test_plan_schema_has_no_array_size_constraints_but_still_validates():
    schema = json.dumps(PlanDraft.model_json_schema())
    assert "maxItems" not in schema and "minItems" not in schema
    with pytest.raises(ValueError):
        PlanDraft.model_validate({"summary": "x", "subtasks": []})
    with pytest.raises(ValueError):
        PlanDraft.model_validate({"summary": "x", "subtasks": [{"id": f"s{i}", "title": "t"} for i in range(21)]})


# ---- 3. delegation end to end -----------------------------------------------------------------
async def test_delegation_children_have_roles_and_parent_verifies_from_child_evidence(db, settings, workspace):
    def verifier(msgs: list[Message]) -> dict[str, Any]:
        return PASS

    llm = ScriptedLLM(
        {
            "PlanDraft": [
                delegated_plan(
                    {"id": "s1", "title": "write a.txt", "assigned_agent": "coding", "postconditions": ["a.txt"]},
                    {
                        "id": "s2",
                        "title": "write b.txt",
                        "assigned_agent": "reporting",
                        "depends_on": ["s1"],
                        "postconditions": ["b.txt"],
                    },
                ),
                child_plan,
                child_plan,
            ],
        },
        default={"NextAction": child_actor, "VerificationVerdict": verifier, "FinalReport": REPORT},
    )
    h = build_harness(db, settings, [FsWrite(), FsRead()], llm)
    tid = await h.manager.submit("write a.txt then b.txt", DELEGATE)
    t = await wait_terminal(h, tid)
    assert t.status == "completed", t.error
    assert (workspace / "a.txt").read_text() == "content of a.txt"
    assert (workspace / "b.txt").read_text() == "content of b.txt"

    children, _ = await h.repo.list(parent_id=tid)
    by_sub = {c.options["parent_subtask_id"]: c for c in children}
    assert set(by_sub) == {"s1", "s2"}
    assert by_sub["s1"].agent_role == "coding" and by_sub["s2"].agent_role == "reporting"
    assert all(c.status == "completed" for c in children)
    # children only get their role's tools
    assert "fs_write" in by_sub["s2"].options["allowed_tools"]

    steps = await h.repo.steps(tid)
    delegates = [s for s in steps if s.kind == "delegate"]
    assert [s.status for s in delegates] == ["succeeded", "succeeded"]  # were left "running" forever
    assert {s.output["child_task_id"] for s in delegates} == {c.id for c in children}
    # the parent did no tool work itself
    assert not [s for s in steps if s.kind == "action"]

    # The coordinator's final verification saw the children's actual tool results, not only their prose.
    parent_verify_prompts = [
        user_text(c[2])
        for c in llm.calls
        if c[1] == "VerificationVerdict"
        and "The objective is fully achieved" in user_text(c[2])
        and "Part of the larger objective" not in user_text(c[2])
    ]
    assert parent_verify_prompts
    assert "wrote a.txt" in parent_verify_prompts[-1] and "wrote b.txt" in parent_verify_prompts[-1]


async def test_delegated_failure_is_reported_honestly(db, settings):
    llm = ScriptedLLM(
        {
            "PlanDraft": [delegated_plan({"id": "s1", "title": "write a.txt", "assigned_agent": "coding"}), child_plan],
            "NextAction": [decide("give_up", "cannot")],
        },
        default={"FinalReport": REPORT},
    )
    settings.max_replans = 0
    h = build_harness(db, settings, [FsWrite()], llm)
    tid = await h.manager.submit("write a.txt", DELEGATE)
    t = await wait_terminal(h, tid)
    assert t.status == "failed"
    assert t.result["success"] is False
    d = next(s for s in await h.repo.steps(tid) if s.kind == "delegate")
    assert d.status == "failed" and d.error["code"] == "delegated_subtask_failed"


async def test_specialist_subtask_after_coordinator_subtask_is_still_delegated(db, settings, workspace):
    """Before: delegation ran once up front, so a specialist subtask depending on the coordinator's own
    subtask was silently done by the coordinator with all tools."""

    def actor(msgs: list[Message]) -> dict[str, Any]:
        text = user_text(msgs)
        if "Part of the larger objective" in text:
            return child_actor(msgs)
        if "No actions taken for this subtask yet." in text:
            return act("fs_write", path="a.txt", content="main")
        return decide("subtask_done")

    llm = ScriptedLLM(
        {
            "PlanDraft": [
                delegated_plan(
                    {"id": "s1", "title": "write a.txt", "assigned_agent": "main"},
                    {"id": "s2", "title": "write b.txt", "assigned_agent": "coding", "depends_on": ["s1"]},
                ),
                child_plan,
            ],
        },
        default={"NextAction": actor, "VerificationVerdict": PASS, "FinalReport": REPORT},
    )
    h = build_harness(db, settings, [FsWrite()], llm)
    tid = await h.manager.submit("a then b", DELEGATE)
    t = await wait_terminal(h, tid)
    assert t.status == "completed", t.error
    children, _ = await h.repo.list(parent_id=tid)
    assert [(c.options["parent_subtask_id"], c.agent_role) for c in children] == [("s2", "coding")]
    parent_actions = [s for s in await h.repo.steps(tid) if s.kind == "action"]
    assert [s.args["path"] for s in parent_actions] == ["a.txt"]


# ---- 4. parallel ------------------------------------------------------------------------------
async def test_parallel_children_really_overlap(db, settings, workspace):
    llm = ScriptedLLM(
        {
            "PlanDraft": [
                delegated_plan(
                    {"id": "s1", "title": "write a.txt", "assigned_agent": "coding"},
                    {"id": "s2", "title": "write b.txt", "assigned_agent": "coding"},
                ),
                child_plan,
                child_plan,
            ],
        },
        default={"NextAction": child_actor, "VerificationVerdict": PASS, "FinalReport": REPORT},
    )
    writer = FsWrite(delay=0.3)
    h = build_harness(db, settings, [writer], llm)
    tid = await h.manager.submit("write a.txt and b.txt", PARALLEL)
    t = await wait_terminal(h, tid)
    assert t.status == "completed", t.error
    (a0, a1), (b0, b1) = writer.intervals["a.txt"], writer.intervals["b.txt"]
    assert a0 < b1 and b0 < a1, "the two delegated writes did not run concurrently"
    children, _ = await h.repo.list(parent_id=tid)
    assert len(children) == 2 and all(c.status == "completed" for c in children)


# ---- 5. resume after a restart ----------------------------------------------------------------
async def _interrupted_task_with_unknown_append(h) -> str:
    """A task whose s1 had a succeeded write (checkpointed), then an append that was in flight when the
    process stopped gracefully (the step stays 'running', the task becomes 'interrupted')."""
    row = await h.repo.create("write a.txt then append to log.txt", NONE.model_dump(mode="json"))
    tid = row.id
    p = plan("write a.txt", "append to log.txt")
    p["subtasks"][0]["status"] = "done"
    p["subtasks"][1]["status"] = "in_progress"
    p["version"] = 1
    await h.repo.update(tid, plan=p)
    await h.repo.set_status(tid, TaskStatus.RUNNING)
    await h.repo.add_step(
        tid,
        kind="action",
        status="succeeded",
        tool="fs_write",
        args={"path": "a.txt", "content": "A"},
        subtask_id="s1",
        output={"summary": "wrote a.txt"},
    )
    steps = await h.repo.steps(tid)
    await h.repo.save_checkpoint(tid, len(steps), {"plan": p, "working_memory": None, "evidence": []})
    await h.repo.add_step(
        tid,
        kind="action",
        status="running",
        tool="fs_append",
        args={"path": "log.txt", "content": "entry\n"},
        subtask_id="s2",
    )
    await h.repo.set_status(tid, TaskStatus.INTERRUPTED)  # what TaskManager.shutdown() leaves behind
    return tid


async def test_recovery_marks_in_flight_step_of_gracefully_interrupted_task(db, settings):
    llm = ScriptedLLM()
    h = build_harness(db, settings, [FsAppend()], llm)
    tid = await _interrupted_task_with_unknown_append(h)
    await h.manager.recover_on_startup()
    step = next(s for s in await h.repo.steps(tid) if s.tool == "fs_append")
    assert step.status == "failed"  # was left "running" forever
    assert step.error["code"] == "interrupted"


async def test_resume_shows_history_and_refuses_blind_replay_of_unknown_step(db, settings, workspace):
    (workspace / "a.txt").write_text("A")
    (workspace / "log.txt").write_text("entry\n")  # the in-flight append actually happened
    prompts: list[str] = []

    def actor(msgs: list[Message]) -> dict[str, Any]:
        text = user_text(msgs)
        prompts.append(text)
        n = len(prompts)
        if n == 1:
            return act("fs_append", path="log.txt", content="entry\n")  # blind replay
        if n == 2:
            return act("fs_read", path="log.txt")
        return decide("subtask_done")

    append = FsAppend()
    llm = ScriptedLLM(default={"NextAction": actor, "VerificationVerdict": PASS, "FinalReport": REPORT})
    h = build_harness(db, settings, [FsWrite(), append, FsRead()], llm)
    tid = await _interrupted_task_with_unknown_append(h)
    await h.manager.recover_on_startup()
    await h.manager.resume(tid)
    t = await wait_terminal(h, tid)
    assert t.status == "completed", t.error

    # The planner was told what already happened in the current subtask, including the unknown step.
    assert "No actions taken for this subtask yet." not in prompts[0]
    assert "OUTCOME UNKNOWN" in prompts[0] and "fs_append" in prompts[0]
    # The blind replay was refused; the append never ran again, so the log is not duplicated.
    assert append.calls == []
    assert (workspace / "log.txt").read_text() == "entry\n"
    assert "REFUSED" in prompts[1]
    notes = [s.rationale for s in await h.repo.steps(tid) if s.kind == "note"]
    assert any("Refused to replay fs_append" in (n or "") for n in notes)
    assert not any(c[1] == "PlanDraft" for c in llm.calls)


async def test_replay_allowed_after_state_was_checked(db, settings, workspace):
    """If the check shows the in-flight append did NOT happen, the agent may redo it."""
    (workspace / "a.txt").write_text("A")
    seq = iter(
        [
            act("fs_read", path="log.txt"),
            act("fs_append", path="log.txt", content="entry\n"),
            decide("subtask_done"),
        ]
    )
    append = FsAppend()
    llm = ScriptedLLM(default={"NextAction": lambda _m: next(seq), "VerificationVerdict": PASS, "FinalReport": REPORT})
    h = build_harness(db, settings, [FsWrite(), append, FsRead()], llm)
    tid = await _interrupted_task_with_unknown_append(h)
    await h.manager.recover_on_startup()
    await h.manager.resume(tid)
    t = await wait_terminal(h, tid)
    assert t.status == "completed", t.error
    assert append.calls == ["log.txt"]
    assert (workspace / "log.txt").read_text() == "entry\n"


async def test_resume_without_checkpoint_does_not_replan_or_redo(db, settings, workspace):
    """Crash after the plan and first action but before the first checkpoint: the plan exists, so the task
    is resumed (before: treated as a fresh start, losing the 'outcome unknown' safeguards)."""
    row = await (build_harness(db, settings, [], ScriptedLLM())).repo.create(
        "append once", NONE.model_dump(mode="json")
    )
    append = FsAppend()
    prompts: list[str] = []

    def actor(msgs: list[Message]) -> dict[str, Any]:
        prompts.append(user_text(msgs))
        return act("fs_append", path="log.txt", content="x") if len(prompts) == 1 else decide("subtask_done")

    llm = ScriptedLLM(default={"NextAction": actor, "VerificationVerdict": PASS, "FinalReport": REPORT})
    h = build_harness(db, settings, [append, FsRead()], llm)
    p = plan("append once")
    await h.repo.update(row.id, plan=p)
    await h.repo.set_status(row.id, TaskStatus.RUNNING)
    await h.repo.add_step(
        row.id,
        kind="action",
        status="running",
        tool="fs_append",
        args={"path": "log.txt", "content": "x"},
        subtask_id="s1",
    )
    await h.manager.recover_on_startup()  # task was running -> interrupted, step -> unknown
    await h.manager.resume(row.id)
    t = await wait_terminal(h, row.id)
    assert t.status == "completed", t.error
    assert not any(c[1] == "PlanDraft" for c in llm.calls)
    assert "OUTCOME UNKNOWN" in prompts[0]
    assert append.calls == []  # refused blind replay


# ---- 6. delegation + restart ------------------------------------------------------------------
async def test_resumed_parent_resumes_interrupted_child_instead_of_redoing_work(db, settings, workspace):
    child_started = asyncio.Event()
    release = asyncio.Event()  # never set: the child's second decision blocks until shutdown

    def slow_child_actor(msgs: list[Message]) -> dict[str, Any]:
        return act("fs_write", path="a.txt", content="content of a.txt")

    class BlockingLLM(ScriptedLLM):
        async def generate_structured(self, purpose, messages, output_model, *, task_id=None):  # type: ignore[override]
            if output_model.__name__ == "NextAction" and "No actions taken" not in user_text(messages):
                child_started.set()
                await release.wait()
            return await super().generate_structured(purpose, messages, output_model, task_id=task_id)

    llm1 = BlockingLLM(
        {
            "PlanDraft": [
                delegated_plan({"id": "s1", "title": "write a.txt", "assigned_agent": "coding"}),
                child_plan,
            ]
        },
        default={"NextAction": slow_child_actor},
    )
    writer = FsWrite()
    h1 = build_harness(db, settings, [writer], llm1)
    tid = await h1.manager.submit("write a.txt", DELEGATE)
    await asyncio.wait_for(child_started.wait(), 5)
    await h1.manager.shutdown()
    children, _ = await h1.repo.list(parent_id=tid)
    assert len(children) == 1
    child_id = children[0].id
    assert (await h1.repo.get(tid)).status == "interrupted"
    assert (await h1.repo.get(child_id)).status == "interrupted"
    assert list(writer.intervals) == ["a.txt"]

    # restart
    llm2 = ScriptedLLM(
        default={"NextAction": decide("subtask_done"), "VerificationVerdict": PASS, "FinalReport": REPORT}
    )
    writer2 = FsWrite()
    h2 = build_harness(db, settings, [writer2], llm2)
    await h2.manager.recover_on_startup()
    await h2.manager.resume(tid)
    t = await wait_terminal(h2, tid)
    assert t.status == "completed", t.error
    children, _ = await h2.repo.list(parent_id=tid)
    assert [c.id for c in children] == [child_id], "a second child was created for the same subtask"
    assert (await h2.repo.get(child_id)).status == "completed"
    assert writer2.intervals == {}  # the child's finished write was not redone
    assert not any(c[1] == "PlanDraft" for c in llm2.calls)  # neither parent nor child re-planned
    # the parent did not take over the subtask itself
    assert not [s for s in await h2.repo.steps(tid) if s.kind == "action"]


async def test_resumed_parent_reuses_result_of_finished_child(db, settings, workspace):
    """Child finished but the parent died before recording it: reuse the child's result."""
    h = build_harness(db, settings, [FsWrite()], ScriptedLLM())
    parent = await h.repo.create("write a.txt", DELEGATE.model_dump(mode="json"))
    p = delegated_plan({"id": "s1", "title": "write a.txt", "assigned_agent": "coding"})
    p["subtasks"][0]["status"] = "in_progress"
    await h.repo.update(parent.id, plan=p)
    await h.repo.set_status(parent.id, TaskStatus.RUNNING)
    child = await h.repo.create(
        "write a.txt",
        TaskOptions(environment="none", parent_subtask_id="s1").model_dump(mode="json"),
        parent_id=parent.id,
        agent_role="coding",
    )
    await h.repo.set_status(child.id, TaskStatus.RUNNING)
    await h.repo.set_status(
        child.id,
        TaskStatus.COMPLETED,
        result={
            "success": True,
            "summary": "wrote a.txt",
            "completed": ["write a.txt"],
            "incomplete": [],
            "verification": {"passed": True, "reason": "ok"},
        },
    )
    await h.repo.set_status(parent.id, TaskStatus.INTERRUPTED)

    llm = ScriptedLLM(default={"VerificationVerdict": PASS, "FinalReport": REPORT})
    h2 = build_harness(db, settings, [FsWrite()], llm)
    await h2.manager.resume(parent.id)
    t = await wait_terminal(h2, parent.id)
    assert t.status == "completed", t.error
    children, _ = await h2.repo.list(parent_id=parent.id)
    assert len(children) == 1
    assert not any(c[1] in ("PlanDraft", "NextAction") for c in llm.calls)


# ---- 7. pause / cancel propagate to children ---------------------------------------------------
async def test_pausing_coordinator_pauses_running_child(db, settings, workspace):
    first = asyncio.Event()

    def ticking(msgs: list[Message]) -> dict[str, Any]:
        first.set()
        return act("fs_read", path="x.txt")

    llm = ScriptedLLM(
        {
            "PlanDraft": [
                delegated_plan({"id": "s1", "title": "loop on x.txt", "assigned_agent": "coding", "max_steps": 100}),
                child_plan,
            ]
        },
        default={"NextAction": ticking, "FinalReport": REPORT},
    )
    h = build_harness(db, settings, [FsRead()], llm)
    tid = await h.manager.submit("loop", TaskOptions(environment="none", delegate=True, max_steps=200))
    await asyncio.wait_for(first.wait(), 5)
    child_id = (await h.repo.list(parent_id=tid))[0][0].id
    await h.manager.pause(tid)
    assert (await h.repo.get(tid)).status == "paused"
    assert (await h.repo.get(child_id)).status == "paused"
    n1 = (await h.repo.get(child_id)).step_count
    await asyncio.sleep(0.3)
    assert (await h.repo.get(child_id)).step_count - n1 <= 1  # child really stopped working
    await h.manager.resume(tid)
    assert (await h.repo.get(tid)).status == "running"
    assert (await h.repo.get(child_id)).status == "running"
    await h.manager.cancel(tid)
    assert (await h.repo.get(tid)).status == "cancelled"
    assert (await h.repo.get(child_id)).status == "cancelled"
    delegate = next(s for s in await h.repo.steps(tid) if s.kind == "delegate")
    assert delegate.status == "failed" and delegate.error["code"] == "delegation_stopped"  # was "running" forever


# ---- 8. free-tier quota: wait out rate limits instead of failing the task ----------------------
async def test_rate_limited_everywhere_waits_and_retries(db, settings, workspace, monkeypatch):
    from app.agent.runtime.loop import TaskRunner

    monkeypatch.setattr(TaskRunner, "quota_backoff_s", (0.01, 0.01))
    exhausted = NoProviderAvailable(
        "All LLM candidates failed",
        details={"attempts": [{"provider": "gemini", "model": "m", "error_code": "llm_rate_limited"}]},
    )
    llm = ScriptedLLM(
        {
            "PlanDraft": [exhausted, plan("write")],
            "NextAction": [exhausted, act("fs_write", path="a.txt", content="x"), decide("subtask_done")],
            "VerificationVerdict": [exhausted, PASS, PASS],
            "FinalReport": [REPORT],
        }
    )
    h = build_harness(db, settings, [FsWrite()], llm)
    tid = await h.manager.submit("write a.txt", NONE)
    t = await wait_terminal(h, tid)
    assert t.status == "completed", t.error
    notes = [s.rationale for s in await h.repo.steps(tid) if s.kind == "note"]
    assert sum("rate-limited" in (n or "") for n in notes) == 3


async def test_rate_limit_backoff_is_bounded(db, settings, monkeypatch):
    from app.agent.runtime.loop import TaskRunner

    monkeypatch.setattr(TaskRunner, "quota_backoff_s", (0.01, 0.01))
    exhausted = NoProviderAvailable("x", details={"attempts": [{"error_code": "llm_rate_limited"}]})
    llm = ScriptedLLM({"PlanDraft": [exhausted] * 3, "FinalReport": [REPORT]})
    h = build_harness(db, settings, [FsWrite()], llm)
    tid = await h.manager.submit("x", NONE)
    t = await wait_terminal(h, tid)
    assert t.status == "failed" and "planning failed" in t.error["message"]
    assert sum(1 for c in llm.calls if c[1] == "PlanDraft") == 3


async def test_non_transient_provider_failure_is_not_retried(db, settings, monkeypatch):
    from app.agent.runtime.loop import TaskRunner

    monkeypatch.setattr(TaskRunner, "quota_backoff_s", (0.01, 0.01))
    bad = NoProviderAvailable("x", details={"attempts": [{"error_code": "llm_error"}]})
    llm = ScriptedLLM({"PlanDraft": [bad, plan("never")], "FinalReport": [REPORT]})
    h = build_harness(db, settings, [FsWrite()], llm)
    tid = await h.manager.submit("x", NONE)
    t = await wait_terminal(h, tid)
    assert t.status == "failed"
    assert sum(1 for c in llm.calls if c[1] == "PlanDraft") == 1


# ---- 9. approval + pause/cancel: no stale step or approval state --------------------------------
async def test_pause_resume_while_waiting_approval_then_cancel(db, settings):
    from tests.fakes import SensitiveTool

    tool = SensitiveTool()
    llm = ScriptedLLM({"PlanDraft": [plan("send")], "NextAction": [act("send_message", text="hi")]})
    h = build_harness(db, settings, [tool], llm, approval_timeout=30)
    tid = await h.manager.submit("send hi", NONE)

    async def waiting() -> bool:
        return (await h.repo.get(tid)).status == "waiting_approval"

    await wait_for(waiting)
    await h.manager.pause(tid)
    assert (await h.repo.get(tid)).status == "paused"
    await h.manager.resume(tid)
    # still blocked on the human: resuming must not claim it is running (was "running")
    assert (await h.repo.get(tid)).status == "waiting_approval"
    await h.manager.cancel(tid)
    assert (await h.repo.get(tid)).status == "cancelled"
    assert tool.sent == []
    step = next(s for s in await h.repo.steps(tid) if s.kind == "action")
    assert step.status == "failed"  # was left "awaiting_approval" forever
    assert step.error["code"] == "stopped_before_run"
    assert [a.status for a in await h.approvals.list()] != ["pending"]


async def test_shutdown_mid_tool_marks_outcome_unknown_and_resume_refuses_replay(db, settings, workspace):
    started = asyncio.Event()

    class SlowAppend(FsAppend):
        async def run(self, args: FileIn, ctx: ToolContext) -> ToolOutput:
            self.calls.append(args.path)
            started.set()
            await asyncio.sleep(30)
            return await super().run(args, ctx)

    slow = SlowAppend()
    llm = ScriptedLLM({"PlanDraft": [plan("append")], "NextAction": [act("fs_append", path="log.txt", content="x")]})
    h = build_harness(db, settings, [slow, FsRead()], llm)
    tid = await h.manager.submit("append x", NONE)
    await asyncio.wait_for(started.wait(), 5)
    await h.manager.shutdown()
    step = next(s for s in await h.repo.steps(tid) if s.kind == "action")
    assert step.status == "failed" and step.error["code"] == "interrupted"

    append = FsAppend()
    seq = iter([act("fs_append", path="log.txt", content="x"), act("fs_read", path="log.txt"), decide("subtask_done")])
    llm2 = ScriptedLLM(default={"NextAction": lambda _m: next(seq), "VerificationVerdict": PASS, "FinalReport": REPORT})
    h2 = build_harness(db, settings, [append, FsRead()], llm2)
    await h2.manager.recover_on_startup()
    await h2.manager.resume(tid)
    t = await wait_terminal(h2, tid)
    assert t.status == "completed", t.error
    assert append.calls == []
