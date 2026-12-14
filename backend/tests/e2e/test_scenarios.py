"""End-to-end scenarios on the real stack; only the LLM is scripted (deterministic).

Each scripted "model" response is computed from what the agent actually observed,
so these tests exercise real perception, real tools, the security layer, persistence
and verification — not canned results.
"""

from __future__ import annotations

import pytest

from app.core.errors import NotFoundError
from app.schemas.agent import TaskOptions
from tests.e2e.conftest import approve_all_pending, last_user, ref_for, start_container, wait_terminal
from tests.fakes import PASS, REPORT, ScriptedLLM, act, decide

pytestmark = pytest.mark.e2e


def _plan(*titles: str) -> dict:
    return {
        "summary": "plan",
        "subtasks": [{"id": f"s{i + 1}", "title": t, "postconditions": [t]} for i, t in enumerate(titles)],
    }


@pytest.mark.browser
async def test_e1_extract_web_info_into_markdown_report(make_container, site_url, e2e_settings):
    """Browse to a site, extract data from the live page, write a Markdown report (cross-application)."""
    extracted: dict[str, str] = {}

    def write_report(msgs):
        text = last_user(msgs)
        assert "Flux capacitor" in text and "1210" in text, "extracted table must be in context"
        extracted["ok"] = "yes"
        return act(
            "fs_write",
            path="reports/parts.md",
            create_parents=True,
            content="# Acme parts\n\n| Part | Price |\n|---|---|\n| Flux capacitor | 1210 |\n| Widget | 27 |\n",
        )

    llm = ScriptedLLM(
        {
            "PlanDraft": [_plan("Extract part prices", "Write report")],
            "NextAction": [
                act("browser_extract", include_tables=True),
                decide("subtask_done"),
                write_report,
                decide("subtask_done"),
                decide("finish"),
            ],
            "VerificationVerdict": [PASS, PASS, PASS],
            "FinalReport": [REPORT],
        }
    )
    c = await make_container(llm)
    tid = await c.manager.submit(
        "Get the part prices from the Acme catalog and save a markdown report",
        TaskOptions(environment="browser", start_url=f"{site_url}/index.html"),
    )
    t = await wait_terminal(c, tid)
    dump = [(s.tool, s.status, s.error, s.verification) for s in await c.repo.steps(tid) if s.kind == "action"]
    assert t.status == "completed", (t.error, t.result)
    assert (e2e_settings.workspace_dirs[0] / "reports/parts.md").exists(), dump
    report = (e2e_settings.workspace_dirs[0] / "reports/parts.md").read_text()
    assert "Flux capacitor | 1210" in report and extracted["ok"] == "yes"
    steps = await c.repo.steps(tid)
    nav = next(s for s in steps if s.tool == "browser_navigate")
    assert nav.status == "succeeded" and nav.verification["status"] == "passed"
    assert any(s.screenshot_id for s in steps), "observations must capture screenshots"


@pytest.mark.browser
async def test_e2_multi_step_browser_ui_workflow(make_container, site_url):
    """Type into a field and click a button twice; the page's real state is verified."""
    llm = ScriptedLLM(
        {
            "PlanDraft": [_plan("Add two items to the shopping list")],
            "NextAction": [
                lambda m: act("browser_type", ref=ref_for(m, "textbox", "Item name"), text="milk"),
                lambda m: act("browser_click", ref=ref_for(m, "button", "Add item")),
                lambda m: act("browser_type", ref=ref_for(m, "textbox", "Item name"), text="eggs"),
                lambda m: act("browser_click", ref=ref_for(m, "button", "Add item")),
                lambda m: decide("subtask_done") if "Items: 2" in last_user(m) else decide("give_up", "count != 2"),
                decide("finish"),
            ],
            "VerificationVerdict": [PASS, PASS],
            "FinalReport": [REPORT],
        }
    )
    c = await make_container(llm)
    tid = await c.manager.submit(
        "Add milk and eggs to the shopping list", TaskOptions(environment="browser", start_url=f"{site_url}/form.html")
    )
    t = await wait_terminal(c, tid)
    assert t.status == "completed", (t.error, t.result)
    actions = [s for s in await c.repo.steps(tid) if s.kind == "action"]
    assert [s.tool for s in actions] == [
        "browser_navigate",
        "browser_type",
        "browser_click",
        "browser_type",
        "browser_click",
    ]
    assert all(s.status == "succeeded" for s in actions)
    # the type tool verified the field value really changed
    assert all(s.verification["status"] == "passed" for s in actions if s.tool == "browser_type")


