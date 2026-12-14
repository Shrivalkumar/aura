"""Working memory: the bounded, per-task scratchpad the runtime keeps between steps.

It is plain data (JSON-serializable via ``snapshot()``) so it can be stored in
checkpoints and restored after a crash or restart.
"""

from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass, field
from typing import Any

SNAPSHOT_VERSION = 1


def _clip(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: max(0, n - 3)] + "..."


@dataclass
class WorkingMemory:
    goal: str = ""
    plan_summary: str = ""
    current_subtask: str | None = None
    max_observations: int = 12
    max_steps: int = 40
    max_notes: int = 20
    max_item_chars: int = 500
    recent_observations: deque[str] = field(default_factory=deque)
    app_state: dict[str, Any] = field(default_factory=dict)
    pending_actions: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    step_history: list[str] = field(default_factory=list)
    dropped_steps: int = 0

    def __post_init__(self) -> None:
        self.recent_observations = deque(
            (_clip(o, self.max_item_chars) for o in self.recent_observations), maxlen=self.max_observations
        )
        self._trim()

    # ------------------------------------------------------------------ mutation
    def _trim(self) -> None:
        if len(self.step_history) > self.max_steps:
            overflow = len(self.step_history) - self.max_steps
            self.step_history = self.step_history[overflow:]
            self.dropped_steps += overflow
        if len(self.notes) > self.max_notes:
            self.notes = self.notes[-self.max_notes :]
        if len(self.pending_actions) > self.max_steps:
            self.pending_actions = self.pending_actions[: self.max_steps]

    def add_observation(self, text: str) -> None:
        self.recent_observations.append(_clip(text, self.max_item_chars))

    def add_step(self, summary: str) -> None:
        self.step_history.append(_clip(summary, self.max_item_chars))
        self._trim()

    def add_note(self, note: str) -> None:
        note = _clip(note, self.max_item_chars)
        if note and note not in self.notes:
            self.notes.append(note)
        self._trim()

    def set_app_state(self, key: str, value: Any) -> None:
        self.app_state[key] = value

    def set_pending(self, actions: list[str]) -> None:
        self.pending_actions = [_clip(a, self.max_item_chars) for a in actions]
        self._trim()

    # ------------------------------------------------------------------ rendering
    def to_prompt(self, max_chars: int = 3000) -> str:
        """Render for the model, most important first; never exceeds ``max_chars``."""
        blocks: list[str] = []
        if self.goal:
            blocks.append(f"Goal: {_clip(self.goal, 600)}")
        if self.plan_summary:
            blocks.append(f"Plan: {_clip(self.plan_summary, 600)}")
        if self.current_subtask:
            blocks.append(f"Current subtask: {_clip(self.current_subtask, 300)}")
        if self.pending_actions:
            blocks.append("Pending actions:\n" + "\n".join(f"- {a}" for a in self.pending_actions[:10]))
        if self.app_state:
            state = json.dumps(self.app_state, default=str, sort_keys=True)
            blocks.append(f"App state: {_clip(state, 600)}")
        if self.recent_observations:
            obs = list(self.recent_observations)[-6:]
            blocks.append("Recent observations (newest last):\n" + "\n".join(f"- {o}" for o in obs))
        if self.step_history:
            lines = self.step_history[-10:]
            earlier = len(self.step_history) - len(lines) + self.dropped_steps
            prefix = f"({earlier} earlier steps omitted)\n" if earlier else ""
            blocks.append("Steps so far:\n" + prefix + "\n".join(f"- {s}" for s in lines))
        if self.notes:
            blocks.append("Notes:\n" + "\n".join(f"- {n}" for n in self.notes[-8:]))
        out: list[str] = []
        used = 0
        for b in blocks:
            if used + len(b) + 2 > max_chars:
                remaining = max_chars - used - 2
                if remaining > 40:
                    out.append(b[: remaining - 3] + "...")
                break
            out.append(b)
            used += len(b) + 2
        return "\n\n".join(out)[:max_chars]

    # ------------------------------------------------------------------ persistence
    def snapshot(self) -> dict[str, Any]:
        snap: dict[str, Any] = {
            "version": SNAPSHOT_VERSION,
            "goal": self.goal,
            "plan_summary": self.plan_summary,
            "current_subtask": self.current_subtask,
            "limits": {
                "max_observations": self.max_observations,
                "max_steps": self.max_steps,
                "max_notes": self.max_notes,
                "max_item_chars": self.max_item_chars,
            },
            "recent_observations": list(self.recent_observations),
            "app_state": self.app_state,
            "pending_actions": list(self.pending_actions),
            "notes": list(self.notes),
            "step_history": list(self.step_history),
            "dropped_steps": self.dropped_steps,
        }
        # guarantee JSON-serializability (app_state may hold arbitrary values)
        return json.loads(json.dumps(snap, default=str))  # type: ignore[no-any-return]

    @classmethod
    def restore(cls, snap: dict[str, Any]) -> WorkingMemory:
        limits = snap.get("limits") or {}
        return cls(
            goal=str(snap.get("goal", "")),
            plan_summary=str(snap.get("plan_summary", "")),
            current_subtask=snap.get("current_subtask"),
            max_observations=int(limits.get("max_observations", 12)),
            max_steps=int(limits.get("max_steps", 40)),
            max_notes=int(limits.get("max_notes", 20)),
            max_item_chars=int(limits.get("max_item_chars", 500)),
            recent_observations=deque(str(o) for o in snap.get("recent_observations", [])),
            app_state=dict(snap.get("app_state") or {}),
            pending_actions=[str(a) for a in snap.get("pending_actions", [])],
            notes=[str(n) for n in snap.get("notes", [])],
            step_history=[str(s) for s in snap.get("step_history", [])],
            dropped_steps=int(snap.get("dropped_steps", 0)),
        )
