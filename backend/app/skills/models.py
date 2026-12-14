"""Skill contract: a reusable, validated sequence of tool calls with typed inputs."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.security.permissions import Permission

SKILL_NAME_RX = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
SkillStatus = Literal["proposed", "validated", "deprecated"]
CheckType = Literal["file_exists", "file_contains", "exit_code_zero", "step_succeeded"]


class SkillStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z][A-Za-z0-9_.\-]*$")
    args: dict[str, Any] = Field(default_factory=dict)
    description: str = ""
    continue_on_error: bool = False
    # Optional bounded iteration: name of an array input; ``{{item}}`` in args is replaced per element.
    for_each: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")


class ValidationCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: CheckType
    path: str | None = None  # may contain {{inputs.x}}
    contains: str | None = None  # may contain {{inputs.x}}
    step: int | None = Field(default=None, ge=0)
    description: str = ""

    @model_validator(mode="after")
    def _required_fields(self) -> ValidationCheck:
        if self.type in ("file_exists", "file_contains") and not self.path:
            raise ValueError(f"check '{self.type}' requires 'path'")
        if self.type == "file_contains" and not self.contains:
            raise ValueError("check 'file_contains' requires 'contains'")
        if self.type in ("exit_code_zero", "step_succeeded") and self.step is None:
            raise ValueError(f"check '{self.type}' requires 'step'")
        return self


MAX_SETUP_FILES = 20
MAX_SETUP_FILE_BYTES = 100_000
_SETUP_PATH_RX = re.compile(r"^(?!/)(?!.*(?:^|/)\.\.(?:/|$))[A-Za-z0-9._/\-]{1,255}$")


class SkillValidation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checks: list[ValidationCheck] = Field(default_factory=list)
    sample_inputs: dict[str, Any] = Field(default_factory=dict)
    # Fixture files written (via fs_write, through the executor) into the validation scratch
    # directory before the steps run, e.g. a tiny test suite for a "run the tests" skill.
    # Keys are paths relative to the scratch directory; no templates, no "..", no absolute paths.
    setup_files: dict[str, str] = Field(default_factory=dict)

    @field_validator("setup_files")
    @classmethod
    def _setup_files(cls, v: dict[str, str]) -> dict[str, str]:
        if len(v) > MAX_SETUP_FILES:
            raise ValueError(f"at most {MAX_SETUP_FILES} setup files")
        for path, content in v.items():
            if not _SETUP_PATH_RX.match(path):
                raise ValueError(f"invalid setup file path '{path[:80]}': must be a plain relative path")
            if len(content.encode()) > MAX_SETUP_FILE_BYTES:
                raise ValueError(f"setup file '{path}' exceeds {MAX_SETUP_FILE_BYTES} bytes")
        return v


class SkillDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = Field(min_length=1, max_length=2000)
    input_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})
    preconditions: list[str] = Field(default_factory=list)
    steps: list[SkillStep] = Field(min_length=1, max_length=100)
    expected_outcomes: list[str] = Field(default_factory=list)
    required_permissions: list[str] = Field(default_factory=list)
    validation: SkillValidation = Field(default_factory=SkillValidation)
    version: int = Field(default=1, ge=1)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not SKILL_NAME_RX.match(v):
            raise ValueError("skill name must match ^[a-z][a-z0-9_]{1,63}$")
        return v

    @field_validator("required_permissions")
    @classmethod
    def _perms(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for p in v:
            perm = Permission(p.strip().upper()).value  # raises ValueError on unknown permission
            if perm not in out:
                out.append(perm)
        return out

    @field_validator("input_schema")
    @classmethod
    def _schema(cls, v: dict[str, Any]) -> dict[str, Any]:
        if v.get("type", "object") != "object":
            raise ValueError("input_schema must be a JSON schema of type 'object'")
        props = v.get("properties", {})
        if not isinstance(props, dict):
            raise ValueError("input_schema.properties must be an object")
        for name in props:
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", str(name)):
                raise ValueError(f"invalid input name '{name}'")
        required = v.get("required", [])
        if not isinstance(required, list) or any(r not in props for r in required):
            raise ValueError("input_schema.required must list declared properties")
        return {"type": "object", **v}

    @model_validator(mode="after")
    def _references(self) -> SkillDefinition:
        from app.skills.templating import referenced_inputs  # local import: templating imports this module

        props = set(self.input_schema.get("properties", {}))
        for i, step in enumerate(self.steps):
            unknown = referenced_inputs(step.args, allow_item=step.for_each is not None) - props
            if unknown:
                raise ValueError(f"step {i} references undeclared inputs: {sorted(unknown)}")
            if step.for_each is not None:
                spec = self.input_schema.get("properties", {}).get(step.for_each)
                if not spec or spec.get("type") != "array":
                    raise ValueError(f"step {i} for_each must name an array input")
        n = len(self.steps)
        for check in self.validation.checks:
            unknown = referenced_inputs([check.path or "", check.contains or ""]) - props
            if unknown:
                raise ValueError(f"validation check references undeclared inputs: {sorted(unknown)}")
            if check.step is not None and check.step >= n:
                raise ValueError(f"validation check references step {check.step} but skill has {n} steps")
        return self


class StepOutcome(BaseModel):
    """What the injected executor returns for one tool call."""

    success: bool
    output: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    exit_code: int | None = None

    def resolved_exit_code(self) -> int | None:
        if self.exit_code is not None:
            return self.exit_code
        val = self.output.get("exit_code", self.output.get("returncode"))
        return int(val) if isinstance(val, int | float) and not isinstance(val, bool) else None


class StepReport(BaseModel):
    index: int
    tool: str
    args: dict[str, Any]
    success: bool
    error: str | None = None
    exit_code: int | None = None
    item: Any = None
    skipped_error: bool = False  # failed but continue_on_error


class CheckResult(BaseModel):
    type: str
    passed: bool
    detail: str = ""


class SkillRunReport(BaseModel):
    skill: str
    version: int
    inputs: dict[str, Any]
    success: bool
    steps_ok: bool
    steps: list[StepReport] = Field(default_factory=list)
    checks: list[CheckResult] = Field(default_factory=list)
    checks_run: bool = False
    error: str | None = None


class SkillRecord(BaseModel):
    """A stored skill version (matches the API ``Skill`` shape)."""

    id: str
    name: str
    version: int
    status: SkillStatus
    source: str
    success_count: int
    failure_count: int
    last_validated_at: datetime | None
    validation_report: dict[str, Any] | None
    definition: SkillDefinition
    created_at: datetime
    updated_at: datetime