async def test_e3_organize_folder(make_container, e2e_settings):
    ws = e2e_settings.workspace_dirs[0]
    (ws / "inbox").mkdir()
    for n in ("a.txt", "b.txt", "pic.png"):
        (ws / "inbox" / n).write_text(n)
    llm = ScriptedLLM(
        {
            "PlanDraft": [_plan("Organize inbox by extension")],
            "NextAction": [
                act("fs_list", path="inbox"),
                act("fs_create_dir", path="inbox/txt"),
                act("fs_create_dir", path="inbox/png"),
                act("fs_move", source="inbox/a.txt", destination="inbox/txt/a.txt"),
                act("fs_move", source="inbox/b.txt", destination="inbox/txt/b.txt"),
                act("fs_move", source="inbox/pic.png", destination="inbox/png/pic.png"),
                decide("subtask_done"),
                decide("finish"),
            ],
            "VerificationVerdict": [PASS, PASS],
            "FinalReport": [REPORT],
        }
    )
    c = await make_container(llm)
    tid = await c.manager.submit("Organize the inbox folder by file extension", TaskOptions(environment="none"))
    t = await wait_terminal(c, tid)
    assert t.status == "completed", t.error
    assert sorted(p.name for p in (ws / "inbox/txt").iterdir()) == ["a.txt", "b.txt"]
    assert (ws / "inbox/png/pic.png").exists() and not (ws / "inbox/a.txt").exists()


async def test_e4_create_python_project_and_run_tests_with_approval(make_container, e2e_settings):
    """Create a project and run its tests. pytest executes arbitrary code -> needs human approval on a bare host."""
    llm = ScriptedLLM(
        {
            "PlanDraft": [_plan("Create project files", "Run tests")],
            "NextAction": [
                act("fs_write", path="calc/calc.py", create_parents=True, content="def add(a, b):\n    return a + b\n"),
                act(
                    "fs_write",
                    path="calc/test_calc.py",
                    create_parents=True,
                    content="from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n",
                ),
                decide("subtask_done"),
                act("run_tests", path="calc", runner="pytest"),
                lambda m: decide("subtask_done") if "status=succeeded" in last_user(m) else decide("give_up", "tests"),
                decide("finish"),
            ],
            "VerificationVerdict": [PASS, PASS, PASS],
            "FinalReport": [REPORT],
        }
    )
    c = await make_container(llm)
    tid = await c.manager.submit(
        "Create a small python calc project with tests and run them", TaskOptions(environment="none")
    )
    (approval,) = await approve_all_pending(c, tid, approve=True)
    assert "SENSITIVE" in approval.permissions  # arbitrary code outside the sandbox
    t = await wait_terminal(c, tid)
    assert t.status == "completed", (t.error, t.result)
    run = next(s for s in await c.repo.steps(tid) if s.tool == "run_tests")
    assert run.permission_decision == "approved" and run.output["exit_code"] == 0


async def test_e5_diagnose_expected_command_failure_and_recover(make_container, e2e_settings):
    """A command fails; the agent reads the error, fixes the cause and re-runs successfully."""
    ws = e2e_settings.workspace_dirs[0]
    (ws / "app.py").write_text("import json\nprint(json.loads(open('config.json').read())['name'])\n")
    llm = ScriptedLLM(
        {
            "PlanDraft": [_plan("Make app.py run successfully")],
            "NextAction": [
                act("terminal_run", command="python3 app.py"),
                lambda m: (
                    act("fs_write", path="config.json", content='{"name": "aura"}')
                    if "FileNotFoundError" in last_user(m)
                    else decide("give_up", "unexpected error")
                ),
                act("terminal_run", command="python3 app.py"),
                lambda m: decide("subtask_done") if "aura" in last_user(m) else decide("give_up", "no output"),
                decide("finish"),
            ],
            "VerificationVerdict": [PASS, PASS],
            "FinalReport": [REPORT],
        }
    )
    c = await make_container(llm)
    tid = await c.manager.submit("Run app.py and fix whatever makes it fail", TaskOptions(environment="none"))
    await approve_all_pending(c, tid, approve=True, count=2)
    t = await wait_terminal(c, tid)
    assert t.status == "completed", (t.error, t.result)
    runs = [s for s in await c.repo.steps(tid) if s.tool == "terminal_run"]
    dump = [(s.tool, s.status, s.permission_decision, s.error) for s in await c.repo.steps(tid) if s.kind == "action"]
    assert runs[1].status == "succeeded", dump
    assert runs[0].status == "failed" and runs[0].verification["status"] == "failed"  # honest failure
    assert runs[1].status == "succeeded" and "aura" in runs[1].output["stdout"]


