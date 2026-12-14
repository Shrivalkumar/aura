"""Task lifecycle state machine. All status changes go through ``transition``."""

from __future__ import annotations

from app.core.errors import InvalidStateTransition
from app.schemas.agent import TaskStatus as S

ALLOWED: dict[S, frozenset[S]] = {
    S.PENDING: frozenset({S.PLANNING, S.RUNNING, S.CANCELLED, S.FAILED}),
    S.PLANNING: frozenset({S.RUNNING, S.PAUSED, S.WAITING_APPROVAL, S.FAILED, S.CANCELLED, S.INTERRUPTED, S.COMPLETED}),
    S.RUNNING: frozenset({S.PLANNING, S.PAUSED, S.WAITING_APPROVAL, S.COMPLETED, S.FAILED, S.CANCELLED, S.INTERRUPTED}),
    S.WAITING_APPROVAL: frozenset({S.RUNNING, S.PAUSED, S.FAILED, S.CANCELLED, S.INTERRUPTED}),
    # PAUSED -> WAITING_APPROVAL: resuming a task whose in-flight action is still waiting for a human.
    S.PAUSED: frozenset({S.RUNNING, S.PLANNING, S.WAITING_APPROVAL, S.CANCELLED, S.FAILED, S.INTERRUPTED}),
    S.INTERRUPTED: frozenset({S.RUNNING, S.PLANNING, S.CANCELLED, S.FAILED}),
    S.COMPLETED: frozenset(),
    S.FAILED: frozenset(),
    S.CANCELLED: frozenset(),
}


def can_transition(src: S, dst: S) -> bool:
    return src == dst or dst in ALLOWED[src]


def transition(src: S | str, dst: S | str) -> S:
    s, d = S(src), S(dst)
    if not can_transition(s, d):
        raise InvalidStateTransition(f"cannot transition task from {s.value} to {d.value}")
    return d
