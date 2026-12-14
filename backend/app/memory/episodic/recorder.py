"""Episodic recording and deterministic preference extraction (no LLM calls).

``steps`` passed to :func:`record_task_outcome` are plain dicts shaped like
``StepRow`` (``tool``, ``status``, ``kind``, ``error``, ``verification``,
``attempt``, ``args``). Only tool names, statuses and short redacted error
messages are kept: arguments may contain user data and are not stored.
"""

from __future__ import annotations

import re
from typing import Any

from app.core.errors import ValidationFailure
from app.memory.base import MemoryIn, MemoryKind, MemoryOut
from app.memory.guard import ensure_not_sensitive, redact_sensitive
from app.memory.store import MemoryStore

MAX_CONTENT = 2000
MAX_SEQUENCE = 60


def _clip(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 3] + "..."


def _error_text(err: Any) -> str:
    if isinstance(err, dict):
        return str(err.get("message") or err.get("code") or err)
    return str(err)


def _is_success(status: Any) -> bool:
    return str(status).lower() in {"succeeded", "success", "ok", "passed", "completed"}


def _is_failure(status: Any) -> bool:
    return str(status).lower() in {"failed", "error", "denied", "timeout", "timed_out"}


def summarize_steps(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """Tool sequence, recoveries (a failure later followed by a success), counts."""
    sequence: list[dict[str, Any]] = []
    recoveries: list[dict[str, Any]] = []
    open_failures: list[dict[str, Any]] = []
    for i, step in enumerate(steps):
        tool = step.get("tool")
        if not tool:
            continue
        status = str(step.get("status", "unknown"))
        if len(sequence) < MAX_SEQUENCE:
            sequence.append({"tool": str(tool), "status": status})
        if _is_failure(status):
            open_failures.append(
                {
                    "index": i,
                    "tool": str(tool),
                    "error": _clip(redact_sensitive(_error_text(step.get("error") or "")), 200),
                }
            )
        elif _is_success(status) and open_failures:
            for failure in open_failures:
                recoveries.append({**failure, "recovered_by": str(tool), "recovered_at": i})
            open_failures = []
    succeeded = sum(1 for s in sequence if _is_success(s["status"]))
    failed = sum(1 for s in sequence if _is_failure(s["status"]))
    return {
        "tool_sequence": sequence,
        "recoveries": recoveries[:20],
        "unrecovered_failures": open_failures[:20],
        "steps_total": len(steps),
        "steps_succeeded": succeeded,
        "steps_failed": failed,
    }


async def record_task_outcome(
    store: MemoryStore,
    task_id: str,
    objective: str,
    success: bool,
    summary: str,
    steps: list[dict[str, Any]],
    errors: list[str],
) -> MemoryOut:
    """Store one episodic memory describing how a task went (sensitive data is redacted, not stored)."""
    info = summarize_steps(steps)
    clean_errors = [_clip(redact_sensitive(e), 300) for e in errors[:10]]
    tools_compact: list[str] = []
    for s in info["tool_sequence"]:
        if _is_success(s["status"]) and (not tools_compact or tools_compact[-1] != s["tool"]):
            tools_compact.append(s["tool"])
    outcome = "succeeded" if success else "failed"
    parts = [
        f"Task {outcome}: {_clip(redact_sensitive(objective), 400)}",
        f"Outcome: {_clip(redact_sensitive(summary), 600)}" if summary else "",
        f"Workflow: {' -> '.join(tools_compact)}" if tools_compact else "",
        (
            "Recovered from: "
            + "; ".join(
                f"{r['tool']} failure ({r['error'] or 'error'}) via {r['recovered_by']}" for r in info["recoveries"][:3]
            )
            if info["recoveries"]
            else ""
        ),
        f"Errors: {'; '.join(clean_errors[:3])}" if clean_errors else "",
    ]
    content = _clip("\n".join(p for p in parts if p), MAX_CONTENT)
    tags = ["task-outcome", "success" if success else "failure"]
    tags += sorted({s["tool"] for s in info["tool_sequence"]})[:15]
    item = MemoryIn(
        kind=MemoryKind.EPISODIC,
        content=content,
        data={
            "task_id": task_id,
            "objective": _clip(redact_sensitive(objective), 1000),
            "outcome": outcome,
            "success": success,
            "errors": clean_errors,
            **info,
        },
        tags=tags,
        source=f"task:{task_id}"[:64],
        source_task_id=task_id[:32],
        confidence=1.0 if success else 0.8,
    )
    return await store.add(item)


# ---------------------------------------------------------------------------- preference extraction

# value -> topic, for keying preferences that do not name their topic ("always use pnpm")
_TOPIC_HINTS: dict[str, str] = {}
for _topic, _values in {
    "editor": "vscode vs code visual studio code vim neovim nvim emacs sublime nano zed cursor intellij pycharm",
    "browser": "chrome chromium firefox safari brave edge arc opera",
    "shell": "bash zsh fish powershell",
    "terminal": "iterm iterm2 alacritty kitty wezterm warp",
    "package manager": "npm yarn pnpm bun pip pipx poetry uv conda homebrew brew",
    "test runner": "pytest unittest jest vitest mocha ctest gtest",
    "indentation": "tabs spaces",
    "programming language": "python javascript typescript rust go golang java kotlin c++ cpp ruby swift",
    "build system": "cmake make ninja bazel meson gradle maven",
    "formatter": "black ruff prettier clang-format gofmt rustfmt",
    "search engine": "google duckduckgo bing kagi",
}.items():
    for _v in _values.split():
        _TOPIC_HINTS[_v] = _topic
_TOPIC_HINTS.update({"vs code": "editor", "visual studio code": "editor", "dark mode": "theme", "light mode": "theme"})

_LEAD = r"(?:please\s+)?(?:remember\s+(?:that\s+)?|note\s+(?:that\s+)?|fyi,?\s+)?"
_CH = r"(?:[^.;!\n]|\.(?=\S))"  # a clause character: a "." only ends the clause when followed by space/end
_VALUE = rf"(?P<value>{_CH}{{1,160}}?)"
_END = r"\s*(?:[;!\n]|\.(?:\s|$)|$)"
# "always"/"never" only count as a standing preference at the start of a clause (or after "remember to")
_START = r"(?:^\s*(?:please\s+)?|\bremember\s+(?:that\s+)?(?:to\s+)?|,\s*|\band\s+|\balso\s+)"
_PREFERRED = r"my\s+(?:preferred|favou?rite|default|usual|go-to)\s+(?P<topic>[\w +#\-]{1,60}?)\s+is\s+"
_PREFER_OVER = rf"i\s+(?:always\s+)?prefer\s+(?P<value>{_CH}{{1,80}}?)\s+(?:over|to|instead of|rather than)\s+"
_USE_LEAD = r"(?:i\s+(?:always\s+|really\s+)?(?:prefer|like)\s+(?:to\s+use\s+|using\s+)|" + _START + r"always\s+use\s+)"
_USE_FOR = rf"(?P<value>{_CH}{{1,80}}?)\s+(?:for|when|as my|as the|as)\s+(?P<topic>{_CH}{{1,60}}?)"

_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("preferred_is", re.compile(_LEAD + _PREFERRED + _VALUE + _END, re.I)),
    ("prefer_over", re.compile(_LEAD + _PREFER_OVER + rf"(?P<alt>{_CH}{{1,80}}?)" + _END, re.I)),
    ("use_for", re.compile(_USE_LEAD + _USE_FOR + _END, re.I)),
    ("prefer", re.compile(r"i\s+(?:always\s+|really\s+)?prefer\s+(?:to\s+use\s+|using\s+)?" + _VALUE + _END, re.I)),
    ("always", re.compile(_START + rf"(?P<polarity>always|never)\s+(?P<value>{_CH}{{2,160}}?)" + _END, re.I)),
    ("from_now_on", re.compile(r"from\s+now\s+on,?\s+" + _VALUE + _END, re.I)),
]

