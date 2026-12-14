"""Propose a reusable skill from a successful demonstration (no LLM calls).

Generalization rules (deterministic):
1. Literal values quoted in the objective ("..." / '...' / `...`) that appear in step arguments
   become input parameters.
2. A directory prefix repeated across >= 2 path arguments becomes ``base_dir`` (a relative path input,
   re-rooted into a scratch directory during validation).
3. Validation checks are derived from the verified steps (file writes -> file_exists/file_contains,
   commands -> exit_code_zero, everything else -> step_succeeded).
"""

from __future__ import annotations

import posixpath
import re
from typing import Any

from app.core.errors import ValidationFailure
from app.memory.guard import ensure_not_sensitive
from app.skills.models import SkillDefinition, SkillStep, SkillValidation, ValidationCheck

_QUOTED = re.compile(r'"([^"\n]{1,200})"|(?<!\w)\'([^\'\n]{1,200})\'(?!\w)|`([^`\n]{1,200})`')
_SENT = "\x00"
DIR_ARGS: dict[str, set[str]] = {
    "fs_create_dir": {"path"},
    "fs_list": {"path"},
    "terminal_run": {"cwd"},
    "run_tests": {"path"},
    "run_build": {"path"},
}
FILE_ARGS: dict[str, set[str]] = {"fs_write": {"path"}, "fs_read": {"path"}, "fs_move": {"src", "dst"}}
GENERIC_PATH_KEYS = {"path", "src", "dst", "cwd", "dir", "directory", "source", "destination", "target"}
TOOL_PERMISSIONS: dict[str, str] = {
    "fs_list": "READ",
    "fs_read": "READ",
    "fs_stat": "READ",
    "fs_write": "WRITE",
    "fs_create_dir": "WRITE",
    "fs_move": "WRITE",
    "terminal_run": "EXECUTE",
    "run_tests": "EXECUTE",
    "run_build": "EXECUTE",
}
COMMAND_TOOLS = {"terminal_run", "run_tests", "run_build"}
MAX_PARAMS = 12


def _is_success(step: dict[str, Any]) -> bool:
    status = str(step.get("status", "succeeded")).lower()
    kind = str(step.get("kind", "action")).lower()
    return bool(step.get("tool")) and kind == "action" and status in {"succeeded", "success", "ok", "passed"}


def _verified(step: dict[str, Any]) -> bool:
    ver = step.get("verification")
    return not (isinstance(ver, dict) and ver.get("status") == "failed")


def _slug(text: str, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:32].strip("_")
    if not s:
        s = fallback
    if s[0].isdigit():
        s = f"v_{s}"
    return s


def normalize_skill_name(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    if not s or not s[0].isalpha():
        s = f"skill_{s}".strip("_")
    s = s[:64].rstrip("_")
    return s if len(s) >= 2 else "skill_unnamed"


def _map_strings(obj: Any, fn: Any) -> Any:
    if isinstance(obj, str):
        return fn(obj)
    if isinstance(obj, dict):
        return {k: _map_strings(v, fn) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_map_strings(v, fn) for v in obj]
    return obj


def _strings(obj: Any) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in _strings(v)]
    if isinstance(obj, list):
        return [s for v in obj for s in _strings(v)]
    return []


def _path_values(tool: str, args: dict[str, Any]) -> list[tuple[str, bool]]:
    """(value, is_directory) for path-like arguments."""
    out: list[tuple[str, bool]] = []
    dir_keys = DIR_ARGS.get(tool, set())
    file_keys = FILE_ARGS.get(tool, set())
    for k, v in args.items():
        if not isinstance(v, str) or not v:
            continue
        if k in dir_keys:
            out.append((v, True))
        elif k in file_keys or (k in GENERIC_PATH_KEYS and not dir_keys and not file_keys):
            out.append((v, False))
    return out


