"""Skill service: builtin loading, execution through the ActionExecutor, validation, proposal, matching."""

from __future__ import annotations

from typing import Any

from app.agent.runtime.executor import ActionExecutor, ActionRequest
from app.agent.state.repository import TaskRepository
from app.core.errors import NotFoundError, ValidationFailure
from app.observability.logging import get_logger
from app.security.permissions import Permission
from app.security.sandbox import PathGuard
from app.skills.builtin import load_builtin_skills
from app.skills.matching import match_skill
from app.skills.models import SkillRecord, StepOutcome
from app.skills.proposer import propose_skill_from_steps
from app.skills.runner import SkillRunner, validate_skill
from app.skills.store import SkillStore

log = get_logger(__name__)


class SkillService:
    def __init__(
        self, store: SkillStore, executor: ActionExecutor, repo: TaskRepository, path_guard: PathGuard
    ) -> None:
        self.store = store
        self.executor = executor
        self.repo = repo
        self.path_guard = path_guard

    async def load_builtins(self) -> int:
        n = 0
        for d in load_builtin_skills(strict=False):
            await self.store.upsert_builtin(d)
            n += 1
        return n

    def runner(self, task_id: str | None, grants: frozenset[Permission] = frozenset()) -> SkillRunner:
        async def execute(tool: str, args: dict[str, Any]) -> StepOutcome:
            step = None
            if task_id:
                step = await self.repo.add_step(
                    task_id, kind="action", status="running", tool=tool, args=args, rationale="skill step"
                )
            res = await self.executor.execute(
                ActionRequest(
                    tool=tool, args=args, task_id=task_id, step_id=step.id if step else None, rationale="skill step"
                ),
                grants=grants,
            )
            if step is not None:
                await self.repo.update_step(
                    step.id,
                    status="succeeded" if res.ok else ("denied" if res.status in ("denied", "rejected") else "failed"),
                    output=res.output,
                    error=res.error,
                    permission_decision=res.permission_decision,
                    verification=res.verification.model_dump() if res.verification else None,
                    duration_ms=res.duration_ms,
                )
            out = res.output or {}
            return StepOutcome(
                success=res.ok,
                output=out,
                error=(res.error or {}).get("message")
                if res.error
                else (res.verification.detail if res.verification and not res.ok else None),
                exit_code=out.get("exit_code") if isinstance(out.get("exit_code"), int) else None,
            )

        async def check_file(path: str, contains: str | None) -> bool:
            p = self.path_guard.resolve(path)
            if contains is None:
                return p.exists()  # "file_exists" also accepts directories (e.g. a created folder)
            if not p.is_file():
                return False
            try:
                return contains in p.read_text(errors="replace")[:2_000_000]
            except OSError:
                return False

        return SkillRunner(execute, check_file)

    async def validate(self, skill_id: str, inputs: dict[str, Any] | None = None) -> SkillRecord:
        record, _report = await validate_skill(
            self.store, skill_id, self.runner(None), scratch_dir=".aura_skill_validation", inputs=inputs
        )
        return record

    async def validate_builtins(self, *, only_unvalidated: bool = True) -> dict[str, SkillRecord]:
        """Run the real validation procedure for every (latest) builtin skill.

        Uses each skill's ``validation.sample_inputs`` and ``setup_files`` in a fresh scratch
        directory, through the ActionExecutor (policy, approvals and audit apply). Steps that need
        approval wait for a human like any other action. Returns ``{name: record}``.
        """
        out: dict[str, SkillRecord] = {}
        for rec in await self.store.list(latest_only=True):
            if rec.source != "builtin" or (only_unvalidated and rec.status == "validated"):
                continue
            try:
                out[rec.name] = await self.validate(rec.id)
            except Exception:  # one broken skill must not stop the others
                log.warning("skill.builtin_validation_error", name=rec.name, exc_info=True)
        return out

    async def propose_from_task(self, task_id: str, name: str | None = None) -> SkillRecord:
        task = await self.repo.get(task_id)
        if task.status != "completed":
            raise ValidationFailure("skills can only be proposed from successfully completed tasks")
        steps = [
            {
                "tool": s.tool,
                "args": s.args or {},
                "status": s.status,
                "verification": s.verification,
                "description": s.rationale or "",
            }
            for s in await self.repo.steps(task_id)
            if s.kind == "action" and s.status == "succeeded"
        ]
        if not steps:
            raise ValidationFailure("task has no successful actions to learn from")
        slug = (name or task.objective[:40]).strip().lower()
        slug = "".join(ch if ch.isalnum() else "_" for ch in slug).strip("_") or "learned_skill"
        definition = propose_skill_from_steps(slug, task.objective, steps)
        return await self.store.create(definition, status="proposed", source=f"demonstration:{task_id}")

    async def get(self, skill_id: str) -> SkillRecord:
        return await self.store.get(skill_id)

    async def find(self, name_or_id: str) -> SkillRecord:
        try:
            return await self.store.get(name_or_id)
        except NotFoundError:
            rec = await self.store.get_latest(name_or_id, status="validated")
            if rec is None:
                raise NotFoundError(f"no validated skill named {name_or_id}") from None
            return rec

    async def planning_hint(self, objective: str) -> str:
        skills = await self.store.list(status="validated", latest_only=True)
        matches = [(s, sc) for s, sc in match_skill(objective, skills) if sc >= 0.35][:2]
        if not matches:
            return ""
        lines = ["VALIDATED SKILLS that may fit (reuse their proven steps where appropriate):"]
        for s, score in matches:
            steps = "; ".join(f"{st.tool}({', '.join(st.args)})" for st in s.definition.steps[:8])
            lines.append(f"- {s.name} v{s.version} (match {score:.2f}): {s.definition.description} Steps: {steps}")
        return "\n".join(lines)