_REMEMBER_FACT = re.compile(r"(?:please\s+)?remember\s+(?:that\s+)?" + _VALUE + _END, re.I)


def _norm_topic(text: str) -> str:
    text = re.sub(r"[^\w +#\-]", " ", text.lower())
    text = re.sub(r"\b(?:the|a|an|my|to|use|using)\b", " ", text)
    return " ".join(text.split())[:80]


def _clean_value(text: str) -> str:
    return text.strip().strip("\"'`").strip()


def _infer_topic(value: str) -> str | None:
    low = value.lower()
    for phrase, topic in sorted(_TOPIC_HINTS.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"(?<![\w]){re.escape(phrase)}(?![\w])", low):
            return topic
    return None


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.;!?\n])\s+|\n+", text) if s.strip()]


def extract_preferences(text: str, *, source_task_id: str | None = None) -> list[MemoryIn]:
    """Pattern-based extraction of *explicit* user preferences (and "remember that ..." facts).

    Preferences get ``key="preference:<normalized topic>"`` so a newer value supersedes an older
    one. Generic "remember that X" statements become unkeyed SEMANTIC memories. Anything that
    looks sensitive is skipped (never stored).
    """
    out: list[MemoryIn] = []
    seen_keys: set[str] = set()
    for sentence in _sentences(text[:4000]):
        item = _extract_one(sentence, source_task_id)
        if item is None:
            continue
        try:
            ensure_not_sensitive(item.content, item.key, item.data)
        except ValidationFailure:
            continue
        dedupe = item.key or item.content.casefold()
        if dedupe in seen_keys:
            continue
        seen_keys.add(dedupe)
        out.append(item)
    return out


