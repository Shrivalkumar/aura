"""Helpers for structured (JSON) model output.

Used by providers to emulate structured output when a model lacks native
``json_schema`` support, and by the router for validation and repair prompts.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

from pydantic import BaseModel, ValidationError

from app.core.errors import InvalidModelOutput
from app.llm.base import Message

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*\n?(.*?)```", re.DOTALL)
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_MAX_SNIPPET = 300


def _snippet(text: str) -> str:
    text = text.strip()
    return text if len(text) <= _MAX_SNIPPET else text[:_MAX_SNIPPET] + "..."


def extract_json(text: str) -> dict[str, Any]:
    """Extract one JSON object from model text.

    Accepts plain JSON, JSON inside ```json fences, or JSON embedded in prose
    (first decodable ``{...}`` wins). Reasoning ``<think>`` blocks are ignored.
    Raises ``InvalidModelOutput`` if no JSON object can be found.
    """
    if not text or not text.strip():
        raise InvalidModelOutput("model returned empty output where JSON was expected")
    cleaned = _THINK_RE.sub("", text).strip()
    candidates: list[str] = [cleaned]
    candidates.extend(m.group(1).strip() for m in _FENCE_RE.finditer(cleaned))
    for cand in candidates:
        try:
            value = json.loads(cand)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(value, dict):
            return value
    decoder = json.JSONDecoder()
    for idx, ch in enumerate(cleaned):
        if ch != "{":
            continue
        try:
            value, _ = decoder.raw_decode(cleaned, idx)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(value, dict):
            return value
    raise InvalidModelOutput(
        "model output did not contain a JSON object", details={"output_snippet": _snippet(cleaned)}
    )


def inline_refs(schema: dict[str, Any], max_depth: int = 20) -> dict[str, Any]:
    """Inline local ``#/$defs/...`` references (non-recursive schemas only).

    Recursive references are left as-is once ``max_depth`` is reached.
    """
    defs: dict[str, Any] = schema.get("$defs", {}) or schema.get("definitions", {}) or {}

    def resolve(node: Any, depth: int) -> Any:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and depth < max_depth:
                name = ref.rsplit("/", 1)[-1]
                if name in defs and (ref.startswith("#/$defs/") or ref.startswith("#/definitions/")):
                    target = copy.deepcopy(defs[name])
                    siblings = {k: v for k, v in node.items() if k != "$ref"}
                    target.update(siblings)
                    return resolve(target, depth + 1)
            return {k: resolve(v, depth) for k, v in node.items() if k not in ("$defs", "definitions")}
        if isinstance(node, list):
            return [resolve(v, depth) for v in node]
        return node

    result = resolve(schema, 0)
    assert isinstance(result, dict)
    return result


def model_schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON schema for a pydantic model with local refs inlined (more portable)."""
    return inline_refs(model.model_json_schema())


def schema_instruction(schema: dict[str, Any], schema_name: str = "output") -> str:
    """System-prompt text that asks for JSON matching ``schema`` (prompt emulation)."""
    return (
        f"Respond with a single JSON object named '{schema_name}' and nothing else: no prose, "
        "no explanations, no markdown. The JSON must conform to this JSON Schema:\n"
        f"{json.dumps(schema, separators=(',', ':'), ensure_ascii=False)}"
    )


def with_system_instruction(messages: list[Message], instruction: str) -> list[Message]:
    """Return a copy of ``messages`` with ``instruction`` appended to the system prompt.

    If the first message is a plain-text system message it is extended; otherwise a
    new system message is prepended.
    """
    out = list(messages)
    if out and out[0].role == "system" and isinstance(out[0].content, str):
        first = out[0]
        out[0] = first.model_copy(
            update={"content": f"{first.content}\n\n{instruction}" if first.content else instruction}
        )
    else:
        out.insert(0, Message(role="system", content=instruction))
    return out


def validation_error_summary(exc: ValidationError, limit: int = 8) -> str:
    parts: list[str] = []
    for err in exc.errors()[:limit]:
        loc = ".".join(str(x) for x in err.get("loc", ())) or "<root>"
        parts.append(f"{loc}: {err.get('msg', 'invalid')}")
    extra = len(exc.errors()) - limit
    if extra > 0:
        parts.append(f"... and {extra} more")
    return "; ".join(parts)


def repair_messages(messages: list[Message], raw_output: str, error: str, schema: dict[str, Any]) -> list[Message]:
    """Messages for a single repair attempt: the bad output plus the validation error."""
    return [
        *messages,
        Message(role="assistant", content=raw_output or "(empty)"),
        Message(
            role="user",
            content=(
                "Your previous response was not valid for the required JSON schema.\n"
                f"Problems: {error}\n"
                "Return ONLY the corrected JSON object, no prose and no markdown. Schema:\n"
                f"{json.dumps(schema, separators=(',', ':'), ensure_ascii=False)}"
            ),
        ),
    ]
