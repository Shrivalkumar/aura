"""Safe skill templating.

The ONLY supported expressions are ``{{inputs.<name>}}`` and, inside a
``for_each`` step, ``{{item}}``. There is no evaluation, no attribute access,
no filters. Substitution is single-pass, so a value can never inject a new
template. Input values are validated against the skill's JSON schema subset
before substitution.
"""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any

from app.core.errors import ValidationFailure

TEMPLATE_RX = re.compile(r"\{\{\s*([^{}]*?)\s*\}\}")
_INPUT_EXPR = re.compile(r"^inputs\.([A-Za-z_][A-Za-z0-9_]*)$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
DEFAULT_MAX_STRING = 8192
DEFAULT_MAX_ITEMS = 200
PATH_FORMATS = frozenset({"relative_path", "path"})


class TemplateError(ValidationFailure, ValueError):
    code = "skill_template_invalid"


class _Missing:
    def __repr__(self) -> str:
        return "<missing>"


MISSING = _Missing()


def _walk_strings(obj: Any, depth: int = 0) -> list[str]:
    if depth > 20:
        raise TemplateError("skill arguments are nested too deeply")
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for k, v in obj.items() for s in (*_walk_strings(k, depth + 1), *_walk_strings(v, depth + 1))]
    if isinstance(obj, list | tuple):
        return [s for v in obj for s in _walk_strings(v, depth + 1)]
    return []


def referenced_inputs(obj: Any, *, allow_item: bool = False) -> set[str]:
    """Names referenced by templates in ``obj``. Raises ``TemplateError`` on any other expression."""
    names: set[str] = set()
    for s in _walk_strings(obj):
        for m in TEMPLATE_RX.finditer(s):
            expr = m.group(1)
            if expr == "item" and allow_item:
                continue
            im = _INPUT_EXPR.match(expr)
            if not im:
                raise TemplateError(
                    f"unsupported template expression '{{{{{expr[:60]}}}}}': only {{{{inputs.<name>}}}} is allowed"
                    + (" ({{item}} only inside for_each steps)" if expr == "item" else ""),
                    details={"expression": expr[:60]},
                )
            names.add(im.group(1))
    return names


# ---------------------------------------------------------------------------- input validation
_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
}


def _is_instance(value: Any, allowed: tuple[type, ...]) -> bool:
    return isinstance(value, allowed)


def _check_value(name: str, value: Any, spec: dict[str, Any]) -> Any:
    typ = spec.get("type", "string")
    allowed = _JSON_TYPES.get(typ)
    if allowed is None:
        raise ValidationFailure(f"input '{name}': unsupported schema type '{typ}'")
    if isinstance(value, bool) and typ in ("integer", "number"):
        raise ValidationFailure(f"input '{name}' must be {typ}")
    if not _is_instance(value, allowed):
        raise ValidationFailure(f"input '{name}' must be {typ}", details={"input": name})
    if "enum" in spec and value not in spec["enum"]:
        raise ValidationFailure(f"input '{name}' must be one of {spec['enum']}", details={"input": name})
    if typ == "string":
        _check_string(name, value, spec)
    elif typ in ("integer", "number"):
        if "minimum" in spec and value < spec["minimum"]:
            raise ValidationFailure(f"input '{name}' must be >= {spec['minimum']}")
        if "maximum" in spec and value > spec["maximum"]:
            raise ValidationFailure(f"input '{name}' must be <= {spec['maximum']}")
    elif typ == "array":
        max_items = int(spec.get("maxItems", DEFAULT_MAX_ITEMS))
        if len(value) > max_items:
            raise ValidationFailure(f"input '{name}' has more than {max_items} items")
        if len(value) < int(spec.get("minItems", 0)):
            raise ValidationFailure(f"input '{name}' needs at least {spec['minItems']} items")
        item_spec = spec.get("items", {"type": "string"})
        value = [_check_value(f"{name}[{i}]", v, item_spec) for i, v in enumerate(value)]
    elif typ == "object":
        for s in _walk_strings(value):
            _check_string(name, s, {"maxLength": DEFAULT_MAX_STRING})
    return value


