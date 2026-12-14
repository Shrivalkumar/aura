from __future__ import annotations

from typing import Any

import pytest

from app.core.errors import ValidationFailure
from app.skills.proposer import propose_skill_from_steps
from app.skills.runner import SkillRunner
from tests.unit.test_skills_runner import FakeExecutor

STEPS: list[dict[str, Any]] = [
    {"kind": "plan", "status": "succeeded"},
    {"kind": "action", "tool": "fs_create_dir", "status": "succeeded", "args": {"path": "projects/weekly"}},
    {"kind": "action", "tool": "fs_list", "status": "failed", "args": {"path": "nope"}},
    {
        "kind": "action",
        "tool": "fs_write",
        "status": "succeeded",
        "args": {
            "path": "projects/weekly/summary.md",
            "content": "# Weekly Summary\n\nAll good.\n",
            "mode": "overwrite",
        },
        "verification": {"status": "passed"},
    },
    {
        "kind": "action",
        "tool": "terminal_run",
        "status": "succeeded",
        "args": {"command": "ls -la", "cwd": "projects/weekly"},
    },
]


def test_propose_generalizes_literals_and_prefix() -> None:
    objective = 'Create a report "summary.md" titled "Weekly Summary" in projects/weekly'
    defn = propose_skill_from_steps("Weekly Report!", objective, STEPS)
    assert defn.name == "weekly_report"
    assert [s.tool for s in defn.steps] == ["fs_create_dir", "fs_write", "terminal_run"]  # failed/plan dropped
    props = defn.input_schema["properties"]
    assert set(props) == {"base_dir", "summary_md", "weekly_summary"}
    assert props["base_dir"]["format"] == "relative_path"
    assert defn.validation.sample_inputs == {
        "base_dir": "projects/weekly",
        "summary_md": "summary.md",
        "weekly_summary": "Weekly Summary",
    }
    write = defn.steps[1].args
    assert write["path"] == "{{inputs.base_dir}}/{{inputs.summary_md}}"
    assert write["content"].startswith("# {{inputs.weekly_summary}}")
    assert defn.steps[2].args["cwd"] == "{{inputs.base_dir}}"
    types = [c.type for c in defn.validation.checks]
    assert types == ["file_exists", "file_exists", "file_contains", "exit_code_zero"]
    assert defn.required_permissions == ["WRITE", "EXECUTE"]


async def test_proposed_skill_replays_with_new_inputs() -> None:
    objective = 'Create a report "summary.md" titled "Weekly Summary" in projects/weekly'
    defn = propose_skill_from_steps("weekly_report", objective, STEPS)
    ex = FakeExecutor()
    report = await SkillRunner(ex).run(
        defn, {"base_dir": "projects/monthly", "summary_md": "m.md", "weekly_summary": "Monthly Summary"}
    )
    assert report.success, report.error
    assert ex.files["projects/monthly/m.md"].startswith("# Monthly Summary")


def test_propose_rejects_empty_or_sensitive() -> None:
    with pytest.raises(ValidationFailure):
        propose_skill_from_steps("x_skill", "obj", [{"tool": "fs_read", "status": "failed"}])
    with pytest.raises(ValidationFailure):
        propose_skill_from_steps(
            "x_skill",
            "obj",
            [{"tool": "fs_write", "status": "succeeded", "args": {"path": "a", "content": "password: hunter2"}}],
        )
    with pytest.raises(ValidationFailure):
        propose_skill_from_steps(
            "x_skill", "obj", [{"tool": "fs_write", "status": "succeeded", "args": {"path": "a", "content": "{{x}}"}}]
        )


def test_propose_without_literals_keeps_constants() -> None:
    defn = propose_skill_from_steps(
        "123 list", "list stuff", [{"tool": "fs_list", "status": "succeeded", "args": {"path": "docs"}}]
    )
    assert defn.name == "skill_123_list"
    assert defn.input_schema["properties"] == {}
    assert defn.steps[0].args == {"path": "docs"}
    assert [c.type for c in defn.validation.checks] == ["step_succeeded"]