def _extract_one(sentence: str, source_task_id: str | None) -> MemoryIn | None:
    for name, rx in _RULES:
        m = rx.search(sentence)
        if not m:
            continue
        value = _clean_value(m.group("value"))
        if not value:
            continue
        groups = m.groupdict()
        if name == "preferred_is":
            topic = _norm_topic(groups["topic"])
            content = f"User's preferred {topic} is {value}."
        elif name == "prefer_over":
            alt = _clean_value(groups["alt"])
            pair = sorted([_norm_topic(value), _norm_topic(alt)])
            topic = _infer_topic(value) or _infer_topic(alt) or " vs ".join(pair)
            content = f"User prefers {value} over {alt}."
        elif name == "use_for":
            purpose = _norm_topic(groups["topic"])
            inferred = _infer_topic(value)
            topic = f"{inferred} for {purpose}" if inferred and inferred not in purpose else purpose
            content = f"User prefers {value} for {groups['topic'].strip()}."
        elif name == "prefer":
            topic = _infer_topic(value) or _norm_topic(value)
            content = f"User prefers {value}."
        elif name == "always":
            polarity = groups["polarity"].lower()
            topic = _infer_topic(value) or _norm_topic(value)
            content = f"User instruction: {polarity} {value}."
        else:  # from_now_on
            topic = _infer_topic(value) or _norm_topic(value)
            content = f"From now on: {value}."
        if not topic:
            continue
        return MemoryIn(
            kind=MemoryKind.PREFERENCE,
            content=content[:8000],
            key=f"preference:{topic}"[:256],
            data={"topic": topic, "value": value, "pattern": name, "original": _clip(sentence, 500)},
            tags=["explicit", "preference"],
            source="user",
            source_task_id=source_task_id,
            confidence=0.9,
        )
    fact = _REMEMBER_FACT.search(sentence)
    if fact:
        value = _clean_value(fact.group("value"))
        if len(value) >= 3:
            return MemoryIn(
                kind=MemoryKind.SEMANTIC,
                content=value[0].upper() + value[1:] + ("" if value.endswith(".") else "."),
                data={"pattern": "remember", "original": _clip(sentence, 500)},
                tags=["explicit", "fact"],
                source="user",
                source_task_id=source_task_id,
                confidence=0.9,
            )
    return None
