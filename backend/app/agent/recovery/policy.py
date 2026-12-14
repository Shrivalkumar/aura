"""Failure diagnosis and recovery advice.

Deterministic classification of action failures into recovery strategies.
The advice is fed back to the action planner as a hint and drives bounded
retries / replanning in the runtime.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from typing import Any, Literal

from pydantic import BaseModel

Strategy = Literal["retry", "reobserve", "change_approach", "replan", "abort"]


class RecoveryAdvice(BaseModel):
    strategy: Strategy
    hint: str
    retryable: bool


_ADVICE: dict[str, tuple[Strategy, str, bool]] = {
    "element_not_found": ("reobserve", "The element ref is stale or missing. Observe again and use a fresh ref.", True),
    "tool_timeout": ("retry", "The action timed out. Retry once; if it times out again, try another approach.", True),
    "backend_unavailable": ("retry", "The browser/desktop backend failed; it will be restarted. Retry the step.", True),
    "tool_input_invalid": (
        "change_approach",
        "Arguments did not match the tool schema. Fix them per the schema.",
        True,
    ),
    "permission_denied": (
        "change_approach",
        "This action is not permitted. Do not retry it; find a permitted way.",
        False,
    ),
    "path_outside_sandbox": ("change_approach", "Path is outside the workspace. Use workspace-relative paths.", False),
    "command_not_allowed": (
        "change_approach",
        "Command not allowed (no shell, allowlisted binaries only). Use a different tool.",
        False,
    ),
    "approval_denied": (
        "change_approach",
        "The human denied this action. Do not retry it; choose another approach or report it as incomplete.",
        False,
    ),
    "approval_expired": ("change_approach", "Approval was not given in time. Do not retry blindly.", False),
    "emergency_stop_active": ("abort", "Emergency stop is active.", False),
    "not_found": ("change_approach", "The target does not exist. Check names/paths by listing first.", True),
    "tool_not_found": ("change_approach", "Unknown tool. Use only the listed tools.", True),
    "internal_error": ("retry", "Unexpected tool error. Retry once, then change approach.", True),
    "verification_failed": (
        "reobserve",
        "The action ran but its postcondition failed. Inspect state and adjust.",
        True,
    ),
    "nonzero_exit": ("change_approach", "The command failed. Read stderr, fix the cause, then re-run.", True),
}


def advise(error: dict[str, Any] | None, *, verification_failed: bool = False) -> RecoveryAdvice:
    code = (error or {}).get("code", "verification_failed" if verification_failed else "internal_error")
    strategy, hint, retryable = _ADVICE.get(code, ("change_approach", "Diagnose the error and adjust.", True))
    return RecoveryAdvice(strategy=strategy, hint=hint, retryable=retryable)


def action_signature(tool: str, args: dict[str, Any]) -> str:
    raw = json.dumps({"t": tool, "a": args}, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


# Tools that only observe: repeating one with identical arguments, while nothing else changed,
# cannot produce new information (live runs showed models looping fs_read until the step budget ran out).
READ_ONLY_TOOLS = frozenset(
    {"fs_read", "fs_list", "fs_stat", "fs_search", "git_status", "git_diff", "process_list", "env_check"}
)


class FailureTracker:
    """Tracks failures per identical action, consecutive failures, and no-progress read loops."""

    def __init__(self, max_identical: int = 2, replan_after: int = 3, max_repeat_reads: int = 2) -> None:
        self.by_sig: Counter[str] = Counter()
        self.reads: Counter[str] = Counter()
        self.consecutive = 0
        self.max_identical = max_identical
        self.replan_after = replan_after
        self.max_repeat_reads = max_repeat_reads

    def blocked(self, sig: str) -> bool:
        return self.by_sig[sig] >= self.max_identical

    def read_loop(self, sig: str) -> bool:
        """True if this identical read-only action already succeeded max_repeat_reads times with no change since."""
        return self.reads[sig] >= self.max_repeat_reads

    def record(self, sig: str, ok: bool, tool: str | None = None) -> None:
        if ok:
            self.consecutive = 0
            if tool in READ_ONLY_TOOLS:
                self.reads[sig] += 1
            elif tool is not None:
                self.reads.clear()  # state may have changed: re-reading is useful again
        else:
            self.consecutive += 1
            self.by_sig[sig] += 1

    @property
    def should_replan(self) -> bool:
        return self.consecutive >= self.replan_after

    def reset_consecutive(self) -> None:
        self.consecutive = 0

    def snapshot(self) -> dict[str, Any]:
        return {"by_sig": dict(self.by_sig), "consecutive": self.consecutive, "reads": dict(self.reads)}

    def restore(self, data: dict[str, Any]) -> None:
        self.by_sig = Counter(data.get("by_sig", {}))
        self.consecutive = int(data.get("consecutive", 0))
        self.reads = Counter(data.get("reads", {}))