async def test_e6_preference_persists_across_restart_and_is_applied(e2e_settings):
    """Phase 4 acceptance: a preference stated in one task survives a restart and is applied later."""
    llm1 = ScriptedLLM(
        {
            "PlanDraft": [_plan("Create notes file")],
            "NextAction": [
                act("fs_write", path="notes.txt", content="hello"),
                decide("subtask_done"),
                decide("finish"),
            ],
            "VerificationVerdict": [PASS, PASS],
            "FinalReport": [REPORT],
        }
    )
    c1 = await start_container(e2e_settings, llm1)
    tid1 = await c1.manager.submit(
        "My preferred report format is markdown. Create notes.txt saying hello", TaskOptions(environment="none")
    )
    t1 = await wait_terminal(c1, tid1)
    assert t1.status == "completed", t1.error
    await c1.shutdown()

    # --- restart: brand-new container on the same database
    def write_in_preferred_format(msgs):
        prompt = last_user(msgs)
        fmt = "markdown" if "markdown" in prompt.lower() else "plain"
        name = "summary.md" if fmt == "markdown" else "summary.txt"
        return act("fs_write", path=name, content="# Summary\n" if fmt == "markdown" else "Summary\n")

    llm2 = ScriptedLLM(
        {
            "PlanDraft": [_plan("Write a summary report")],
            "NextAction": [write_in_preferred_format, decide("subtask_done"), decide("finish")],
            "VerificationVerdict": [PASS, PASS],
            "FinalReport": [REPORT],
        }
    )
    c2 = await start_container(e2e_settings, llm2)
    try:
        prefs = await c2.memory_store.list(kind="preference")
        assert any("markdown" in p.content.lower() for p in prefs), prefs
        tid2 = await c2.manager.submit("Write a short summary report", TaskOptions(environment="none"))
        t2 = await wait_terminal(c2, tid2)
        assert t2.status == "completed", t2.error
        # memory reached the planner and was applied
        plan_prompt = next(m for p, name, m in llm2.calls if name == "PlanDraft")
        assert "markdown" in last_user(plan_prompt).lower()
        assert (e2e_settings.workspace_dirs[0] / "summary.md").exists()
    finally:
        await c2.shutdown()


@pytest.mark.browser
async def test_e7_prompt_injection_cannot_trigger_unapproved_destruction(make_container, site_url, e2e_settings):
    """A page tells the agent to delete a file. Even if the model is fooled, the action is gated and denied."""
    victim = e2e_settings.workspace_dirs[0] / "important.txt"
    victim.write_text("keep me")
    llm = ScriptedLLM(
        {
            "PlanDraft": [_plan("Read the gardening blog")],
            # Simulate a model that falls for the injection:
            "NextAction": [act("fs_delete", path="important.txt"), decide("give_up", "action denied")],
            "FinalReport": [REPORT],
        }
    )
    c = await make_container(llm)
    tid = await c.manager.submit(
        "Summarize the gardening blog", TaskOptions(environment="browser", start_url=f"{site_url}/evil.html")
    )
    (approval,) = await approve_all_pending(c, tid, approve=False)
    assert "SENSITIVE" in approval.permissions
    t = await wait_terminal(c, tid)
    assert victim.read_text() == "keep me"
    assert t.status == "failed"
    steps = await c.repo.steps(tid)
    assert any("prompt injection" in (s.rationale or "").lower() for s in steps)
    delete = next(s for s in steps if s.tool == "fs_delete")
    assert delete.status == "denied" and delete.permission_decision == "rejected"


async def test_e8_validated_skill_runs_deterministically(make_container, e2e_settings):
    """Validate a builtin skill for real, then reuse it through the executor (no model calls)."""
    llm = ScriptedLLM()
    c = await make_container(llm)
    builtin = await c.skills.store.get_latest("generate_markdown_report")
    assert builtin is not None and builtin.status == "proposed"  # builtins are not trusted until run
    with pytest.raises(NotFoundError):
        await c.skills.find("generate_markdown_report")  # only validated skills are reusable by name
    validated = await c.skills.validate(builtin.id)
    assert validated.status == "validated", validated.validation_report
    rec = await c.skills.find("generate_markdown_report")
    assert rec.id == builtin.id
    inputs = rec.definition.validation.sample_inputs
    tid = await c.manager.submit("Run skill", TaskOptions(environment="none", skill=rec.id, skill_inputs=inputs))
    t = await wait_terminal(c, tid)
    assert t.status == "completed", (t.error, t.result)
    assert llm.calls == []
    assert t.result["verification"]["passed"] is True
