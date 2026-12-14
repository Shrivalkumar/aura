"""Persistent skill library (versioned by name)."""

from __future__ import annotations

import builtins
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select

from app.core.errors import NotFoundError, ValidationFailure
from app.database.models import SkillRow
from app.database.session import Database
from app.observability.logging import get_logger
from app.skills.models import SkillDefinition, SkillRecord, SkillStatus

log = get_logger(__name__)
_STATUSES: frozenset[str] = frozenset({"proposed", "validated", "deprecated"})


def _to_record(row: SkillRow) -> SkillRecord:
    return SkillRecord(
        id=row.id,
        name=row.name,
        version=row.version,
        status=row.status,  # type: ignore[arg-type]
        source=row.source,
        success_count=row.success_count or 0,
        failure_count=row.failure_count or 0,
        last_validated_at=row.last_validated_at,
        validation_report=row.validation_report,
        definition=SkillDefinition.model_validate({**row.definition, "version": row.version}),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _comparable(defn: SkillDefinition) -> dict[str, Any]:
    return defn.model_dump(mode="json", exclude={"version"})


class SkillStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create(
        self,
        definition: SkillDefinition,
        *,
        status: SkillStatus = "proposed",
        source: str = "user",
        validation_report: dict[str, Any] | None = None,
    ) -> SkillRecord:
        """Store a definition. A name that already exists gets version = latest + 1."""
        if status not in _STATUSES:
            raise ValidationFailure(f"invalid skill status '{status}'")
        async with self.db.session() as s:
            latest = (
                await s.execute(select(func.max(SkillRow.version)).where(SkillRow.name == definition.name))
            ).scalar_one_or_none()
            version = (latest or 0) + 1
            defn = definition.model_copy(update={"version": version})
            row = SkillRow(
                name=defn.name,
                version=version,
                status=status,
                definition=defn.model_dump(mode="json"),
                source=source[:64],
                success_count=0,
                failure_count=0,
                validation_report=validation_report,
                last_validated_at=datetime.now(UTC) if status == "validated" and validation_report else None,
            )
            s.add(row)
            await s.flush()
            log.info("skill.created", skill_id=row.id, name=row.name, version=version, status=status)
            return _to_record(row)

    async def get(self, skill_id: str) -> SkillRecord:
        async with self.db.session() as s:
            row = await s.get(SkillRow, skill_id)
            if row is None:
                raise NotFoundError(f"Skill {skill_id} not found", details={"id": skill_id})
            return _to_record(row)

    async def get_latest(self, name: str, *, status: SkillStatus | None = None) -> SkillRecord | None:
        stmt = select(SkillRow).where(SkillRow.name == name)
        if status:
            stmt = stmt.where(SkillRow.status == status)
        async with self.db.session() as s:
            row = (await s.execute(stmt.order_by(SkillRow.version.desc()).limit(1))).scalars().first()
            return _to_record(row) if row else None

    async def list(
        self, *, name: str | None = None, status: SkillStatus | None = None, latest_only: bool = False
    ) -> builtins.list[SkillRecord]:
        stmt = select(SkillRow)
        if name:
            stmt = stmt.where(SkillRow.name == name)
        if status:
            stmt = stmt.where(SkillRow.status == status)
        stmt = stmt.order_by(SkillRow.name, SkillRow.version.desc())
        async with self.db.session() as s:
            rows = (await s.execute(stmt)).scalars().all()
        out: builtins.list[SkillRecord] = []
        seen: set[str] = set()
        for r in rows:
            if latest_only and r.name in seen:
                continue
            seen.add(r.name)
            try:
                out.append(_to_record(r))
            except ValueError as exc:  # a stored definition that no longer parses must not break listing
                log.warning("skill.invalid_stored_definition", skill_id=r.id, error=str(exc)[:300])
        return out

    async def delete(self, skill_id: str) -> None:
        async with self.db.session() as s:
            row = await s.get(SkillRow, skill_id)
            if row is None:
                raise NotFoundError(f"Skill {skill_id} not found", details={"id": skill_id})
            await s.delete(row)
        log.info("skill.deleted", skill_id=skill_id)

    async def set_status(self, skill_id: str, status: SkillStatus) -> SkillRecord:
        if status not in _STATUSES:
            raise ValidationFailure(f"invalid skill status '{status}'")
        async with self.db.session() as s:
            row = await s.get(SkillRow, skill_id)
            if row is None:
                raise NotFoundError(f"Skill {skill_id} not found", details={"id": skill_id})
            row.status = status
            await s.flush()
            return _to_record(row)

    async def record_result(
        self,
        skill_id: str,
        success: bool,
        *,
        report: dict[str, Any] | None = None,
        validation: bool = False,
    ) -> SkillRecord:
        """Count a run. With ``validation=True`` the report is stored and a pass marks the skill validated."""
        async with self.db.session() as s:
            row = await s.get(SkillRow, skill_id)
            if row is None:
                raise NotFoundError(f"Skill {skill_id} not found", details={"id": skill_id})
            if success:
                row.success_count = (row.success_count or 0) + 1
            else:
                row.failure_count = (row.failure_count or 0) + 1
            if validation:
                row.validation_report = report
                if success:
                    row.status = "validated"
                    row.last_validated_at = datetime.now(UTC)
            await s.flush()
            return _to_record(row)

    async def upsert_builtin(self, definition: SkillDefinition) -> SkillRecord:
        """Install a builtin as ``proposed`` (unvalidated); a new version only when the definition changed.

        Builtins earn ``validated`` the same way as any other skill: by passing ``validate_skill``
        (``POST /api/skills/{id}/validate`` or ``SkillService.validate_builtins``). An unchanged
        builtin keeps whatever status a real validation gave it. A row left ``validated`` by the
        old parse-only install (no run report) is demoted to ``proposed``.
        """
        builtins_ = [r for r in await self.list(name=definition.name) if r.source == "builtin"]
        if builtins_ and _comparable(builtins_[0].definition) == _comparable(definition):
            current = builtins_[0]
            if current.status == "validated" and _parse_only_report(current.validation_report):
                log.info("skill.builtin_demoted", skill_id=current.id, name=current.name)
                return await self.set_status(current.id, "proposed")
            return current
        return await self.create(
            definition, status="proposed", source="builtin", validation_report=dict(BUILTIN_UNVALIDATED_REPORT)
        )


BUILTIN_UNVALIDATED_REPORT: dict[str, Any] = {
    "builtin": True,
    "validated": False,
    "detail": "builtin definition parsed at install time; not yet run. Validate it to mark it validated.",
}


def _parse_only_report(report: dict[str, Any] | None) -> bool:
    """True for reports that do not come from an actual validation run."""
    return not report or ("steps" not in report and "checks" not in report)
