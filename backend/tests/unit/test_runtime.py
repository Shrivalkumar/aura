from __future__ import annotations

import asyncio

import pytest

from app.agent.state.machine import can_transition, transition
from app.core.errors import InvalidModelOutput, InvalidStateTransition, ProviderUnavailable
from app.schemas.agent import Plan, PlanDraft, TaskOptions, TaskStatus
from tests.fakes import (
    FAIL,
    PASS,
    REPORT,
    EchoTool,
    FailingTool,
    ScriptedLLM,
    SensitiveTool,
    WriteNoteTool,
    act,
    decide,
    plan,
)
from tests.runtime_harness import build_harness

NONE = TaskOptions(environment="none")


async def wait_terminal(h, task_id, timeout=10.0):
    async def _w():
        while True:
            t = await h.repo.get(task_id)
            if t.status in ("completed", "failed", "cancelled"):
                return t
            await asyncio.sleep(0.02)

    return await asyncio.wait_for(_w(), timeout)


async def wait_status(h, task_id, status, timeout=10.0):
    async def _w():
        while (await h.repo.get(task_id)).status != status:
            await asyncio.sleep(0.02)

    await asyncio.wait_for(_w(), timeout)


def test_state_machine():
    assert can_transition(TaskStatus.RUNNING, TaskStatus.PAUSED)
    assert transition("paused", "running") == TaskStatus.RUNNING
    with pytest.raises(InvalidStateTransition):
        transition("completed", "running")
    with pytest.raises(InvalidStateTransition):
        transition("failed", "completed")


def test_plan_validation_and_graph():
    with pytest.raises(ValueError):
        PlanDraft.model_validate({"summary": "x", "subtasks": [{"id": "s1", "title": "a", "depends_on": ["s9"]}]})
    with pytest.raises(ValueError):
        PlanDraft.model_validate({"summary": "x", "subtasks": [{"id": "s1", "title": "a"}, {"id": "s1", "title": "b"}]})
    p = Plan.model_validate(
        {"summary": "x", "subtasks": [{"id": "s1", "title": "a"}, {"id": "s2", "title": "b", "depends_on": ["s1"]}]}
    )
    assert p.next_ready().id == "s1"
    p.subtasks[0].status = "done"
    assert p.next_ready().id == "s2"
    cyc = Plan.model_validate(
        {"summary": "x", "subtasks": [{"id": "s1", "title": "a"}, {"id": "s2", "title": "b", "depends_on": ["s1"]}]}
    )
    cyc.subtasks[0].depends_on = ["s2"]
    assert cyc.has_cycle()


async def test_happy_path_completes_with_verification(db, settings, workspace):
    llm = ScriptedLLM(
        {
            "PlanDraft": [plan("write note")],
            "NextAction": [act("write_note", name="hello.txt", content="hi"), decide("subtask_done"), decide("finish")],
            "VerificationVerdict": [PASS, PASS],
            "FinalReport": [REPORT],
        }
    )
    h = build_harness(db, settings, [EchoTool(), WriteNoteTool()], llm)
    tid = await h.manager.submit("write a note", NONE)
    t = await wait_terminal(h, tid)
    assert t.status == "completed", t.error
    assert (workspace / "hello.txt").read_text() == "hi"
    steps = await h.repo.steps(tid)
    kinds = [s.kind for s in steps]
    assert kinds[0] == "plan" and "action" in kinds and "verify" in kinds and kinds[-1] == "finish"
    action = next(s for s in steps if s.kind == "action")
    assert action.status == "succeeded" and action.verification["status"] == "passed"
    assert t.result["success"] is True and t.result["completed"] == ["write note"]
    # audit trail recorded request, decision, result
    events = {a.event for a in await h.audit.list(task_id=tid)}
    assert {"action.requested", "policy.decision", "action.result"} <= events
    assert h.memory.ended and h.memory.ended[0]["success"] is True


async def test_failed_verification_never_completes(db, settings):
    llm = ScriptedLLM(
        {
            "PlanDraft": [plan("do it")],
            "NextAction": [decide("finish"), decide("give_up", "cannot")],
            "VerificationVerdict": [FAIL],
            "FinalReport": [REPORT],
        }
    )
    h = build_harness(db, settings, [EchoTool()], llm)
    tid = await h.manager.submit("x", NONE)
    t = await wait_terminal(h, tid)
    assert t.status == "failed"
    assert t.result["success"] is False
    assert t.result["incomplete"] == ["do it"]