def _check_string(name: str, value: str, spec: dict[str, Any]) -> None:
    max_len = int(spec.get("maxLength", DEFAULT_MAX_STRING))
    if len(value) > max_len:
        raise ValidationFailure(f"input '{name}' is longer than {max_len} characters")
    if len(value) < int(spec.get("minLength", 0)):
        raise ValidationFailure(f"input '{name}' is shorter than {spec['minLength']} characters")
    if _CONTROL.search(value):
        raise ValidationFailure(f"input '{name}' contains control characters")
    if "{{" in value or "}}" in value:
        raise ValidationFailure(f"input '{name}' must not contain template braces")
    pattern = spec.get("pattern")
    if pattern and not re.search(pattern, value):
        raise ValidationFailure(f"input '{name}' does not match pattern {pattern}", details={"input": name})
    if spec.get("format") in PATH_FORMATS:
        p = PurePosixPath(value.replace("\\", "/"))
        if spec.get("format") == "relative_path" and (
            p.is_absolute() or PureWindowsPath(value).is_absolute() or value.startswith("~")
        ):
            raise ValidationFailure(f"input '{name}' must be a relative path")
        if ".." in p.parts:
            raise ValidationFailure(f"input '{name}' must not contain '..'")


def validate_inputs(schema: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any]:
    """Validate ``inputs`` against a JSON-schema subset and apply defaults. Returns a new dict."""
    if not isinstance(inputs, dict):
        raise ValidationFailure("skill inputs must be an object")
    props: dict[str, Any] = schema.get("properties", {})
    if schema.get("additionalProperties", False) is False:
        extra = sorted(set(inputs) - set(props))
        if extra:
            raise ValidationFailure(f"unknown skill inputs: {extra}", details={"unknown": extra})
    out: dict[str, Any] = {}
    for name, spec in props.items():
        if name in inputs and inputs[name] is not None:
            out[name] = _check_value(name, inputs[name], spec)
        elif "default" in spec:
            out[name] = _check_value(name, spec["default"], spec)
    missing = sorted(r for r in schema.get("required", []) if r not in out)
    if missing:
        raise ValidationFailure(f"missing required skill inputs: {missing}", details={"missing": missing})
    return out


# ---------------------------------------------------------------------------- rendering
def _stringify(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, int | float):
        return str(value)
    return json.dumps(value, sort_keys=True)


def _resolve(expr: str, inputs: dict[str, Any], item: Any) -> Any:
    if expr == "item":
        if item is MISSING:
            raise TemplateError("{{item}} used outside a for_each step")
        return item
    m = _INPUT_EXPR.match(expr)
    if not m:
        raise TemplateError(f"unsupported template expression '{expr[:60]}'")
    return inputs.get(m.group(1), MISSING)


def render(obj: Any, inputs: dict[str, Any], item: Any = MISSING) -> Any:
    """Substitute templates. A whole-string template keeps the value's type; an absent optional input
    used as a whole value removes that dict key / list element; inside a larger string it is an error."""
    if isinstance(obj, str):
        whole = TEMPLATE_RX.fullmatch(obj)
        if whole:
            return _resolve(whole.group(1), inputs, item)

        def sub(m: re.Match[str]) -> str:
            val = _resolve(m.group(1), inputs, item)
            if val is MISSING:
                raise TemplateError(f"template '{m.group(0)}' refers to an input that was not provided")
            return _stringify(val)

        return TEMPLATE_RX.sub(sub, obj)
    if isinstance(obj, dict):
        rendered = {k: render(v, inputs, item) for k, v in obj.items()}
        return {k: v for k, v in rendered.items() if v is not MISSING}
    if isinstance(obj, list):
        return [v for v in (render(x, inputs, item) for x in obj) if v is not MISSING]
    return obj


def render_text(text: str, inputs: dict[str, Any]) -> str:
    val = render(text, inputs)
    if val is MISSING:
        raise TemplateError(f"template '{text}' refers to an input that was not provided")
    return _stringify(val)


def prefix_path_inputs(schema: dict[str, Any], inputs: dict[str, Any], base: str) -> dict[str, Any]:
    """Re-root every path-typed input (``format: relative_path|path``) under ``base`` (validation scratch dir)."""
    props: dict[str, Any] = schema.get("properties", {})
    out = dict(inputs)
    base = base.rstrip("/")
    for name, spec in props.items():
        if spec.get("format") in PATH_FORMATS and isinstance(out.get(name), str):
            rel = out[name].lstrip("/")
            out[name] = f"{base}/{rel}" if rel and rel != "." else base
    return out
