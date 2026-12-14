from __future__ import annotations

from typing import Any

import pytest

from app.core.errors import EmergencyStopActive
from app.database.session import Database
from app.skills.models import SkillDefinition, StepOutcome
from app.skills.runner import SkillRunner, validate_skill
from app.skills.store import SkillStore


class FakeExecutor:
    """Records calls and simulates a tiny in-memory filesystem."""

    def __init__(self, fail_tools: set[str] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.files: dict[str, str] = {}
        self.dirs: set[str] = set()
        self.fail_tools = fail_tools or set()

    async def __call__(self, tool: str, args: dict[str, Any]) -> StepOutcome:
        self.calls.append((tool, args))
        if tool in self.fail_tools:
            return StepOutcome(success=False, error=f"{tool} failed")
        if tool == "fs_write":
            self.files[args["path"]] = args["content"]
            return StepOutcome(success=True, output={"bytes": len(args["content"])})
        if tool == "fs_create_dir":
            self.dirs.add(args["path"])
            return StepOutcome(success=True)
        if tool == "fs_read":
            if args["path"] in self.files:
                return StepOutcome(success=True, output={"content": self.files[args["path"]]})
            return StepOutcome(success=False, error="not found")
        if tool == "fs_list":
            return StepOutcome(success=args["path"] in self.dirs, output={"entries": []})
        if tool == "terminal_run":
            return StepOutcome(success=True, output={"exit_code": 0})
        return StepOutcome(success=True)


def make_skill(**overrides: Any) -> SkillDefinition:
    data: dict[str, Any] = {
        "name": "write_note",
        "description": "Write a note file",
        "input_schema": {
            "type": "object",
            "properties": {"dir": {"type": "string", "format": "relative_path"}, "title": {"type": "string"}},
            "required": ["dir", "title"],
        },
        "steps": [
            {"tool": "fs_create_dir", "args": {"path": "{{inputs.dir}}"}},
            {"tool": "fs_write", "args": {"path": "{{inputs.dir}}/note.md", "content": "# {{inputs.title}}\n"}},
            {"tool": "terminal_run", "args": {"command": "ls", "cwd": "{{inputs.dir}}"}},
        ],
        "validation": {
            "checks": [
                {"type": "file_exists", "path": "{{inputs.dir}}/note.md"},
                {"type": "file_contains", "path": "{{inputs.dir}}/note.md", "contains": "# {{inputs.title}}"},
                {"type": "file_exists", "path": "{{inputs.dir}}"},
                {"type": "exit_code_zero", "step": 2},
                {"type": "step_succeeded", "step": 1},
            ],
            "sample_inputs": {"dir": "notes", "title": "Hello"},
        },
    }
    data.update(overrides)
    return SkillDefinition.model_validate(data)


async def test_run_success_through_executor_only() -> None:
    ex = FakeExecutor()
    report = await SkillRunner(ex).run(make_skill(), {"dir": "notes", "title": "Hi"})
    assert report.success and report.steps_ok and report.checks_run
    assert [t for t, _ in ex.calls[:3]] == ["fs_create_dir", "fs_write", "terminal_run"]
    assert ex.files == {"notes/note.md": "# Hi\n"}
    assert all(c.passed for c in report.checks)
    assert report.steps[2].exit_code == 0


async def test_failure_stops_and_skips_checks() -> None:
    ex = FakeExecutor(fail_tools={"fs_write"})
    report = await SkillRunner(ex).run(make_skill(), {"dir": "notes", "title": "Hi"})
    assert not report.success and not report.steps_ok and not report.checks_run
    assert [t for t, _ in ex.calls] == ["fs_create_dir", "fs_write"]  # terminal_run never ran
    assert "fs_write" in (report.error or "")


async def test_continue_on_error() -> None:
    skill = make_skill(
        steps=[
            {"tool": "fs_list", "args": {"path": "missing"}, "continue_on_error": True},
            {"tool": "fs_write", "args": {"path": "{{inputs.dir}}/note.md", "content": "# {{inputs.title}}"}},
        ],
        validation={"checks": [{"type": "file_exists", "path": "{{inputs.dir}}/note.md"}]},
    )
    report = await SkillRunner(FakeExecutor()).run(skill, {"dir": "d", "title": "t"})
    assert report.success and report.steps[0].skipped_error


async def test_invalid_inputs_never_execute() -> None:
    ex = FakeExecutor()
    report = await SkillRunner(ex).run(make_skill(), {"dir": "../../etc", "title": "x"})
    assert not report.success and "invalid inputs" in (report.error or "")
    assert ex.calls == []


async def test_executor_exception_is_a_failed_step_but_kill_switch_propagates() -> None:
    async def boom(tool: str, args: dict[str, Any]) -> StepOutcome:
        raise RuntimeError("bug")

    report = await SkillRunner(boom).run(make_skill(), {"dir": "d", "title": "t"})
    assert not report.success and "RuntimeError" in (report.error or "")

    async def stop(tool: str, args: dict[str, Any]) -> StepOutcome:
        raise EmergencyStopActive("stop")

    with pytest.raises(EmergencyStopActive):
        await SkillRunner(stop).run(make_skill(), {"dir": "d", "title": "t"})


async def test_injected_check_file_is_used() -> None:
    seen: list[tuple[str, str | None]] = []

    async def check_file(path: str, contains: str | None) -> bool:
        seen.append((path, contains))
        return False

    report = await SkillRunner(FakeExecutor(), check_file=check_file).run(make_skill(), {"dir": "d", "title": "t"})
    assert not report.success and report.steps_ok
    assert ("d/note.md", "# t") in seen


async def test_for_each_expansion_and_call_budget() -> None:
    skill = SkillDefinition.model_validate(
        {
            "name": "move_all",
            "description": "move files",
            "input_schema": {
                "type": "object",
                "properties": {"files": {"type": "array", "items": {"type": "string"}}},
                "required": ["files"],
            },
            "steps": [{"tool": "fs_move", "for_each": "files", "args": {"src": "{{item}}", "dst": "out/{{item}}"}}],
            "validation": {"checks": [{"type": "step_succeeded", "step": 0}]},
        }
    )
    ex = FakeExecutor()
    report = await SkillRunner(ex).run(skill, {"files": ["a.txt", "b.txt"]})
    assert report.success
    assert [a for _, a in ex.calls] == [{"src": "a.txt", "dst": "out/a.txt"}, {"src": "b.txt", "dst": "out/b.txt"}]
    report = await SkillRunner(FakeExecutor(), max_calls=1).run(skill, {"files": ["a", "b"]})
    assert not report.success and "budget" in (report.error or "")


async def test_validate_skill_marks_validated_only_when_checks_pass(db: Database) -> None:
    store = SkillStore(db)
    rec = await store.create(make_skill(), status="proposed", source="demonstration:t1")
    ex = FakeExecutor()
    updated, report = await validate_skill(store, rec.id, SkillRunner(ex), scratch_dir="/ws/.aura/validation")
    assert report.success and updated.status == "validated" and updated.last_validated_at is not None
    assert updated.success_count == 1 and updated.validation_report is not None
    scratch = updated.validation_report["scratch_dir"]
    assert scratch.startswith("/ws/.aura/validation/write_note_v1_")
    assert ex.calls[0] == ("fs_create_dir", {"path": scratch})
    assert f"{scratch}/notes/note.md" in ex.files  # path inputs were re-rooted into the scratch dir


async def test_validation_failure_is_not_validated(db: Database) -> None:
    store = SkillStore(db)

    class LyingExecutor(FakeExecutor):
        async def __call__(self, tool: str, args: dict[str, Any]) -> StepOutcome:
            if tool == "fs_write":  # claims success but writes nothing
                self.calls.append((tool, args))
                return StepOutcome(success=True)
            return await super().__call__(tool, args)

    rec = await store.create(make_skill())
    updated, report = await validate_skill(store, rec.id, SkillRunner(LyingExecutor()), scratch_dir="/ws/s")
    assert not report.success and report.steps_ok
    assert updated.status == "proposed" and updated.failure_count == 1
    assert updated.validation_report is not None and updated.validation_report["success"] is False


async def test_skill_without_checks_cannot_be_validated(db: Database) -> None:
    store = SkillStore(db)
    rec = await store.create(make_skill(validation={"checks": [], "sample_inputs": {"dir": "d", "title": "t"}}))
    ex = FakeExecutor()
    updated, report = await validate_skill(store, rec.id, SkillRunner(ex), scratch_dir="/ws/s")
    assert not report.success and updated.status == "proposed" and ex.calls == []


async def test_failed_revalidation_demotes_user_skill(db: Database) -> None:
    store = SkillStore(db)
    rec = await store.create(make_skill(), status="validated")
    updated, _ = await validate_skill(store, rec.id, SkillRunner(FakeExecutor({"fs_write"})), scratch_dir="/ws/s")
    assert updated.status == "proposed"
