"""Human approval workflow.

Approval requests are persisted (so the UI and audit log see them) and the
requesting coroutine waits on an in-process future until a decision arrives,
the request times out (-> expired, treated as denied), or the task is cancelled.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update

from app.core.errors import ConflictError, NotFoundError
from app.core.events import EventBus
from app.database.models import ApprovalRow
from app.database.session import Database
from app.observability.logging import _redact
from app.security.audit import AuditLog


def approval_to_dict(row: ApprovalRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "task_id": row.task_id,
        "step_id": row.step_id,
        "tool": row.tool,
        "args": row.args,
        "permissions": row.permissions,
        "reason": row.reason,
        "status": row.status,
        "decided_by": row.decided_by,
        "decision_note": row.decision_note,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
    }


class ApprovalService:
    def __init__(self, db: Database, bus: EventBus, audit: AuditLog, timeout_s: float = 900.0) -> None:
        self.db = db
        self.bus = bus
        self.audit = audit
        self.timeout_s = timeout_s
        self._waiters: dict[str, asyncio.Future[bool]] = {}

    async def expire_orphans(self) -> int:
        """Pending approvals from a previous process can never be fulfilled: expire them."""
        async with self.db.session() as s:
            res = await s.execute(
                update(ApprovalRow)
                .where(ApprovalRow.status == "pending")
                .values(status="expired", decision_note="server restarted", decided_at=datetime.now(UTC))
            )
            return res.rowcount or 0  # type: ignore[attr-defined]

    async def request(
        self,
        *,
        task_id: str | None,
        step_id: str | None,
        tool: str,
        args: dict[str, Any],
        permissions: list[str],
        reason: str,
        timeout_s: float | None = None,
    ) -> ApprovalRow:
        """Create a request and wait for its decision. Returns the decided row."""
        async with self.db.session() as s:
            row = ApprovalRow(
                task_id=task_id,
                step_id=step_id,
                tool=tool,
                args=_redact(args),
                permissions=permissions,
                reason=reason,
                status="pending",
            )
            s.add(row)
        fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._waiters[row.id] = fut
        await self.audit.record(
            "approval.requested", task_id=task_id, tool=tool, detail={"approval_id": row.id, "reason": reason}
        )
        self.bus.publish("approval.requested", task_id, approval=approval_to_dict(row))
        try:
            await asyncio.wait_for(asyncio.shield(fut), timeout=timeout_s or self.timeout_s)
        except TimeoutError:
            await self._finalize(row.id, "expired", None, "approval timed out")
        except asyncio.CancelledError:
            await self._finalize(row.id, "expired", None, "task cancelled while awaiting approval")
            raise
        finally:
            self._waiters.pop(row.id, None)
        return await self.get(row.id)

    async def decide(self, approval_id: str, approved: bool, note: str | None = None, by: str = "user") -> ApprovalRow:
        row = await self.get(approval_id)
        if row.status != "pending":
            raise ConflictError(f"approval already {row.status}")
        status = "approved" if approved else "denied"
        await self._finalize(approval_id, status, by, note)
        fut = self._waiters.get(approval_id)
        if fut and not fut.done():
            fut.set_result(approved)
        return await self.get(approval_id)

    async def _finalize(self, approval_id: str, status: str, by: str | None, note: str | None) -> None:
        async with self.db.session() as s:
            row = await s.get(ApprovalRow, approval_id)
            if row is None or row.status != "pending":
                return
            row.status = status
            row.decided_by = by
            row.decision_note = note
            row.decided_at = datetime.now(UTC)
        decided = await self.get(approval_id)
        await self.audit.record(
            f"approval.{status}",
            task_id=decided.task_id,
            tool=decided.tool,
            decision=status,
            detail={"approval_id": approval_id, "note": note, "by": by},
        )
        self.bus.publish("approval.decided", decided.task_id, approval=approval_to_dict(decided))

    async def get(self, approval_id: str) -> ApprovalRow:
        async with self.db.session() as s:
            row = await s.get(ApprovalRow, approval_id)
            if row is None:
                raise NotFoundError(f"approval not found: {approval_id}")
            return row

    async def list(self, status: str | None = None, limit: int = 200) -> list[ApprovalRow]:
        async with self.db.session() as s:
            q = select(ApprovalRow).order_by(ApprovalRow.created_at.desc()).limit(limit)
            if status:
                q = q.where(ApprovalRow.status == status)
            return list((await s.execute(q)).scalars())

    def pending_count(self) -> int:
        return len(self._waiters)
