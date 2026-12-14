"""Skill execution through an injected executor.

The runner NEVER calls tools or touches the filesystem itself. Every step and
every file check goes through the ``execute`` callable the runtime provides
(an adapter over ``ActionExecutor``, so policy/approval/audit still apply) or
through an injected ``check_file`` callable.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from app.core.errors import AuraError, EmergencyStopActive, TaskCancelled, ValidationFailure
from app.observability.logging import get_logger
from app.skills.models import (
    CheckResult,
    SkillDefinition,
    SkillRecord,
    SkillRunReport,
    StepOutcome,
    StepReport,
    ValidationCheck,
)
from app.skills.store import SkillStore
from app.skills.templating import MISSING, prefix_path_inputs, render, render_text, validate_inputs

log = get_logger(__name__)

ExecuteFn = Callable[[str, dict[str, Any]], Awaitable[StepOutcome]]
# (path, must_contain or None) -> True if the file exists (and contains the text)
CheckFileFn = Callable[[str, str | None], Awaitable[bool]]

MAX_CALLS = 500
_FATAL = (EmergencyStopActive, TaskCancelled)


class SkillRunner:
    def __init__(
        self, execute: ExecuteFn, check_file: CheckFileFn | None = None, *, max_calls: int = MAX_CALLS
    ) -> None:
        self.execute = execute
        self.check_file = check_file
        self.max_calls = max_calls

    async def call_tool(self, tool: str, args: dict[str, Any]) -> StepOutcome:
        try:
            outcome = await self.execute(tool, args)
        except _FATAL:
            raise
        except AuraError as exc:
            return StepOutcome(success=False, error=f"{exc.code}: {exc.message}"[:500])
        except Exception as exc:  # the executor is injected; a bug there must fail the step, not the process
            return StepOutcome(success=False, error=f"{type(exc).__name__}: {str(exc)[:400]}")
        if not isinstance(outcome, StepOutcome):
            outcome = StepOutcome.model_validate(outcome)
        return outcome

    async def run(
        self, definition: SkillDefinition, inputs: dict[str, Any], *, path_prefix: str | None = None
    ) -> SkillRunReport:
        """Validate inputs, run steps in order (stop on first failure), then run validation checks."""
        report = SkillRunReport(
            skill=definition.name, version=definition.version, inputs=dict(inputs), success=False, steps_ok=False
        )
        try:
            values = validate_inputs(definition.input_schema, inputs)
            if path_prefix:
                values = prefix_path_inputs(definition.input_schema, values, path_prefix)
        except ValidationFailure as exc:
            report.error = f"invalid inputs: {exc.message}"
            return report
        report.inputs = values

        calls = 0
        steps_ok = True
        for index, step in enumerate(definition.steps):
            items: list[Any] = [MISSING]
            if step.for_each is not None:
                items = list(values.get(step.for_each) or [])
            stop = False
            for item in items:
                if calls >= self.max_calls:
                    report.error = f"call budget exceeded ({self.max_calls})"
                    steps_ok = False
                    stop = True
                    break
                try:
                    args = render(step.args, values, item)
                except ValidationFailure as exc:
                    report.steps.append(
                        StepReport(index=index, tool=step.tool, args={}, success=False, error=exc.message)
                    )
                    steps_ok, stop = False, True
                    report.error = f"step {index} ({step.tool}): {exc.message}"
                    break
                calls += 1
                outcome = await self.call_tool(step.tool, args)
                sr = StepReport(
                    index=index,
                    tool=step.tool,
                    args=args,
                    success=outcome.success,
                    error=outcome.error,
                    exit_code=outcome.resolved_exit_code(),
                    item=None if item is MISSING else item,
                )
                report.steps.append(sr)
                if not outcome.success:
                    if step.continue_on_error:
                        sr.skipped_error = True
                        continue
                    steps_ok, stop = False, True
                    report.error = f"step {index} ({step.tool}) failed: {outcome.error or 'unknown error'}"
                    break
            if stop:
                break
        report.steps_ok = steps_ok
        if not steps_ok:
            log.info("skill.run_failed", skill=definition.name, error=report.error)
            return report

        report.checks_run = True
        for check in definition.validation.checks:
            report.checks.append(await self._run_check(check, values, report))
        report.success = all(c.passed for c in report.checks)
        if not report.success:
            failed = [c.detail for c in report.checks if not c.passed]
            report.error = "validation failed: " + "; ".join(failed)[:500]
        log.info("skill.run_finished", skill=definition.name, success=report.success)
        return report

    async def _run_check(self, check: ValidationCheck, values: dict[str, Any], report: SkillRunReport) -> CheckResult:
        try:
            if check.type in ("step_succeeded", "exit_code_zero"):
                runs = [s for s in report.steps if s.index == check.step]
                if not runs:
                    return CheckResult(type=check.type, passed=False, detail=f"step {check.step} did not run")
                if check.type == "step_succeeded":
                    ok = all(s.success for s in runs)
                    return CheckResult(type=check.type, passed=ok, detail=f"step {check.step} succeeded={ok}")
                codes = [s.exit_code for s in runs]
                ok = all(c == 0 for c in codes)
                return CheckResult(type=check.type, passed=ok, detail=f"step {check.step} exit codes {codes}")
            path = render_text(check.path or "", values)
            contains = render_text(check.contains, values) if check.contains else None
            if check.type == "file_exists":
                ok = await self._file_check(path, None)
                return CheckResult(type=check.type, passed=ok, detail=f"{path} exists={ok}")
            ok = await self._file_check(path, contains)
            return CheckResult(type=check.type, passed=ok, detail=f"{path} contains expected text={ok}")
        except _FATAL:
            raise
        except Exception as exc:
            return CheckResult(type=check.type, passed=False, detail=f"check error: {type(exc).__name__}: {exc}"[:300])

    async def _file_check(self, path: str, contains: str | None) -> bool:
        if self.check_file is not None:
            return bool(await self.check_file(path, contains))
        read = await self.call_tool("fs_read", {"path": path})
        if contains is None:
            if read.success:
                return True
            listed = await self.call_tool("fs_list", {"path": path})  # directories
            return listed.success
        if not read.success:
            return False
        content = read.output.get("content", read.output.get("text", ""))
        return isinstance(content, str) and contains in content


async def validate_skill(
    store: SkillStore,
    skill_id: str,
    runner: SkillRunner,
    *,
    scratch_dir: str,
    inputs: dict[str, Any] | None = None,
) -> tuple[SkillRecord, SkillRunReport]:
    """Run a stored skill with its sample inputs inside a fresh scratch subdirectory.

    The skill becomes ``validated`` only when every step succeeds AND every validation check passes
    (a skill without checks can never be validated). The report is stored either way.
    Fixture files from ``validation.setup_files`` are written into the scratch directory first
    (through the injected executor, like every other file operation).
    A failed re-validation of a validated skill (builtin or not) demotes it to ``proposed``.
    Returns ``(SkillRecord, SkillRunReport)``.
    """
    record = await store.get(skill_id)
    defn = record.definition
    sample = dict(inputs if inputs is not None else defn.validation.sample_inputs)
    prefix = f"{scratch_dir.rstrip('/')}/{defn.name}_v{defn.version}_{uuid.uuid4().hex[:8]}"
    if not defn.validation.checks:
        report = SkillRunReport(
            skill=defn.name,
            version=defn.version,
            inputs=sample,
            success=False,
            steps_ok=False,
            error="skill has no validation checks; it cannot be validated",
        )
    else:
        setup = await runner.call_tool("fs_create_dir", {"path": prefix})
        if not setup.success:
            report = SkillRunReport(
                skill=defn.name,
                version=defn.version,
                inputs=sample,
                success=False,
                steps_ok=False,
                error=f"could not create scratch directory: {setup.error}",
            )
        else:
            setup_error = await _write_setup_files(runner, prefix, defn.validation.setup_files)
            if setup_error is not None:
                report = SkillRunReport(
                    skill=defn.name,
                    version=defn.version,
                    inputs=sample,
                    success=False,
                    steps_ok=False,
                    error=setup_error,
                )
            else:
                report = await runner.run(defn, sample, path_prefix=prefix)
    payload = report.model_dump(mode="json")
    payload["scratch_dir"] = prefix
    updated = await store.record_result(skill_id, report.success, report=payload, validation=True)
    if not report.success and updated.status == "validated":
        updated = await store.set_status(skill_id, "proposed")  # a failed re-validation revokes trust
    log.info("skill.validated" if report.success else "skill.validation_failed", skill_id=skill_id, name=defn.name)
    return updated, report


async def _write_setup_files(runner: SkillRunner, prefix: str, files: dict[str, str]) -> str | None:
    """Write validation fixtures under ``prefix``. Returns an error message, or None on success."""
    for rel, content in files.items():
        out = await runner.call_tool(
            "fs_write", {"path": f"{prefix}/{rel}", "content": content, "mode": "overwrite", "create_parents": True}
        )
        if not out.success:
            return f"could not write validation fixture {rel}: {out.error}"
    return None