def propose_skill_from_steps(name: str, objective: str, steps: list[dict[str, Any]]) -> SkillDefinition:
    """Generalize the successful action steps of a demonstration into a (proposed) skill definition.

    The caller stores it with ``SkillStore.create(defn, status="proposed", source="demonstration:<task>")``.
    """
    actions = [s for s in steps if _is_success(s)]
    if not actions:
        raise ValidationFailure("no successful action steps to learn a skill from")
    if len(actions) > 100:
        raise ValidationFailure("demonstration too long to become a skill (max 100 steps)")
    raw_args: list[dict[str, Any]] = []
    for s in actions:
        args = s.get("args") or {}
        if not isinstance(args, dict):
            raise ValidationFailure(f"step args for {s.get('tool')} must be an object")
        ensure_not_sensitive(args, field="skill step arguments")
        if any("{{" in x or "}}" in x or _SENT in x for x in _strings(args)):
            raise ValidationFailure("step arguments contain template braces; cannot generalize safely")
        raw_args.append(args)

    # 1) quoted literals from the objective that occur in arguments
    all_strings = [x for a in raw_args for x in _strings(a)]
    literals: list[str] = []
    for m in _QUOTED.finditer(objective):
        lit = next(g for g in m.groups() if g is not None).strip()
        if len(lit) >= 2 and lit not in literals and any(lit in x for x in all_strings):
            literals.append(lit)
    literals = sorted(literals, key=len, reverse=True)[:MAX_PARAMS]

    params: dict[str, dict[str, Any]] = {}  # name -> {"value", "spec"}
    tokens: dict[str, str] = {}  # sentinel token -> param name
    used_names = {"base_dir"}
    for i, lit in enumerate(literals):
        pname = _slug(lit, f"value_{i + 1}")
        base, n = pname, 2
        while pname in used_names:
            pname, n = f"{base}_{n}", n + 1
        used_names.add(pname)
        token = f"{_SENT}{i}{_SENT}"
        tokens[token] = pname
        params[pname] = {"value": lit, "spec": {"type": "string", "minLength": 1, "maxLength": 1024}}

    def sub_literals(text: str) -> str:
        for token, pname in tokens.items():
            text = text.replace(params[pname]["value"], token)
        return text

    templated = [_map_strings(a, sub_literals) for a in raw_args]

    # literal params used at the start of a path are relative paths; elsewhere they must not contain ".."
    path_roots: set[str] = set()
    for s, args in zip(actions, templated, strict=True):
        for value, _is_dir in _path_values(str(s["tool"]), args):
            for token, pname in tokens.items():
                if value.startswith(token):
                    path_roots.add(pname)
    for pname, p in params.items():
        if pname in path_roots:
            p["spec"]["format"] = "relative_path" if not p["value"].startswith("/") else "path"
        else:
            p["spec"]["pattern"] = r"^(?!.*\.\.)"

    # 2) repeated directory prefix -> base_dir
    candidates: list[str] = []
    for s, args in zip(actions, templated, strict=True):
        for value, is_dir in _path_values(str(s["tool"]), args):
            head = value.split(_SENT, 1)[0]
            if _SENT in value:
                cand = head.rsplit("/", 1)[0] if "/" in head else ""
            else:
                cand = value.rstrip("/") if is_dir else posixpath.dirname(value)
            candidates.append(cand)
    base_dir: str | None = None
    if len(candidates) >= 2 and all(candidates):
        try:
            common = posixpath.commonpath(candidates)
        except ValueError:  # mix of absolute and relative paths
            common = ""
        if common not in ("", ".", "/"):
            base_dir = common
    if base_dir is not None:
        rx = re.compile(r"(?<![\w./\-])" + re.escape(base_dir) + r"(?=/|$|[\s\"'])")
        templated = [_map_strings(a, lambda t: rx.sub(f"{_SENT}B{_SENT}", t)) for a in templated]
        params = {
            "base_dir": {
                "value": base_dir,
                "spec": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 1024,
                    "format": "path" if base_dir.startswith("/") else "relative_path",
                    "description": "Directory the skill works in",
                },
            },
            **params,
        }

    def finalize(text: str) -> str:
        text = text.replace(f"{_SENT}B{_SENT}", "{{inputs.base_dir}}")
        for token, pname in tokens.items():
            text = text.replace(token, "{{inputs." + pname + "}}")
        return text

    final_args = [_map_strings(a, finalize) for a in templated]

    # 3) steps + validation
    skill_steps: list[SkillStep] = []
    checks: list[ValidationCheck] = []
    outcomes: list[str] = []
    perms: list[str] = []
    for idx, (s, args) in enumerate(zip(actions, final_args, strict=True)):
        tool = str(s["tool"])
        desc = str(s.get("rationale") or s.get("description") or f"Run {tool}")[:300]
        skill_steps.append(SkillStep(tool=tool, args=args, description=desc))
        if (perm := TOOL_PERMISSIONS.get(tool)) and perm not in perms:
            perms.append(perm)
        if not _verified(s):
            continue
        if tool in ("fs_write", "fs_create_dir") and isinstance(args.get("path"), str):
            checks.append(ValidationCheck(type="file_exists", path=args["path"], description=f"{tool} created it"))
            outcomes.append(f"{args['path']} exists")
            content = args.get("content")
            if tool == "fs_write" and isinstance(content, str):
                first = next((ln.strip() for ln in content.splitlines() if ln.strip()), "")[:80]
                if first and "{{" not in first.replace("{{inputs.", "") and first.count("{{") == first.count("}}"):
                    checks.append(
                        ValidationCheck(type="file_contains", path=args["path"], contains=first, description="content")
                    )
        elif tool == "fs_move" and isinstance(args.get("dst"), str):
            checks.append(ValidationCheck(type="file_exists", path=args["dst"], description="moved file exists"))
            outcomes.append(f"{args['dst']} exists")
        elif tool in COMMAND_TOOLS:
            checks.append(ValidationCheck(type="exit_code_zero", step=idx, description=f"{tool} exited 0"))
            outcomes.append(f"step {idx} ({tool}) exits with code 0")
        else:
            checks.append(ValidationCheck(type="step_succeeded", step=idx, description=f"{tool} succeeded"))
            outcomes.append(f"step {idx} ({tool}) succeeds")

    schema: dict[str, Any] = {
        "type": "object",
        "properties": {k: v["spec"] for k, v in params.items()},
        "required": list(params),
        "additionalProperties": False,
    }
    tools_used = sorted({st.tool for st in skill_steps})
    return SkillDefinition(
        name=normalize_skill_name(name),
        description=f"Learned from demonstration: {' '.join(objective.split())}"[:2000],
        input_schema=schema,
        preconditions=[f"Tools available: {', '.join(tools_used)}", "All paths resolve inside the workspace"],
        steps=skill_steps,
        expected_outcomes=outcomes[:50],
        required_permissions=perms,
        validation=SkillValidation(checks=checks[:50], sample_inputs={k: v["value"] for k, v in params.items()}),
        version=1,
    )