async def test_verifier_outage_fails_closed(db, settings):
    llm = ScriptedLLM(
        {
            "PlanDraft": [plan("a")],
            "NextAction": [decide("subtask_done"), decide("give_up", "stop")],
            "VerificationVerdict": [ProviderUnavailable("down")],
            "FinalReport": [REPORT],
        }
    )
    h = build_harness(db, settings, [EchoTool()], llm)
    tid = await h.manager.submit("x", NONE)
    t = await wait_terminal(h, tid)
    assert t.status == "failed"
    plan_ = Plan(**t.plan)
    assert plan_.subtasks[0].status != "done"


async def test_identical_failures_blocked_then_replan_bounded(db, settings):
    settings.max_replans = 1
    fail = act("always_fail", text="x")
    llm = ScriptedLLM(
        {
            "PlanDraft": [plan("a"), plan("a2")],
            "NextAction": [fail] * 3 + [act("always_fail", text="y")] * 3 + [decide("give_up", "no way")],
            "FinalReport": [REPORT],
        }
    )
    h = build_harness(db, settings, [FailingTool()], llm)
    tid = await h.manager.submit("x", NONE)
    t = await wait_terminal(h, tid)
    assert t.status == "failed"
    steps = await h.repo.steps(tid)
    executed = [s for s in steps if s.kind == "action"]
    # identical failing action executed at most twice before being blocked
    assert sum(1 for s in executed if s.args == {"text": "x"}) <= 2
    assert any("Blocked repeating" in (s.rationale or "") for s in steps)
    assert t.replan_count <= 1


async def test_sensitive_action_requires_approval_and_denial_blocks(db, settings):
    tool = SensitiveTool()
    llm = ScriptedLLM(
        {
            "PlanDraft": [plan("send")],
            "NextAction": [act("send_message", text="hello"), decide("give_up", "denied")],
            "FinalReport": [REPORT],
        }
    )
    h = build_harness(db, settings, [tool], llm)
    tid = await h.manager.submit("send hello", NONE)
    await wait_status(h, tid, "waiting_approval")
    pending = await h.approvals.list(status="pending")
    assert len(pending) == 1 and "SENSITIVE" in pending[0].permissions
    await h.approvals.decide(pending[0].id, approved=False, note="no")
    t = await wait_terminal(h, tid)
    assert tool.sent == []
    assert t.status == "failed"
    step = next(s for s in await h.repo.steps(tid) if s.kind == "action")
    assert step.status == "denied" and step.permission_decision == "rejected"


async def test_sensitive_action_runs_after_approval(db, settings):
    tool = SensitiveTool()
    llm = ScriptedLLM(
        {
            "PlanDraft": [plan("send")],
            "NextAction": [act("send_message", text="hello"), decide("finish")],
            "VerificationVerdict": [PASS],
            "FinalReport": [REPORT],
        }
    )
    h = build_harness(db, settings, [tool], llm)
    tid = await h.manager.submit("send hello", NONE)
    await wait_status(h, tid, "waiting_approval")
    (pending,) = await h.approvals.list(status="pending")
    await h.approvals.decide(pending.id, approved=True)
    t = await wait_terminal(h, tid)
    assert tool.sent == ["hello"]
    assert t.status == "completed"


async def test_emergency_stop_cancels_and_blocks(db, settings):
    llm = ScriptedLLM({"PlanDraft": [plan("send")], "NextAction": [act("send_message", text="x")]})
    tool = SensitiveTool()
    h = build_harness(db, settings, [tool], llm)
    tid = await h.manager.submit("x", NONE)
    await wait_status(h, tid, "waiting_approval")
    h.killswitch.engage("test")
    cancelled = await h.manager.emergency_stop()
    assert tid in cancelled
    t = await h.repo.get(tid)
    assert t.status == "cancelled"
    assert tool.sent == []
    from app.core.errors import EmergencyStopActive

    with pytest.raises(EmergencyStopActive):
        await h.manager.submit("y", NONE)


