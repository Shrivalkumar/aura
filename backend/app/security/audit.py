"""Append-only audit log of every security-relevant event."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.database.models import AuditRow
from app.database.session import Database
from app.observability.logging import _redact, get_logger

log = get_logger(__name__)


class AuditLog:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def record(
        self,
        event: str,
        *,
        task_id: str | None = None,
        tool: str | None = None,
        decision: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        safe = _redact(detail or {})
        try:
            async with self.db.session() as s:
                s.add(AuditRow(event=event, task_id=task_id, tool=tool, decision=decision, detail=safe))
        except Exception:
            # Audit failure must be visible, never silent. Re-raise so callers fail closed.
            log.error("audit_write_failed", audit_event=event, task_id=task_id, exc_info=True)
            raise

    async def list(self, task_id: str | None = None, limit: int = 100) -> list[AuditRow]:
        async with self.db.session() as s:
            q = select(AuditRow).order_by(AuditRow.ts.desc()).limit(min(limit, 1000))
            if task_id:
                q = q.where(AuditRow.task_id == task_id)
            return list((await s.execute(q)).scalars())
