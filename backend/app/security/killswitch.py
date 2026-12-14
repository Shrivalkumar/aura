"""Emergency stop.

When engaged, the executor refuses every action, running tasks are cancelled,
and no new task may start until the switch is explicitly released.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from app.core.errors import EmergencyStopActive


class KillSwitch:
    def __init__(self) -> None:
        self._engaged = False
        self._reason: str | None = None
        self._since: datetime | None = None
        self._event = asyncio.Event()

    @property
    def engaged(self) -> bool:
        return self._engaged

    def status(self) -> dict[str, object]:
        return {
            "engaged": self._engaged,
            "reason": self._reason,
            "since": self._since.isoformat() if self._since else None,
        }

    def engage(self, reason: str = "manual emergency stop") -> None:
        self._engaged = True
        self._reason = reason
        self._since = datetime.now(UTC)
        self._event.set()

    def release(self) -> None:
        self._engaged = False
        self._reason = None
        self._since = None
        self._event = asyncio.Event()

    def check(self) -> None:
        if self._engaged:
            raise EmergencyStopActive(f"emergency stop is active: {self._reason}")

    async def wait(self) -> None:
        await self._event.wait()