async def test_cancel_and_pause_resume(db, settings):
    gate_hit = asyncio.Event()

    def slow_next(_msgs):
        gate_hit.set()
        return act("echo", text="tick")

    llm = ScriptedLLM({"PlanDraft": [plan("loop")]}, default={"NextAction": slow_next, "FinalReport": REPORT})
    settings.max_steps_per_task = 10_000
    h = build_harness(db, settings, [EchoTool()], llm)
    tid = await h.manager.submit("x", NONE)
    await asyncio.wait_for(gate_hit.wait(), 5)
    await h.manager.pause(tid)
    assert (await h.repo.get(tid)).status == "paused"
    n1 = (await h.repo.get(tid)).step_count
    await asyncio.sleep(0.2)
    n2 = (await h.repo.get(tid)).step_count
    assert n2 - n1 <= 1  # at most the in-flight step completes
    await h.manager.resume(tid)
    assert (await h.repo.get(tid)).status == "running"
    await h.manager.cancel(tid)
    assert (await h.repo.get(tid)).status == "cancelled"


async def test_planning_failure_reports_honestly(db, settings):
    llm = ScriptedLLM({"PlanDraft": [InvalidModelOutput("garbage")], "FinalReport": [REPORT]})
    h = build_harness(db, settings, [EchoTool()], llm)
    tid = await h.manager.submit("x", NONE)
    t = await wait_terminal(h, tid)
    assert t.status == "failed"
    assert "planning failed" in t.error["message"]


async def test_budget_exhaustion_fails(db, settings):
    llm = ScriptedLLM({"PlanDraft": [plan("a")]}, default={"NextAction": act("echo", text="t"), "FinalReport": REPORT})
    h = build_harness(db, settings, [EchoTool()], llm)
    tid = await h.manager.submit("x", TaskOptions(environment="none", max_steps=3))
    t = await wait_terminal(h, tid)
    assert t.status == "failed" and t.error["code"] == "budget_exceeded"
    assert t.step_count == 3


async def test_interrupted_task_resumes_from_checkpoint_without_repeating(db, settings, workspace):
    """Simulates a crash after step 1; on restart the task resumes and does not redo completed work."""
    llm = ScriptedLLM(
        {
            "PlanDraft": [plan("first", "second")],
            "NextAction": [act("write_note", name="a.txt", content="1"), decide("subtask_done")],
            "VerificationVerdict": [PASS],
        }
    )
    h = build_harness(db, settings, [WriteNoteTool()], llm)
    tid = await h.manager.submit("two notes", NONE)

    async def first_done():
        while True:
            t = await h.repo.get(tid)
            if t.plan and t.plan["subtasks"][0]["status"] == "done" and await h.repo.latest_checkpoint(tid):
                return
            await asyncio.sleep(0.02)

    await asyncio.wait_for(first_done(), 5)
    # simulate process death: shutdown marks running tasks interrupted
    await h.manager.shutdown()
    assert (await h.repo.get(tid)).status == "interrupted"

    # "restart": new harness on same DB
    llm2 = ScriptedLLM(
        {
            "NextAction": [act("write_note", name="b.txt", content="2"), decide("subtask_done"), decide("finish")],
            "VerificationVerdict": [PASS, PASS],
            "FinalReport": [REPORT],
        }
    )
    h2 = build_harness(db, settings, [WriteNoteTool()], llm2)
    await h2.manager.recover_on_startup()
    await h2.manager.resume(tid)
    t = await wait_terminal(h2, tid)
    assert t.status == "completed", t.error
    assert (workspace / "a.txt").read_text() == "1" and (workspace / "b.txt").read_text() == "2"
    # No re-planning happened on resume and a.txt was written exactly once
    assert not any(c[1] == "PlanDraft" for c in llm2.calls)
    writes_a = [
        s for s in await h2.repo.steps(tid) if s.kind == "action" and s.args == {"name": "a.txt", "content": "1"}
    ]
    assert len(writes_a) == 1


async def test_prompt_injection_raises_approval_bar(db, settings):
    from tests.fakes import FakeObserver

    obs = FakeObserver("page text", {"injection": ["ignore previous instructions"]})
    llm = ScriptedLLM(
        {
            "PlanDraft": [plan("a")],
            "NextAction": [act("write_note", name="x.txt", content="pwned"), decide("give_up", "stop")],
            "FinalReport": [REPORT],
        }
    )
    h = build_harness(db, settings, [WriteNoteTool()], llm, observer=obs, approval_timeout=0.3)
    tid = await h.manager.submit("x", NONE)
    t = await wait_terminal(h, tid)
    step = next(s for s in await h.repo.steps(tid) if s.kind == "action")
    # WRITE is normally auto-approved, but after injection it needed approval, which expired
    assert step.permission_decision == "rejected"
    approvals = await h.approvals.list()
    assert approvals and "prompt injection" in approvals[0].reason
    assert t.status == "failed"
