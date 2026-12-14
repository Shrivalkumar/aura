"""In-process async event bus used for live UI updates (WebSockets) and internal hooks.

Redis is intentionally not required: a single-process modular monolith only needs
in-process fan-out. Subscribers get bounded queues; slow subscribers drop the
oldest events rather than blocking the agent runtime.
"""

from __future__ import annotations

import asyncio
import itertools
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

_seq = itertools.count(1)


class Event(BaseModel):
    seq: int = Field(default_factory=lambda: next(_seq))
    type: str  # e.g. task.status, task.step, approval.requested, llm.call
    task_id: str | None = None
    ts: datetime = Field(default_factory=lambda: datetime.now(UTC))
    data: dict[str, Any] = Field(default_factory=dict)


class EventBus:
    def __init__(self, queue_size: int = 1000) -> None:
        self._subscribers: set[asyncio.Queue[Event]] = set()
        self._queue_size = queue_size
        self.dropped = 0

    def publish(self, type_: str, task_id: str | None = None, **data: Any) -> Event:
        ev = Event(type=type_, task_id=task_id, data=data)
        for q in list(self._subscribers):
            if q.full():
                try:
                    q.get_nowait()
                    self.dropped += 1
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(ev)
        return ev

    @asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[Event]]:
        q: asyncio.Queue[Event] = asyncio.Queue(maxsize=self._queue_size)
        self._subscribers.add(q)
        try:
            yield q
        finally:
            self._subscribers.discard(q)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)
