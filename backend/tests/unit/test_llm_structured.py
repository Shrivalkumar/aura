"""Structured-output helper tests."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ValidationError

from app.core.errors import InvalidModelOutput
from app.llm.base import Message
from app.llm.structured import (
    extract_json,
    inline_refs,
    model_schema,
    repair_messages,
    schema_instruction,
    validation_error_summary,
    with_system_instruction,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"a": 1}', {"a": 1}),
        ('  ```json\n{"a": 2}\n```  ', {"a": 2}),
        ('```\n{"a": 3}\n```', {"a": 3}),
        ('Here you go: {"a": {"b": [1, 2]}} hope it helps', {"a": {"b": [1, 2]}}),
        ('<think>{"no": 1}</think>{"a": 4}', {"a": 4}),
        ('[1] then {"a": 5}', {"a": 5}),
    ],
)
def test_extract_json(text: str, expected: dict[str, object]) -> None:
    assert extract_json(text) == expected


@pytest.mark.parametrize("text", ["", "   ", "no json", "[1, 2, 3]", '{"a": '])
def test_extract_json_failures(text: str) -> None:
    with pytest.raises(InvalidModelOutput):
        extract_json(text)


class Inner(BaseModel):
    x: int


class Outer(BaseModel):
    inner: Inner
    items: list[Inner]


def test_model_schema_inlines_refs() -> None:
    schema = model_schema(Outer)
    assert "$defs" not in schema
    assert schema["properties"]["inner"]["properties"]["x"]["type"] == "integer"
    assert schema["properties"]["items"]["items"]["properties"]["x"]["type"] == "integer"


def test_inline_refs_recursive_schema_terminates() -> None:
    schema = {"$defs": {"N": {"type": "object", "properties": {"n": {"$ref": "#/$defs/N"}}}}, "$ref": "#/$defs/N"}
    out = inline_refs(schema, max_depth=3)
    assert out["type"] == "object"


def test_system_instruction_and_repair() -> None:
    instr = schema_instruction({"type": "object"}, "plan")
    assert "JSON" in instr and "plan" in instr
    msgs = with_system_instruction([Message(role="user", content="hi")], instr)
    assert msgs[0].role == "system" and msgs[1].content == "hi"
    msgs2 = with_system_instruction([Message(role="system", content="base"), Message(role="user", content="q")], "X")
    assert msgs2[0].content == "base\n\nX" and len(msgs2) == 2
    try:
        Inner.model_validate({"x": "nope"})
    except ValidationError as exc:
        summary = validation_error_summary(exc)
    assert summary.startswith("x:")
    rep = repair_messages([Message(role="user", content="q")], "bad", summary, {"type": "object"})
    assert [m.role for m in rep] == ["user", "assistant", "user"] and "x:" in str(rep[-1].content)
