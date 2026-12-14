from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.core.errors import ValidationFailure
from app.skills.models import SkillDefinition
from app.skills.templating import (
    MISSING,
    TemplateError,
    prefix_path_inputs,
    referenced_inputs,
    render,
    validate_inputs,
)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "dir": {"type": "string", "format": "relative_path"},
        "name": {"type": "string", "pattern": "^[a-z]+$"},
        "count": {"type": "integer", "minimum": 1, "maximum": 5, "default": 2},
        "flag": {"type": "boolean"},
        "files": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
        "runner": {"type": "string", "enum": ["pytest", "jest"]},
    },
    "required": ["dir", "name"],
}


def test_render_substitutes_and_keeps_types() -> None:
    inputs = validate_inputs(SCHEMA, {"dir": "proj", "name": "demo"})
    assert inputs["count"] == 2
    args = {"path": "{{inputs.dir}}/{{ inputs.name }}.txt", "n": "{{inputs.count}}", "list": ["{{inputs.name}}", 3]}
    assert render(args, inputs) == {"path": "proj/demo.txt", "n": 2, "list": ["demo", 3]}


def test_missing_optional_input_drops_whole_value_but_errors_inside_string() -> None:
    inputs = validate_inputs(SCHEMA, {"dir": "p", "name": "x"})
    assert render({"path": "{{inputs.dir}}", "runner": "{{inputs.runner}}"}, inputs) == {"path": "p"}
    with pytest.raises(TemplateError):
        render({"cmd": "run {{inputs.runner}}"}, inputs)


def test_values_cannot_inject_templates_and_no_eval() -> None:
    with pytest.raises(ValidationFailure):
        validate_inputs(SCHEMA, {"dir": "p", "name": "abc", "files": ["{{inputs.dir}}"]})
    # rendering is single pass: a value that looks like a template is never re-expanded
    out = render("{{inputs.a}}", {"a": "{{inputs.b}}", "b": "SECRET"})
    assert out == "{{inputs.b}}"
    for expr in ["{{ __import__('os').system('id') }}", "{{inputs.a.__class__}}", "{{ 7*7 }}", "{{config}}"]:
        with pytest.raises(TemplateError):
            render(expr, {"a": "x"})
        with pytest.raises(TemplateError):
            referenced_inputs({"x": expr})


def test_multiple_whole_templates_in_one_string() -> None:
    assert render("{{inputs.a}}/{{inputs.b}}", {"a": "x", "b": 1}) == "x/1"


def test_item_only_in_for_each() -> None:
    with pytest.raises(TemplateError):
        render("{{item}}", {})
    assert render("a/{{item}}", {}, item="f.txt") == "a/f.txt"
    assert referenced_inputs(["{{item}}", "{{inputs.x}}"], allow_item=True) == {"x"}
    assert MISSING is not None


@pytest.mark.parametrize(
    "bad",
    [
        {"name": "demo"},  # missing required
        {"dir": "p", "name": "Demo"},  # pattern
        {"dir": "/etc", "name": "a"},  # absolute path
        {"dir": "../up", "name": "a"},  # traversal
        {"dir": "~/x", "name": "a"},
        {"dir": "p", "name": "a", "count": 9},  # maximum
        {"dir": "p", "name": "a", "count": True},  # bool is not integer
        {"dir": "p", "name": "a", "flag": "yes"},
        {"dir": "p", "name": "a", "files": ["1", "2", "3", "4"]},
        {"dir": "p", "name": "a", "runner": "make"},
        {"dir": "p", "name": "a", "extra": 1},  # unknown input
        {"dir": "p\x00", "name": "a"},  # control char
    ],
)
def test_input_validation_rejects(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationFailure):
        validate_inputs(SCHEMA, bad)


def test_prefix_path_inputs() -> None:
    out = prefix_path_inputs(SCHEMA, {"dir": "proj", "name": "x"}, "/scratch/run1/")
    assert out == {"dir": "/scratch/run1/proj", "name": "x"}
    assert prefix_path_inputs(SCHEMA, {"dir": "."}, "/s")["dir"] == "/s"


def test_definition_rejects_undeclared_or_unsafe_templates() -> None:
    base = {"name": "demo_skill", "description": "d", "input_schema": {"type": "object", "properties": {}}}
    with pytest.raises(ValidationError):
        SkillDefinition.model_validate({**base, "steps": [{"tool": "fs_read", "args": {"path": "{{inputs.x}}"}}]})
    with pytest.raises(ValidationError):
        SkillDefinition.model_validate({**base, "steps": [{"tool": "fs_read", "args": {"path": "{{ os.environ }}"}}]})
    with pytest.raises(ValidationError):
        SkillDefinition.model_validate({**base, "name": "Bad Name", "steps": [{"tool": "fs_read"}]})
    with pytest.raises(ValidationError):
        SkillDefinition.model_validate({**base, "steps": [{"tool": "fs_read"}], "required_permissions": ["ROOT"]})
    with pytest.raises(ValidationError):  # check refers to a step that does not exist
        SkillDefinition.model_validate(
            {**base, "steps": [{"tool": "fs_read"}], "validation": {"checks": [{"type": "step_succeeded", "step": 3}]}}
        )
